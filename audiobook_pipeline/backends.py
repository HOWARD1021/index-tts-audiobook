"""Lazy-loaded synthesis backends for chapter rendering."""

from __future__ import annotations

import os
import sys
from dataclasses import asdict, dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Protocol

os.environ.setdefault("USE_TF", "0")
os.environ.setdefault("TF_ENABLE_ONEDNN_OPTS", "0")

from .config import PipelineConfig

INDEXTTS_25 = "indextts-2.5"
MLX_15 = "mlx-1.5"
BACKEND_NAMES = (INDEXTTS_25, MLX_15)


@dataclass(frozen=True)
class AudioFormat:
    sample_rate: int
    channels: int = 1
    subtype: str = "PCM_16"

    def as_dict(self) -> dict[str, int | str]:
        return asdict(self)


class SynthesisBackend(Protocol):
    def synthesize(
        self,
        text: str,
        output: Path,
        *,
        chunk_index: int,
        emotion_vector: tuple[float, ...] | None = None,
        emotion_alpha: float | None = None,
        duration_factor: float | None = None,
    ) -> None:
        """Synthesize one text chunk to ``output``."""


def output_format_for(backend: str, config: PipelineConfig) -> AudioFormat:
    if backend == INDEXTTS_25:
        return AudioFormat(sample_rate=config.sample_rate, channels=config.channels)
    if backend == MLX_15:
        return AudioFormat(sample_rate=24_000)
    raise ValueError(f"unknown backend: {backend}")


def indextts_runtime_identity(project_root: Path) -> dict[str, str]:
    """Return the loaded IndexTTS inference module without building the model."""

    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))
    try:
        import indextts.infer_v2_5 as module
    except ImportError as exc:
        raise RuntimeError(
            f"IndexTTS-2.5 runtime is unavailable under {project_root}; "
            "expected indextts.infer_v2_5"
        ) from exc
    try:
        package_version = version("indextts")
    except PackageNotFoundError:
        package_version = "unknown"
    return {
        "module": module.__name__,
        "file": str(Path(module.__file__).resolve()),
        "version": package_version,
    }


def sampling_parameters_for(backend: str, config: PipelineConfig) -> dict[str, object]:
    if backend == INDEXTTS_25:
        return {
            "language": config.language,
            "device": config.device,
            "max_text_tokens_per_segment": config.max_text_tokens_per_segment,
            "interval_silence_ms": config.interval_silence_ms,
            "text_normalization": config.text_normalization,
            "use_random": config.use_random,
            "use_qwen_emo": config.use_qwen_emo,
            "emotion": {
                "vector": list(config.emotion.vector),
                "alpha": config.emotion.alpha,
                "bold_vector": list(config.emotion.bold_vector),
                "bold_alpha": config.emotion.bold_alpha,
                "italic_vector": list(config.emotion.italic_vector),
                "italic_alpha": config.emotion.italic_alpha,
            },
        }
    if backend == MLX_15:
        return {
            "max_text_tokens_per_segment": config.max_text_tokens_per_segment,
            "max_mel_tokens": config.max_mel_tokens,
            "interval_silence_ms": config.interval_silence_ms,
            "temperature": config.temperature,
            "top_k": config.top_k,
            "top_p": config.top_p,
            "repetition_penalty": config.repetition_penalty,
            "speed": config.speed,
            "seed": config.seed,
            "quantize_bits": config.quantize_bits,
        }
    raise ValueError(f"unknown backend: {backend}")


class IndexTTS25Backend:
    def __init__(
        self,
        *,
        project_root: Path,
        model_dir: Path,
        prompt_wav: Path,
        config: PipelineConfig,
    ) -> None:
        if str(project_root) not in sys.path:
            sys.path.insert(0, str(project_root))
        try:
            from indextts.infer_v2_5 import IndexTTS2
        except ImportError as exc:
            raise RuntimeError(
                f"IndexTTS-2.5 runtime is unavailable under {project_root}; "
                "expected indextts.infer_v2_5"
            ) from exc
        self.runtime_identity = indextts_runtime_identity(project_root)

        self._prompt_wav = prompt_wav
        self._config = config

        # Ensure Japanese G2P dependencies (fugashi, unidic-lite) are available
        try:
            import fugashi  # noqa: F401
            import unidic_lite  # noqa: F401
        except ImportError:
            try:
                import subprocess

                print(
                    ">> Auto-installing missing Japanese G2P dependencies (fugashi, unidic-lite)..."
                )
                subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "pip",
                        "install",
                        "-q",
                        "fugashi",
                        "unidic-lite",
                    ],
                    check=True,
                )
                print(">> Japanese G2P dependencies installed successfully.")
            except Exception as exc:  # noqa: BLE001 - optional bootstrap warns and continues
                print(f"Warning: Failed to auto-install fugashi/unidic-lite: {exc}")

        required_files = [
            "config.yaml",
            "codec.pth",
            "gpt.pth",
            "s2mel.pth",
            "wav2vec2bert_stats.pt",
        ]
        if not all((model_dir / f).exists() for f in required_files):
            try:
                from huggingface_hub import snapshot_download

                print(
                    f">> Checkpoints missing in {model_dir}. Auto-downloading IndexTTS-2.5 from Hugging Face..."
                )
                model_dir.mkdir(parents=True, exist_ok=True)
                snapshot_download(
                    repo_id="IndexTeam/IndexTTS-2.5",
                    local_dir=str(model_dir),
                    local_dir_use_symlinks=False,
                )
                print(">> IndexTTS-2.5 weights downloaded successfully.")
            except Exception as exc:  # noqa: BLE001 - optional bootstrap warns and continues
                print(f"Warning: Failed to auto-download checkpoints: {exc}")

        import inspect
        sig = inspect.signature(IndexTTS2.__init__)
        init_kwargs: dict[str, object] = {
            "cfg_path": str(model_dir / "config.yaml"),
            "model_dir": str(model_dir),
            "device": config.device,
            "use_cuda_kernel": False,
            "use_deepspeed": False,
            "use_accel": False,
            "use_torch_compile": False,
        }
        if "use_bf16" in sig.parameters:
            init_kwargs["use_bf16"] = False
        elif "use_fp16" in sig.parameters:
            init_kwargs["use_fp16"] = False
        if "use_qwen_emo" in sig.parameters:
            init_kwargs["use_qwen_emo"] = config.use_qwen_emo

        self._model = IndexTTS2(**init_kwargs)

    def synthesize(
        self,
        text: str,
        output: Path,
        *,
        chunk_index: int,
        emotion_vector: tuple[float, ...] | None = None,
        emotion_alpha: float | None = None,
        duration_factor: float | None = None,
    ) -> None:
        config = self._config
        self._model.infer(
            spk_audio_prompt=str(self._prompt_wav),
            text=text,
            output_path=str(output),
            lang=config.language,
            emo_vector=list(emotion_vector or config.emotion.vector),
            emo_alpha=(
                config.emotion.alpha
                if emotion_alpha is None
                else emotion_alpha
            ),
            use_random=config.use_random,
            interval_silence=config.interval_silence_ms,
            max_text_tokens_per_segment=config.max_text_tokens_per_segment,
            duration_factor=duration_factor or 1.0,
            text_normalization=config.text_normalization,
        )


class MLX15Backend:
    def __init__(
        self,
        *,
        model_dir: Path,
        prompt_wav: Path,
        speaker_cache: Path,
        config: PipelineConfig,
    ) -> None:
        try:
            from mlx_indextts.generate import IndexTTS
        except ImportError as exc:
            raise RuntimeError(
                "MLX IndexTTS 1.5 runtime is unavailable; install the external "
                "mlx-indextts package in the active environment"
            ) from exc

        self._config = config
        self._model = IndexTTS.load_model(
            model_dir,
            memory_limit_gb=config.memory_limit_gb,
            quantize_bits=config.quantize_bits,
        )
        speaker_cache.parent.mkdir(parents=True, exist_ok=True)
        if not speaker_cache.is_file():
            self._model.save_speaker(prompt_wav, speaker_cache)
        self._speaker_cache = speaker_cache

    def synthesize(
        self,
        text: str,
        output: Path,
        *,
        chunk_index: int,
        emotion_vector: tuple[float, ...] | None = None,
        emotion_alpha: float | None = None,
        duration_factor: float | None = None,
    ) -> None:
        config = self._config
        audio = self._model.generate(
            text=text,
            ref_audio=self._speaker_cache,
            max_mel_tokens=config.max_mel_tokens,
            max_text_tokens_per_segment=config.max_text_tokens_per_segment,
            interval_silence=config.interval_silence_ms,
            temperature=config.temperature,
            top_k=config.top_k,
            top_p=config.top_p,
            repetition_penalty=config.repetition_penalty,
            seed=config.seed + chunk_index - 1,
            speed=config.speed / (duration_factor or 1.0),
        )
        self._model.save_audio(audio, output)


def create_backend(
    backend: str,
    *,
    project_root: Path | None,
    model_dir: Path,
    prompt_wav: Path,
    speaker_cache: Path,
    config: PipelineConfig,
) -> SynthesisBackend:
    """Construct one backend session; external runtimes are imported lazily."""

    if backend == INDEXTTS_25:
        if project_root is None:
            raise ValueError("--project-root is required for indextts-2.5")
        return IndexTTS25Backend(
            project_root=project_root,
            model_dir=model_dir,
            prompt_wav=prompt_wav,
            config=config,
        )
    if backend == MLX_15:
        return MLX15Backend(
            model_dir=model_dir,
            prompt_wav=prompt_wav,
            speaker_cache=speaker_cache,
            config=config,
        )
    raise ValueError(f"unknown backend: {backend}")
