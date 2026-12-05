from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

import audiobook_pipeline.publish as publish_module
from audiobook_pipeline.publish import (
    AUDIO_MIME,
    ITUNES_NAMESPACE,
    CommandResult,
    PublishError,
    RemoteHead,
    WranglerUploader,
    build_feed,
    format_duration,
    normalize_prefix,
    normalize_public_base,
    publish,
    stable_guid,
)

BASE = "https://cdn.example"


class FakeRunner:
    def __init__(self) -> None:
        self.commands: list[list[str]] = []

    def run(self, command):
        self.commands.append(list(command))
        if command[0] == "ffmpeg":
            target = Path(command[-1])
            target.write_bytes(b"cover-bytes" if "-vf" in command else b"m4a-bytes")
            return CommandResult(returncode=0)
        if command[0] == "ffprobe":
            return CommandResult(returncode=0, stdout="3661.2\n")
        return CommandResult(returncode=0)


class FakeRemote:
    def __init__(self) -> None:
        self.objects: dict[str, int] = {}
        self.calls: list[str] = []

    def head(self, url: str) -> RemoteHead:
        self.calls.append(url)
        size = self.objects.get(url)
        if size is None:
            return RemoteHead(status=404, content_length=None)
        return RemoteHead(status=200, content_length=size)


class FakeUploader:
    def __init__(self, remote: FakeRemote) -> None:
        self.remote = remote
        self.uploads: list[tuple[str, str, str]] = []

    def upload(self, key: str, path: Path, content_type: str) -> None:
        self.uploads.append((key, Path(path).name, content_type))
        self.remote.objects[f"{BASE}/{key}"] = Path(path).stat().st_size


class RunnerRemote:
    """Derive remote sizes from successful fake wrangler commands."""

    def __init__(self, runner: FakeRunner) -> None:
        self.runner = runner

    def head(self, url: str) -> RemoteHead:
        key = url.removeprefix(f"{BASE}/")
        for command in reversed(self.runner.commands):
            if command[0] == "wrangler" and command[4] == f"bucket/{key}":
                path = Path(command[command.index("--file") + 1])
                return RemoteHead(status=200, content_length=path.stat().st_size)
        return RemoteHead(status=404, content_length=None)


def _fixture(tmp_path: Path) -> dict:
    audio = tmp_path / "01-chapter.wav"
    audio.write_bytes(b"wav-data" * 100)
    cover = tmp_path / "source-cover.png"
    cover.write_bytes(b"png-data" * 50)
    return {
        "audio": audio,
        "title": "A & B",
        "author": "Narrator",
        "description": "Chapter <one>",
        "cover": cover,
        "bucket": "howard-audiobooks",
        "prefix": "ghost-gift",
        "public_base": BASE,
        "runner": FakeRunner(),
    }


def test_skip_upload_writes_feed_with_prefixed_urls(tmp_path):
    fixture = _fixture(tmp_path)
    result = publish(**fixture, skip_upload=True)

    assert result.feed_path == tmp_path / "feed.xml"
    assert result.feed_path.is_file()
    assert result.audio.url == f"{BASE}/ghost-gift/01-chapter.m4a"
    assert result.cover.url == f"{BASE}/ghost-gift/01-chapter-cover.jpg"
    assert result.feed.url == f"{BASE}/ghost-gift/feed.xml"

    root = ET.parse(result.feed_path).getroot()
    assert root.tag == "rss"
    channel = root.find("channel")
    assert channel is not None
    assert channel.findtext("language") == "zh-TW"
    assert channel.findtext("link") == result.feed.url
    assert channel.findtext("title") == "A & B"
    category = channel.find(f"{{{ITUNES_NAMESPACE}}}category")
    assert category is not None and category.get("text") == "Arts"
    subcategory = category.find(f"{{{ITUNES_NAMESPACE}}}category")
    assert subcategory is not None and subcategory.get("text") == "Books"

    item = channel.find("item")
    assert item is not None
    enclosure = item.find("enclosure")
    assert enclosure is not None
    assert enclosure.get("url") == result.audio.url
    assert enclosure.get("type") == AUDIO_MIME == "audio/x-m4a"
    assert int(enclosure.get("length")) == Path(result.audio.path).stat().st_size
    assert (
        item.findtext(f"{{{ITUNES_NAMESPACE}}}duration") == "01:01:01"
    )
    assert item.findtext("guid") == stable_guid(
        "ghost-gift", "01-chapter.m4a"
    )


def test_feed_is_stable_across_skip_upload_runs(tmp_path):
    fixture = _fixture(tmp_path)
    first = publish(**fixture, skip_upload=True).feed_path.read_text(encoding="utf-8")
    second = publish(**fixture, skip_upload=True).feed_path.read_text(encoding="utf-8")
    assert first == second


def test_upload_order_content_types_and_idempotent_skip(tmp_path):
    fixture = _fixture(tmp_path)
    remote = FakeRemote()
    uploader = FakeUploader(remote)

    first = publish(**fixture, remote=remote, uploader=uploader)
    assert [item[0] for item in uploader.uploads] == [
        "ghost-gift/01-chapter.m4a",
        "ghost-gift/01-chapter-cover.jpg",
        "ghost-gift/feed.xml",
    ]
    assert [item[2] for item in uploader.uploads] == [
        "audio/x-m4a",
        "image/jpeg",
        "application/rss+xml; charset=utf-8",
    ]
    assert first.audio.uploaded and first.cover.uploaded and first.feed.uploaded

    count = len(uploader.uploads)
    second = publish(**fixture, remote=remote, uploader=uploader)
    assert len(uploader.uploads) == count
    assert not second.audio.uploaded
    assert not second.cover.uploaded
    assert not second.feed.uploaded

    forced = publish(**fixture, remote=remote, uploader=uploader, force=True)
    assert len(uploader.uploads) == count + 3
    assert forced.audio.uploaded and forced.cover.uploaded and forced.feed.uploaded


def test_same_path_m4a_input_is_refused(tmp_path):
    audio = tmp_path / "episode.m4a"
    audio.write_bytes(b"existing-m4a")
    cover = tmp_path / "cover.png"
    cover.write_bytes(b"png")
    with pytest.raises(PublishError, match="source"):
        publish(
            audio=audio,
            title="Book",
            author="Author",
            description="Description",
            cover=cover,
            prefix="ghost",
            public_base=BASE,
            skip_upload=True,
        )
    assert audio.read_bytes() == b"existing-m4a"


def test_same_path_cover_input_is_refused(tmp_path):
    audio = tmp_path / "chapter.wav"
    audio.write_bytes(b"wav")
    cover = tmp_path / "chapter-cover.jpg"
    cover.write_bytes(b"existing-cover")
    with pytest.raises(PublishError, match="source"):
        publish(
            audio=audio,
            title="Book",
            author="Author",
            description="Description",
            cover=cover,
            prefix="ghost",
            public_base=BASE,
            skip_upload=True,
        )
    assert cover.read_bytes() == b"existing-cover"


def test_encode_and_cover_flags_are_locked(tmp_path):
    fixture = _fixture(tmp_path)
    runner = fixture["runner"]
    publish(**fixture, skip_upload=True)

    ffmpeg = [command for command in runner.commands if command[0] == "ffmpeg"]
    transcode = next(command for command in ffmpeg if "-c:a" in command)
    assert transcode[transcode.index("-ac") + 1] == "1"
    assert transcode[transcode.index("-c:a") + 1] == "aac"
    assert transcode[transcode.index("-b:a") + 1] == "64k"
    assert "+faststart" in transcode

    cover = next(command for command in ffmpeg if "-vf" in command)
    video_filter = cover[cover.index("-vf") + 1]
    assert "scale=1400:1400" in video_filter
    assert "pad=1400:1400" in video_filter


def test_wrangler_uploader_uses_remote_and_explicit_content_type():
    runner = FakeRunner()
    uploader = WranglerUploader("howard-audiobooks", runner)
    uploader.upload("book/feed.xml", Path("/tmp/feed.xml"), "application/rss+xml")

    command = runner.commands[0]
    assert command[:5] == [
        "wrangler",
        "r2",
        "object",
        "put",
        "howard-audiobooks/book/feed.xml",
    ]
    assert command[command.index("--remote")] == "--remote"
    assert command[command.index("--content-type") + 1] == "application/rss+xml"


def test_upload_commands_follow_audio_cover_feed_order(tmp_path):
    fixture = _fixture(tmp_path)
    fixture["bucket"] = "bucket"
    runner = fixture["runner"]
    publish(**fixture, remote=RunnerRemote(runner))

    commands = [command for command in runner.commands if command[0] == "wrangler"]
    assert [command[4] for command in commands] == [
        "bucket/ghost-gift/01-chapter.m4a",
        "bucket/ghost-gift/01-chapter-cover.jpg",
        "bucket/ghost-gift/feed.xml",
    ]
    assert all("--remote" in command for command in commands)


def test_public_size_mismatch_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(publish_module, "VERIFY_DELAY_SECONDS", 0)
    fixture = _fixture(tmp_path)

    class WrongSizeRemote(FakeRemote):
        def head(self, url: str) -> RemoteHead:
            if url in self.objects:
                return RemoteHead(status=200, content_length=1)
            return RemoteHead(status=404, content_length=None)

    remote = WrongSizeRemote()
    with pytest.raises(PublishError, match="content-length=1"):
        publish(**fixture, remote=remote, uploader=FakeUploader(remote))


@pytest.mark.parametrize("prefix", ["", "   ", "/", "a/../b", "a\\b"])
def test_prefix_rejects_empty_or_unsafe_values(prefix):
    with pytest.raises(PublishError):
        normalize_prefix(prefix)


def test_public_base_rejects_credentials():
    with pytest.raises(PublishError):
        normalize_public_base("https://user:secret@cdn.example")
    with pytest.raises(PublishError, match="host"):
        normalize_public_base("https://")


@pytest.mark.parametrize(
    "public_base", ["https://cdn.example/?token=secret", "https://cdn.example/#x"]
)
def test_public_base_rejects_query_or_fragment(public_base):
    with pytest.raises(PublishError, match="query or fragment"):
        normalize_public_base(public_base)


def test_public_base_rejects_whitespace():
    with pytest.raises(PublishError, match="whitespace"):
        normalize_public_base("https://cdn.example/a b")


def test_bucket_required_without_skip_upload(tmp_path):
    fixture = _fixture(tmp_path)
    with pytest.raises(PublishError, match="bucket"):
        publish(**{**fixture, "bucket": ""})


def test_duration_format_and_feed_escaping():
    assert format_duration(0) == "00:00:00"
    assert format_duration(3661.2) == "01:01:01"
    feed = build_feed(
        title="A & <B>",
        author="Narrator",
        description="x & y",
        language="zh-TW",
        audio_url="https://cdn.example/p/episode.m4a",
        audio_length=12,
        cover_url="https://cdn.example/p/cover.jpg",
        duration_seconds=59,
        guid="urn:uuid:test",
        pub_date=datetime(2026, 12, 5, tzinfo=UTC),
        channel_link="https://cdn.example/p/",
    )
    item = ET.fromstring(feed).find("channel/item")
    assert item is not None
    assert item.findtext("title") == "A & <B>"
