"""Backend-neutral orchestration for resumable chapter rendering."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .audio import AudioValidation, concatenate_wavs, validate_wav
from .backends import (
    INDEXTTS_25,
    MLX_15,
    SynthesisBackend,
    create_backend,
    indextts_runtime_identity,
    output_format_for,
    sampling_parameters_for,
)
from .chunking import TextChunk, split_text
from .config import PipelineConfig
from .text import (
    NarrationSpan,
    parse_narration_markers_state,
    prepare_narration_document,
)

BackendFactory = Callable[..., SynthesisBackend]


@dataclass(frozen=True)
class PreparedChunk:
    index: int
    markup_text: str
    spans: tuple[NarrationSpan, ...]
    legacy_spans: tuple[NarrationSpan, ...]
    legacy_synthesis_plan_sha256: str

    @property
    def text(self) -> str:
        return "".join(span.text for span in self.spans)

    @property
    def characters(self) -> int:
        return len(self.text)

    @property
    def has_local_emotion(self) -> bool:
        return any(span.emphasis is not None for span in self.spans)

    @property
    def synthesis_plan_sha256(self) -> str:
        return _synthesis_plan_sha256(self.spans)


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _synthesis_plan_sha256(spans: tuple[NarrationSpan, ...]) -> str:
    plan = [{"text": span.text, "emphasis": span.emphasis} for span in spans]
    return sha256_text(json.dumps(plan, ensure_ascii=False, separators=(",", ":")))


def _load_narration_document(script: str | Path):
    """Load a source Markdown file through canonical narration preparation."""

    return prepare_narration_document(
        Path(script).read_text(encoding="utf-8")
    )


def _prepare_chunks(script: str | Path, config: PipelineConfig) -> list[PreparedChunk]:
    document = _load_narration_document(script)
    chunks = split_text(document.marked_text, config.max_chunk_chars)
    prepared: list[PreparedChunk] = []
    active_emphasis: str | None = None
    for chunk in chunks:
        spans, active_emphasis = parse_narration_markers_state(
            chunk.text,
            active_emphasis,
        )
        if not config.render_local_emotion:
            spans = tuple(NarrationSpan(span.text) for span in spans)
        spans = tuple(
            NarrationSpan(
                span.text,
                span.emphasis
                if span.emphasis is None
                or len(span.text.strip()) >= config.min_emphasis_characters
                else None,
            )
            for span in spans
        )
        legacy_spans = spans
        legacy_synthesis_plan_sha256 = _synthesis_plan_sha256(legacy_spans)
        merged_spans: list[NarrationSpan] = []
        for span in spans:
            if merged_spans and merged_spans[-1].emphasis == span.emphasis:
                previous = merged_spans[-1]
                merged_spans[-1] = NarrationSpan(
                    previous.text + span.text,
                    span.emphasis,
                )
            else:
                merged_spans.append(span)
        prepared.append(
            PreparedChunk(
                index=chunk.index,
                markup_text=chunk.text,
                spans=tuple(merged_spans),
                legacy_spans=legacy_spans,
                legacy_synthesis_plan_sha256=legacy_synthesis_plan_sha256,
            )
        )
    if active_emphasis is not None:
        raise ValueError("prepared narration ended with open emphasis")
    return prepared


def plan_chapter(script: str | Path, config: PipelineConfig) -> list[dict[str, Any]]:
    chunks = _prepare_chunks(script, config)
    return [
        {"index": chunk.index, "characters": chunk.characters, "text": chunk.text}
        for chunk in chunks
    ]


def plan_chunks(script: str | Path, config: PipelineConfig) -> list[PreparedChunk]:
    """Expose prepared chunks for emotion-planning without loading a model."""

    return _prepare_chunks(script, config)


def _write_manifest(path: Path, manifest: dict[str, Any]) -> None:
    temporary = path.with_name(f"{path.name}.partial")
    temporary.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def _sync_file(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(f"{destination.name}.partial")
    shutil.copyfile(source, partial)
    os.replace(partial, destination)


def _run_identity(
    *,
    backend: str,
    script: Path,
    prompt_wav: Path,
    model_dir: Path,
    project_root: Path | None,
    config: PipelineConfig,
    runtime: dict[str, str] | None = None,
    emotion_plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    output_format = output_format_for(backend, config)
    return {
        "format_version": 3,
        "text_preparation": {
            "name": "canonical-narration-preparation",
            "version": 1,
        },
        "backend": backend,
        "script": str(script),
        "script_sha256": sha256_file(script),
        "prompt_wav": str(prompt_wav),
        "prompt_sha256": sha256_file(prompt_wav),
        "model_dir": str(model_dir),
        "model_identity": _model_identity(model_dir),
        "runtime_root": str(project_root) if backend == INDEXTTS_25 else None,
        "runtime": runtime,
        "emotion_plan_sha256": (
            sha256_text(json.dumps(emotion_plan, sort_keys=True))
            if emotion_plan
            else None
        ),
        "sampling_parameters": sampling_parameters_for(backend, config),
        "chunking": {
            "max_chunk_chars": config.max_chunk_chars,
            "min_emphasis_characters": config.min_emphasis_characters,
            "render_local_emotion": config.render_local_emotion,
            "inter_chunk_pause_ms": config.inter_chunk_pause_ms,
            "emotion_span_pause_ms": config.emotion_span_pause_ms,
        },
        "validation": {
            "max_seconds_per_char": config.max_seconds_per_char,
            "max_clipping_ratio": config.max_clipping_ratio,
            "max_dc_offset": config.max_dc_offset,
            "max_silence_seconds": config.max_silence_seconds,
        },
        "output_format": output_format.as_dict(),
    }


def _model_identity(model_dir: Path) -> dict[str, Any]:
    files = sorted(
        path
        for path in model_dir.iterdir()
        if path.is_file() and path.suffix in {".yaml", ".pth", ".pt"}
    ) if model_dir.is_dir() else []
    manifest = "\n".join(f"{path.name}:{path.stat().st_size}" for path in files)
    config = model_dir / "config.yaml"
    return {
        "manifest_sha256": sha256_text(manifest),
        "config_sha256": sha256_file(config) if config.is_file() else None,
    }


def _generation_chunking(chunking: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in chunking.items()
        if key != "max_seconds_per_char"
    }


def _identity_matches(previous: dict[str, Any], identity: dict[str, Any]) -> bool:
    for key, value in identity.items():
        if key == "validation":
            continue
        if key == "chunking":
            if _generation_chunking(previous.get(key) or {}) != _generation_chunking(value):
                return False
            continue
        if key == "model_identity" and "model_identity" not in previous:
            # Legacy manifests predate model identity; keep their resume valid.
            continue
        if previous.get(key) != value:
            return False
    return True


def _runtime_identity(
    backend: str, project_root: Path | None
) -> dict[str, str] | None:
    if backend != INDEXTTS_25 or project_root is None:
        return None
    try:
        return indextts_runtime_identity(project_root)
    except RuntimeError:
        # The backend factory raises the actionable error when rendering starts.
        return None


def _validated_chunk(
    chunk_wav: Path,
    chunk: TextChunk,
    *,
    sample_rate: int,
    channels: int,
    subtype: str,
    max_seconds_per_char: float,
) -> AudioValidation:
    return validate_wav(
        chunk_wav,
        expected_sample_rate=sample_rate,
        expected_channels=channels,
        expected_subtype=subtype,
        max_seconds_per_char=max_seconds_per_char,
        text_characters=chunk.characters,
    )


def _audio_record(validation: AudioValidation) -> dict[str, Any]:
    return {
        "peak_dbfs": validation.peak_dbfs,
        "rms_dbfs": validation.rms_dbfs,
        "clipping_ratio": validation.clipping_ratio,
        "dc_offset": validation.dc_offset,
        "longest_silence_seconds": validation.longest_silence_seconds,
        "warnings": list(validation.warnings),
    }


def render_chapter(
    script: str | Path,
    output: str | Path,
    *,
    backend: str = INDEXTTS_25,
    project_root: str | Path | None = None,
    prompt_wav: str | Path,
    config: PipelineConfig,
    model_dir: str | Path | None = None,
    dry_run: bool = False,
    backend_factory: BackendFactory = create_backend,
    sync_dir: str | Path | None = None,
    emotion_plan: dict[str, Any] | None = None,
) -> Path:
    """Render one chapter while sharing resume, validation, and manifest logic."""

    if backend not in {INDEXTTS_25, MLX_15}:
        raise ValueError(f"unknown backend: {backend}")

    script = Path(script).expanduser().resolve()
    output = Path(output).expanduser().resolve()
    sync_root = Path(sync_dir).expanduser().resolve() if sync_dir else None
    prompt_wav = Path(prompt_wav).expanduser().resolve()
    resolved_project_root = (
        Path(project_root).expanduser().resolve() if project_root is not None else None
    )
    if model_dir is None:
        if backend == INDEXTTS_25:
            if resolved_project_root is None:
                raise ValueError("--project-root is required for indextts-2.5")
            resolved_model_dir = (resolved_project_root / "checkpoints").resolve()
        else:
            raise ValueError("--model-dir is required for mlx-1.5")
    else:
        resolved_model_dir = Path(model_dir).expanduser().resolve()

    chunks = _prepare_chunks(script, config)
    if not chunks:
        raise ValueError(f"script contains no narration text: {script}")
    if backend == MLX_15 and any(chunk.has_local_emotion for chunk in chunks):
        raise ValueError(
            "local Markdown emotion requires the indextts-2.5 backend; "
            "mlx-1.5 has no emotion-vector interface"
        )

    identity = _run_identity(
        backend=backend,
        script=script,
        prompt_wav=prompt_wav,
        model_dir=resolved_model_dir,
        project_root=resolved_project_root,
        config=config,
        runtime=(
            _runtime_identity(backend, resolved_project_root) if not dry_run else None
        ),
        emotion_plan=emotion_plan,
    )
    if dry_run:
        return output

    audio_format = output_format_for(backend, config)
    chunk_root = output.parent / f"{output.stem}.chunks"
    text_root = chunk_root / "text"
    manifest_path = output.with_suffix(".manifest.json")
    text_root.mkdir(parents=True, exist_ok=True)

    previous: dict[str, Any] = {}
    if manifest_path.is_file():
        try:
            previous = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            previous = {}
    identity_matches = _identity_matches(previous, identity)
    previous_records = (
        {
            record.get("index"): record
            for record in previous.get("chunks", [])
            if isinstance(record, dict)
        }
        if identity_matches
        else {}
    )

    manifest: dict[str, Any] = {**identity, "status": "in_progress", "chunks": []}

    session: SynthesisBackend | None = None
    wavs: list[Path] = []
    prompt_sha = identity["prompt_sha256"]
    speaker_cache_key = sha256_text(f"{backend}\n{resolved_model_dir}\n{prompt_sha}")
    speaker_cache = chunk_root / f"speaker-{speaker_cache_key[:16]}.npz"

    for chunk in chunks:
        chunk_text = text_root / f"{chunk.index:04d}.txt"
        chunk_wav = chunk_root / f"{chunk.index:04d}.wav"
        text_sha = sha256_text(chunk.text)
        markup_sha = sha256_text(chunk.markup_text)
        prior = previous_records.get(chunk.index, {})
        validation = None
        prior_plan_sha256 = prior.get("synthesis_plan_sha256")
        plan_is_compatible = (
            prior_plan_sha256 == chunk.synthesis_plan_sha256
            if prior_plan_sha256 is not None
            else chunk.legacy_synthesis_plan_sha256
            == chunk.synthesis_plan_sha256
        )
        reusable = (
            prior.get("status") == "validated"
            and prior.get("text_sha256") == text_sha
            and prior.get("markup_sha256") == markup_sha
            and plan_is_compatible
            and chunk_wav.is_file()
        )
        if reusable:
            validation = _validated_chunk(
                chunk_wav,
                TextChunk(chunk.index, chunk.text),
                sample_rate=audio_format.sample_rate,
                channels=audio_format.channels,
                subtype=audio_format.subtype,
                max_seconds_per_char=config.max_seconds_per_char,
            )
            reusable = validation.ok and prior.get("sha256") == sha256_file(chunk_wav)

        if not reusable:
            if session is None:
                session = backend_factory(
                    backend,
                    project_root=resolved_project_root,
                    model_dir=resolved_model_dir,
                    prompt_wav=prompt_wav,
                    speaker_cache=speaker_cache,
                    config=config,
                )
            partial_wav = chunk_wav.with_name(f"{chunk_wav.stem}.partial.wav")
            plan_entry = (emotion_plan or {}).get(str(chunk.index)) or {}
            if (
                plan_entry.get("text_sha256")
                and plan_entry["text_sha256"] != sha256_text(chunk.text)
            ):
                raise RuntimeError(
                    f"emotion plan chunk {chunk.index} does not match the script text"
                )
            if not chunk.has_local_emotion or plan_entry:
                vector = (
                    tuple(plan_entry["vector"])
                    if "vector" in plan_entry
                    else config.emotion.vector
                )
                alpha = plan_entry.get("alpha", config.emotion.alpha)
                speed = plan_entry.get("speed")
                session.synthesize(
                    chunk.text,
                    partial_wav,
                    chunk_index=chunk.index,
                    emotion_vector=vector,
                    emotion_alpha=alpha,
                    duration_factor=(1.0 / speed) if speed else None,
                )
            else:
                span_root = chunk_root / "spans" / f"{chunk.index:04d}"
                span_root.mkdir(parents=True, exist_ok=True)
                span_wavs: list[Path] = []
                for span_index, span in enumerate(
                    span for span in chunk.spans if span.text.strip()
                ):
                    span_wav = span_root / f"{span_index:04d}.wav"
                    vector, alpha = config.emotion.for_style(span.emphasis)
                    session.synthesize(
                        span.text,
                        span_wav,
                        chunk_index=chunk.index * 1000 + span_index,
                        emotion_vector=vector,
                        emotion_alpha=alpha,
                    )
                    span_validation = _validated_chunk(
                        span_wav,
                        TextChunk(chunk.index, span.text),
                        sample_rate=audio_format.sample_rate,
                        channels=audio_format.channels,
                        subtype=audio_format.subtype,
                        max_seconds_per_char=config.max_seconds_per_char,
                    )
                    if not span_validation.ok:
                        raise RuntimeError(
                            f"chunk {chunk.index} span {span_index} failed validation: "
                            f"{span_validation.errors}"
                        )
                    span_wavs.append(span_wav)
                concatenate_wavs(
                    span_wavs,
                    partial_wav,
                    pause_ms=config.emotion_span_pause_ms,
                    expected_sample_rate=audio_format.sample_rate,
                    expected_channels=audio_format.channels,
                    expected_subtype=audio_format.subtype,
                )
            validation = _validated_chunk(
                partial_wav,
                TextChunk(chunk.index, chunk.text),
                sample_rate=audio_format.sample_rate,
                channels=audio_format.channels,
                subtype=audio_format.subtype,
                max_seconds_per_char=config.max_seconds_per_char,
            )
            if not validation.ok:
                raise RuntimeError(
                    f"chunk {chunk.index} failed validation: {validation.errors}"
                )
            os.replace(partial_wav, chunk_wav)

        chunk_text.write_text(chunk.text, encoding="utf-8")
        assert validation is not None
        record = {
            "index": chunk.index,
            "text": str(chunk_text),
            "text_sha256": text_sha,
            "markup_sha256": markup_sha,
            "synthesis_plan_sha256": chunk.synthesis_plan_sha256,
            "wav": str(chunk_wav),
            "characters": chunk.characters,
            "duration_seconds": validation.duration_seconds,
            "audio": _audio_record(validation),
            "sha256": sha256_file(chunk_wav),
            "status": "validated",
            "reused": reusable,
        }
        manifest["chunks"].append(record)
        _write_manifest(manifest_path, manifest)
        if sync_root is not None:
            _sync_file(chunk_wav, sync_root / "chunks" / chunk_wav.name)
            _sync_file(manifest_path, sync_root / manifest_path.name)
        wavs.append(chunk_wav)

    concatenate_wavs(
        wavs,
        output,
        pause_ms=config.inter_chunk_pause_ms,
        expected_sample_rate=audio_format.sample_rate,
        expected_channels=audio_format.channels,
        expected_subtype=audio_format.subtype,
    )
    final_validation = validate_wav(
        output,
        expected_sample_rate=audio_format.sample_rate,
        expected_channels=audio_format.channels,
        expected_subtype=audio_format.subtype,
    )
    if not final_validation.ok:
        raise RuntimeError(
            f"final chapter failed validation: {final_validation.errors}"
        )

    manifest.update(
        status="complete",
        final_wav=str(output),
        final_sha256=sha256_file(output),
        final_duration_seconds=final_validation.duration_seconds,
        final_audio=_audio_record(final_validation),
    )
    _write_manifest(manifest_path, manifest)
    if sync_root is not None:
        _sync_file(output, sync_root / output.name)
        _sync_file(manifest_path, sync_root / manifest_path.name)
    return output


def render_batch(
    scripts: list[str | Path],
    output_dir: str | Path,
    *,
    backend: str = INDEXTTS_25,
    project_root: str | Path | None = None,
    prompt_wav: str | Path,
    config: PipelineConfig,
    model_dir: str | Path | None = None,
    sync_dir: str | Path | None = None,
    backend_factory: BackendFactory = create_backend,
    emotion_plan: dict[str, Any] | None = None,
    emotion_plans: list[dict[str, Any] | None] | None = None,
) -> list[Path]:
    """Render several chapters with one backend session and fail fast."""

    if not scripts:
        raise ValueError("at least one script is required")
    artifacts = Path(output_dir).expanduser().resolve()
    artifacts.mkdir(parents=True, exist_ok=True)
    cache: dict[str, SynthesisBackend] = {}

    def factory(*args, **kwargs) -> SynthesisBackend:
        if "session" not in cache:
            cache["session"] = backend_factory(*args, **kwargs)
        return cache["session"]

    outputs = []
    for position, script in enumerate(scripts):
        script = Path(script).expanduser().resolve()
        output = artifacts / f"{script.stem}.wav"
        chapter_plan = (
            emotion_plans[position]
            if emotion_plans is not None
            else emotion_plan
        )
        outputs.append(
            render_chapter(
                script,
                output,
                backend=backend,
                project_root=project_root,
                prompt_wav=prompt_wav,
                config=config,
                model_dir=model_dir,
                backend_factory=factory,
                sync_dir=sync_dir,
                emotion_plan=chapter_plan,
            )
        )
    return outputs
