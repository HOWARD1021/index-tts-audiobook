from audiobook_pipeline.cli import main
from audiobook_pipeline.config import PipelineConfig
from audiobook_pipeline.emotion import _score, build_emotion_plan


def test_question_raises_surprise():
    plain = _score("This is a plain declarative sentence.", False, False)
    question = _score("Why would anyone accept that?", False, False)
    assert question["vector"][6] > plain["vector"][6]


def test_plan_has_valid_vectors_and_text_guards(tmp_path):
    script = tmp_path / "preview.md"
    script.write_text(
        "Most teams ask for a small speedup and keep the same plan.\n\n"
        "Why is a ten-times improvement often easier than ten percent?\n\n"
        "Be more ambitious than feels reasonable and give the agent a bigger goal.",
        encoding="utf-8",
    )
    plan = build_emotion_plan(script, PipelineConfig())
    assert plan
    for entry in plan.values():
        assert len(entry["vector"]) == 8
        assert sum(entry["vector"]) <= 0.8
        assert 0.9 <= entry["speed"] <= 1.12
        assert len(entry["text_sha256"]) == 64


def test_cli_emotion_plan_writes_json(tmp_path):
    script = tmp_path / "preview.md"
    script.write_text("A short line.\n\nAnother short line.", encoding="utf-8")
    output = tmp_path / "plan.json"
    assert main(["emotion-plan", "--script", str(script), "--output", str(output)]) == 0
    assert output.is_file()
    assert '"vector"' in output.read_text(encoding="utf-8")
