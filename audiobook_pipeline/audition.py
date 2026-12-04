"""Render the same short script with several speaker references."""

from __future__ import annotations

import json
import time
from pathlib import Path

from .audio import validate_wav
from .backends import INDEXTTS_25, create_backend, output_format_for
from .config import PipelineConfig
from .runner import render_chapter


def audition(
    script: str | Path,
    voices: list[str | Path],
    output_dir: str | Path,
    *,
    backend: str = INDEXTTS_25,
    project_root: str | Path | None = None,
    model_dir: str | Path | None = None,
    config: PipelineConfig,
) -> list[dict[str, object]]:
    if not voices:
        raise ValueError("at least one voice is required")
    root = Path(output_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    resolved_project = (
        Path(project_root).expanduser().resolve() if project_root else None
    )
    if model_dir is None:
        if backend == INDEXTTS_25 and resolved_project is not None:
            resolved_model = (resolved_project / "checkpoints").resolve()
        else:
            raise ValueError("--model-dir is required for this backend")
    else:
        resolved_model = Path(model_dir).expanduser().resolve()

    results: list[dict[str, object]] = []
    for voice in voices:
        voice_path = Path(voice).expanduser().resolve()
        output = root / f"{voice_path.stem}.wav"
        started = time.perf_counter()
        session = create_backend(
            backend,
            project_root=resolved_project,
            model_dir=resolved_model,
            prompt_wav=voice_path,
            speaker_cache=root / f"{voice_path.stem}.npz",
            config=config,
        )
        render_chapter(
            script,
            output,
            backend=backend,
            project_root=resolved_project,
            prompt_wav=voice_path,
            config=config,
            model_dir=resolved_model,
            backend_factory=lambda *args, **kwargs: session,
        )
        elapsed = time.perf_counter() - started
        fmt = output_format_for(backend, config)
        validation = validate_wav(
            output,
            expected_sample_rate=fmt.sample_rate,
            expected_channels=fmt.channels,
            expected_subtype=fmt.subtype,
        )
        results.append(
            {
                "voice": str(voice_path),
                "output": str(output),
                "ok": validation.ok,
                "duration_seconds": validation.duration_seconds,
                "peak_dbfs": validation.peak_dbfs,
                "rms_dbfs": validation.rms_dbfs,
                "clipping_ratio": validation.clipping_ratio,
                "elapsed_seconds": round(elapsed, 2),
                "errors": list(validation.errors),
            }
        )
        print(f"{voice_path.stem}: {validation.duration_seconds:.1f}s", flush=True)
    (root / "audition.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return results
