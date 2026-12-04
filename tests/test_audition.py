import numpy as np
import soundfile as sf

import audiobook_pipeline.audition as audition_module
from audiobook_pipeline.audition import audition
from audiobook_pipeline.config import PipelineConfig


class FakeVoiceBackend:
    def synthesize(self, text, output, **kwargs):
        sf.write(output, np.zeros(2400, dtype=np.float32), 24000, subtype="PCM_16")


def test_audition_renders_each_voice_and_writes_report(tmp_path, monkeypatch):
    script = tmp_path / "preview.md"
    script.write_text("第一段。", encoding="utf-8")
    voices = []
    for name in ("voice-a", "voice-b"):
        path = tmp_path / f"{name}.wav"
        sf.write(path, np.zeros(2400, dtype=np.float32), 24000, subtype="PCM_16")
        voices.append(path)

    monkeypatch.setattr(
        audition_module, "create_backend", lambda *args, **kwargs: FakeVoiceBackend()
    )
    results = audition(
        script,
        voices,
        tmp_path / "out",
        backend="mlx-1.5",
        model_dir=tmp_path / "model",
        config=PipelineConfig(),
    )
    assert len(results) == 2
    assert all(item["ok"] for item in results)
    assert (tmp_path / "out" / "voice-a.wav").is_file()
    assert (tmp_path / "out" / "audition.json").is_file()
