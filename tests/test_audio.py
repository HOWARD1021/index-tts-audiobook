import numpy as np
import pytest
import soundfile as sf

from audiobook_pipeline.audio import concatenate_wavs, normalize_wav, validate_wav


def test_valid_pcm16_mono_wav_passes(tmp_path):
    path = tmp_path / "valid.wav"
    sf.write(path, np.zeros(22050, dtype=np.float32), 22050, subtype="PCM_16")
    result = validate_wav(path, text_characters=20, max_seconds_per_char=0.8)
    assert result.ok
    assert result.duration_seconds == 1.0


def test_short_emotion_span_with_prosody_padding_passes(tmp_path):
    # Regression test for IndexTTS short span (e.g. 5 chars taking 9.54s with prosody/tail silence)
    path = tmp_path / "short_span.wav"
    sf.write(path, np.zeros(int(22050 * 9.54), dtype=np.float32), 22050, subtype="PCM_16")
    result = validate_wav(path, text_characters=5, max_seconds_per_char=1.2)
    assert result.ok
    assert abs(result.duration_seconds - 9.54) < 0.01


def test_runaway_short_chunk_fails_duration_sanity(tmp_path):
    path = tmp_path / "runaway.wav"
    sf.write(path, np.zeros(22050 * 25, dtype=np.float32), 22050, subtype="PCM_16")
    result = validate_wav(path, text_characters=5, max_seconds_per_char=1.2)
    assert not result.ok
    assert any("sanity limit" in error for error in result.errors)


def test_wrong_format_fails(tmp_path):
    path = tmp_path / "stereo.wav"
    sf.write(path, np.zeros((22050, 2), dtype=np.float32), 16000, subtype="PCM_16")
    result = validate_wav(path)
    assert not result.ok
    assert "sample rate 16000 != 22050" in result.errors
    assert "channels 2 != 1" in result.errors


def test_clipping_fails_when_threshold_is_enforced(tmp_path):
    path = tmp_path / "clipped.wav"
    sf.write(path, np.ones(22050, dtype=np.float32), 22050, subtype="PCM_16")
    result = validate_wav(path, max_clipping_ratio=0.001)
    assert not result.ok
    assert any("clipping ratio" in error for error in result.errors)
    assert result.clipping_ratio == pytest.approx(1.0)


def test_clean_audio_reports_metrics(tmp_path):
    path = tmp_path / "clean.wav"
    tone = 0.5 * np.sin(2 * np.pi * 220 * np.arange(22050) / 22050)
    sf.write(path, tone.astype(np.float32), 22050, subtype="PCM_16")
    result = validate_wav(path, max_clipping_ratio=0.001)
    assert result.ok
    assert result.peak_dbfs == pytest.approx(-6.02, abs=0.2)
    assert result.clipping_ratio == 0.0


def test_concatenate_does_not_leave_partial_on_failure(tmp_path, monkeypatch):
    first = tmp_path / "first.wav"
    sf.write(first, np.zeros(2205, dtype=np.float32), 22050, subtype="PCM_16")
    output = tmp_path / "final.wav"

    def failing_write(path, *args, **kwargs):
        path.write_bytes(b"partial")
        raise OSError("disk full")

    monkeypatch.setattr(sf, "write", failing_write)
    with pytest.raises(OSError):
        concatenate_wavs([first], output)
    assert not output.exists()
    assert not (tmp_path / "final.partial.wav").exists()


def test_normalize_limits_peak_and_loudness(tmp_path):
    path = tmp_path / "quiet.wav"
    tone = 0.02 * np.sin(2 * np.pi * 220 * np.arange(22050) / 22050)
    sf.write(path, tone.astype(np.float32), 22050, subtype="PCM_16")
    normalize_wav(path)
    result = validate_wav(path, max_clipping_ratio=0.001)
    assert result.ok
    assert result.peak_dbfs is not None and result.peak_dbfs <= -0.9
    assert result.rms_dbfs is not None and result.rms_dbfs > -30
