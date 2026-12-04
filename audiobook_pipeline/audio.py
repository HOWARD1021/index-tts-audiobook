"""Audio validation and safe chapter concatenation."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf


@dataclass(frozen=True)
class AudioValidation:
    path: str
    ok: bool
    duration_seconds: float
    sample_rate: int | None
    channels: int | None
    subtype: str | None
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    peak_dbfs: float | None = None
    rms_dbfs: float | None = None
    clipping_ratio: float | None = None
    dc_offset: float | None = None
    longest_silence_seconds: float | None = None


def _audio_metrics(samples: np.ndarray, sample_rate: int) -> dict[str, float]:
    peak = float(np.max(np.abs(samples)))
    rms = float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))
    peak_dbfs = 20 * np.log10(peak) if peak > 0 else -120.0
    rms_dbfs = 20 * np.log10(rms) if rms > 0 else -120.0
    # PCM16 full scale decodes to 0.99997, so treat near-full-scale as clipping.
    clipping_ratio = float(np.mean(np.abs(samples) >= 0.999))
    dc_offset = float(np.mean(samples))
    silent = np.abs(samples) < 1e-4
    longest = current = 0
    for value in silent:
        if value:
            current += 1
            longest = max(longest, current)
        else:
            current = 0
    return {
        "peak_dbfs": float(peak_dbfs),
        "rms_dbfs": float(rms_dbfs),
        "clipping_ratio": clipping_ratio,
        "dc_offset": dc_offset,
        "longest_silence_seconds": longest / sample_rate,
    }


def validate_wav(
    path: str | Path,
    *,
    expected_sample_rate: int = 22050,
    expected_channels: int = 1,
    expected_subtype: str = "PCM_16",
    max_seconds_per_char: float | None = None,
    text_characters: int | None = None,
    max_clipping_ratio: float | None = None,
    max_dc_offset: float = 0.05,
    max_silence_seconds: float = 5.0,
) -> AudioValidation:
    """Validate a generated WAV and optionally reject duration outliers."""

    path = Path(path)
    errors: list[str] = []
    sample_rate = channels = None
    subtype = None
    duration = 0.0
    metrics: dict[str, float] = {}
    warnings: list[str] = []
    try:
        info = sf.info(path)
        sample_rate = info.samplerate
        channels = info.channels
        subtype = info.subtype
        duration = float(info.duration)
        samples, _ = sf.read(path, always_2d=False)
        if samples.size == 0:
            errors.append("empty audio")
        elif not np.isfinite(samples).all():
            errors.append("audio contains non-finite samples")
        else:
            metrics = _audio_metrics(samples, sample_rate or 1)
            ratio = metrics["clipping_ratio"]
            if max_clipping_ratio is not None and ratio > max_clipping_ratio:
                errors.append(
                    f"clipping ratio {ratio:.4%} exceeds {max_clipping_ratio:.4%}"
                )
            elif ratio > 0:
                warnings.append(f"clipping ratio {ratio:.4%}")
            if abs(metrics["dc_offset"]) > max_dc_offset:
                warnings.append(f"DC offset {metrics['dc_offset']:+.4f}")
            if metrics["longest_silence_seconds"] > max_silence_seconds:
                warnings.append(
                    f"longest silence {metrics['longest_silence_seconds']:.1f}s"
                )
    except (OSError, RuntimeError, ValueError) as exc:
        errors.append(f"unreadable WAV: {exc}")

    if sample_rate != expected_sample_rate:
        errors.append(f"sample rate {sample_rate} != {expected_sample_rate}")
    if channels != expected_channels:
        errors.append(f"channels {channels} != {expected_channels}")
    if subtype != expected_subtype:
        errors.append(f"subtype {subtype} != {expected_subtype}")
    if max_seconds_per_char is not None and text_characters is not None:
        maximum = max(12.0, text_characters * max_seconds_per_char + 6.0)
        if duration > maximum:
            errors.append(
                f"duration {duration:.2f}s exceeds {maximum:.2f}s sanity limit"
            )

    return AudioValidation(
        path=str(path),
        ok=not errors,
        duration_seconds=duration,
        sample_rate=sample_rate,
        channels=channels,
        subtype=subtype,
        errors=tuple(errors),
        warnings=tuple(warnings),
        **{key: metrics.get(key) for key in (
            "peak_dbfs",
            "rms_dbfs",
            "clipping_ratio",
            "dc_offset",
            "longest_silence_seconds",
        )},
    )


def concatenate_wavs(
    inputs: list[str | Path],
    output: str | Path,
    *,
    pause_ms: int = 450,
    expected_sample_rate: int = 22050,
    expected_channels: int = 1,
    expected_subtype: str = "PCM_16",
) -> None:
    """Concatenate validated mono PCM-16 WAV files with a fixed pause."""

    if not inputs:
        raise ValueError("at least one WAV is required")
    arrays: list[np.ndarray] = []
    for path in inputs:
        validation = validate_wav(
            path,
            expected_sample_rate=expected_sample_rate,
            expected_channels=expected_channels,
            expected_subtype=expected_subtype,
        )
        if not validation.ok:
            raise ValueError(f"invalid chunk {path}: {'; '.join(validation.errors)}")
        samples, sample_rate = sf.read(path, dtype="float32")
        if sample_rate != expected_sample_rate:
            raise ValueError(f"unexpected sample rate for {path}")
        arrays.append(np.asarray(samples, dtype=np.float32))
    pause = np.zeros(round(expected_sample_rate * pause_ms / 1000), dtype=np.float32)
    merged: list[np.ndarray] = []
    for index, array in enumerate(arrays):
        if index:
            merged.append(pause)
        merged.append(array)
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    partial = output.with_name(f"{output.stem}.partial{output.suffix}")
    try:
        sf.write(
            partial,
            np.concatenate(merged),
            expected_sample_rate,
            subtype=expected_subtype,
        )
        os.replace(partial, output)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise


def normalize_wav(
    path: str | Path,
    *,
    target_lufs: float = -16.0,
    true_peak_dbfs: float = -1.0,
    sample_rate: int = 22050,
) -> None:
    """Normalize to EBU R128 and limit true peak, replacing the file atomically."""

    path = Path(path)
    partial = path.with_name(f"{path.stem}.normalized{path.suffix}")
    limit = 10 ** (true_peak_dbfs / 20)
    filter_chain = (
        f"loudnorm=I={target_lufs}:TP={true_peak_dbfs}:LRA=11,"
        f"alimiter=limit={limit:.6f}"
    )
    try:
        subprocess.run(
            [
                "ffmpeg", "-v", "error", "-y", "-i", str(path),
                "-af", filter_chain, "-ar", str(sample_rate), "-ac", "1",
                "-c:a", "pcm_s16le", str(partial),
            ],
            check=True,
        )
        os.replace(partial, path)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
