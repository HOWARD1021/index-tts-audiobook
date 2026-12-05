import pytest

from audiobook_pipeline import cli
from audiobook_pipeline.cli import build_parser, main


def test_render_accepts_mlx_backend_without_project_root():
    args = build_parser().parse_args(
        [
            "render",
            "--backend",
            "mlx-1.5",
            "--script",
            "chapter.md",
            "--output",
            "chapter.wav",
            "--model-dir",
            "/external/model",
            "--prompt",
            "/external/prompt.wav",
        ]
    )
    assert args.backend == "mlx-1.5"
    assert args.project_root is None


def test_render_rejects_unknown_backend():
    with pytest.raises(SystemExit):
        build_parser().parse_args(
            [
                "render",
                "--backend",
                "unknown",
                "--script",
                "chapter.md",
                "--output",
                "chapter.wav",
                "--prompt",
                "prompt.wav",
            ]
        )


def test_publish_parser_accepts_all_flags():
    args = build_parser().parse_args(
        [
            "publish",
            "--audio",
            "chapter.wav",
            "--title",
            "Book",
            "--author",
            "Author",
            "--desc",
            "Description",
            "--cover",
            "cover.png",
            "--bucket",
            "bucket",
            "--prefix",
            "ghost",
            "--public-base",
            "https://cdn.example",
            "--bitrate",
            "64",
            "--skip-upload",
            "--force",
        ]
    )
    assert args.command == "publish"
    assert args.description == "Description"
    assert args.skip_upload and args.force


def test_publish_main_rejects_empty_prefix(tmp_path):
    audio = tmp_path / "chapter.wav"
    audio.write_bytes(b"wav")
    cover = tmp_path / "cover.png"
    cover.write_bytes(b"png")
    with pytest.raises(SystemExit, match="prefix"):
        main(
            [
                "publish",
                "--audio",
                str(audio),
                "--title",
                "Book",
                "--author",
                "Author",
                "--desc",
                "Description",
                "--cover",
                str(cover),
                "--prefix",
                "  ",
                "--public-base",
                "https://cdn.example",
                "--skip-upload",
            ]
        )


def test_publish_main_prints_feed_path(monkeypatch, capsys):
    captured = {}

    class FakeResult:
        def as_dict(self):
            return {"feed": {"path": "/tmp/feed.xml"}}

    def fake_publish(**kwargs):
        captured.update(kwargs)
        return FakeResult()

    monkeypatch.setattr(cli, "publish", fake_publish)
    code = main(
        [
            "publish",
            "--audio",
            "chapter.wav",
            "--title",
            "Book",
            "--author",
            "Author",
            "--desc",
            "Description",
            "--cover",
            "cover.png",
            "--prefix",
            "ghost",
            "--public-base",
            "https://cdn.example",
            "--skip-upload",
        ]
    )
    assert code == 0
    assert "/tmp/feed.xml" in capsys.readouterr().out
    assert captured["prefix"] == "ghost"
    assert captured["skip_upload"] is True
