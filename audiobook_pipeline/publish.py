"""Package a rendered audiobook chapter as a podcast episode on Cloudflare R2."""

from __future__ import annotations

import os
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from email.utils import format_datetime
from pathlib import Path
from typing import Protocol
from urllib.parse import quote
from xml.etree import ElementTree as ET

ITUNES_NAMESPACE = "http://www.itunes.com/dtds/podcast-1.0.dtd"
ET.register_namespace("itunes", ITUNES_NAMESPACE)

DEFAULT_BITRATE = 64
DEFAULT_LANGUAGE = "zh-TW"
CATEGORY = "Arts"
AUDIO_MIME = "audio/x-m4a"
SUBCATEGORY = "Books"
COVER_SIZE = 1400
VERIFY_ATTEMPTS = 4
VERIFY_DELAY_SECONDS = 0.5


class PublishError(RuntimeError):
    """A publish step failed without a usable artifact."""


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""


class CommandRunner(Protocol):
    def run(self, command: Sequence[str]) -> CommandResult:
        """Run one command and return its completed result."""


class SubprocessRunner:
    """Run commands without a shell and capture their text output."""

    def run(self, command: Sequence[str]) -> CommandResult:
        completed = subprocess.run(
            list(command),
            capture_output=True,
            text=True,
            check=False,
        )
        return CommandResult(
            returncode=completed.returncode,
            stdout=completed.stdout,
            stderr=completed.stderr,
        )


@dataclass(frozen=True)
class RemoteHead:
    status: int | None
    content_length: int | None


class RemoteHeadClient(Protocol):
    def head(self, url: str) -> RemoteHead:
        """Return the public HTTP status and object size for a URL."""


class UrllibHeadClient:
    """Check public URLs with a plain HEAD request."""

    def __init__(self, timeout: float = 30.0) -> None:
        self.timeout = timeout

    def head(self, url: str) -> RemoteHead:
        request = urllib.request.Request(
            url,
            method="HEAD",
            headers={"Accept-Encoding": "identity"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw_length = response.headers.get("Content-Length")
                length = int(raw_length) if raw_length is not None else None
                return RemoteHead(status=response.status, content_length=length)
        except urllib.error.HTTPError as exc:
            return RemoteHead(status=exc.code, content_length=None)
        except (urllib.error.URLError, OSError, ValueError):
            return RemoteHead(status=None, content_length=None)


class Uploader(Protocol):
    def upload(self, key: str, path: Path, content_type: str) -> None:
        """Upload one local file to the object store."""


@dataclass
class WranglerUploader:
    bucket: str
    runner: CommandRunner

    def command(self, key: str, path: Path, content_type: str) -> list[str]:
        return [
            "wrangler",
            "r2",
            "object",
            "put",
            f"{self.bucket}/{key}",
            "--file",
            str(path),
            "--remote",
            "--content-type",
            content_type,
        ]

    def upload(self, key: str, path: Path, content_type: str) -> None:
        _run_checked(
            self.runner,
            self.command(key, path, content_type),
            f"upload {key}",
        )


@dataclass(frozen=True)
class PublishedObject:
    role: str
    key: str
    url: str
    path: str
    size: int
    content_type: str
    uploaded: bool


@dataclass(frozen=True)
class PublishResult:
    audio: PublishedObject
    cover: PublishedObject
    feed: PublishedObject
    skipped_upload: bool

    @property
    def feed_path(self) -> Path:
        return Path(self.feed.path)

    def as_dict(self) -> dict[str, object]:
        return {
            "skipped_upload": self.skipped_upload,
            "audio": asdict(self.audio),
            "cover": asdict(self.cover),
            "feed": asdict(self.feed),
        }


def normalize_prefix(prefix: str) -> str:
    """Return a safe object-key prefix, rejecting empty or traversing values."""

    value = (prefix or "").strip().strip("/")
    if not value:
        raise PublishError("--prefix must not be empty")
    parts = value.split("/")
    if (
        any(part in {"", ".", ".."} for part in parts)
        or "\\" in value
        or any(ord(character) < 32 for character in value)
    ):
        raise PublishError(f"unsafe --prefix: {prefix!r}")
    return value


def normalize_public_base(public_base: str) -> str:
    """Return a credential-free HTTP(S) public base without a trailing slash."""

    value = (public_base or "").strip()
    while value.endswith("/") and not value.endswith("://"):
        value = value[:-1]
    if not value.startswith(("https://", "http://")):
        raise PublishError("--public-base must start with https:// or http://")
    authority = value.split("://", 1)[1].split("/", 1)[0]
    if not authority:
        raise PublishError("--public-base must include a host")
    if "@" in authority:
        raise PublishError("--public-base must not contain credentials")
    if "?" in value or "#" in value:
        raise PublishError("--public-base must not contain a query or fragment")
    if any(character.isspace() for character in value):
        raise PublishError("--public-base must not contain whitespace")
    return value


def stable_guid(prefix: str, audio_name: str) -> str:
    """Return a deterministic episode GUID for one object-key identity."""

    identity = f"audiobook:{prefix}/{audio_name}"
    return f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, identity)}"


def format_duration(seconds: float) -> str:
    """Format seconds as the iTunes HH:MM:SS duration value."""

    total = round(seconds)
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def build_feed(
    *,
    title: str,
    author: str,
    description: str,
    language: str,
    audio_url: str,
    audio_length: int,
    cover_url: str,
    duration_seconds: float,
    guid: str,
    pub_date: datetime,
    channel_link: str,
) -> str:
    """Build a one-episode RSS 2.0 feed with Apple Podcasts metadata."""

    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = title
    ET.SubElement(channel, "link").text = channel_link
    ET.SubElement(channel, "description").text = description
    ET.SubElement(channel, "language").text = language
    ET.SubElement(channel, _itunes("author")).text = author
    ET.SubElement(channel, _itunes("summary")).text = description
    ET.SubElement(channel, _itunes("explicit")).text = "false"
    ET.SubElement(channel, _itunes("image"), {"href": cover_url})
    category = ET.SubElement(channel, _itunes("category"), {"text": CATEGORY})
    ET.SubElement(category, _itunes("category"), {"text": SUBCATEGORY})

    item = ET.SubElement(channel, "item")
    ET.SubElement(item, "title").text = title
    ET.SubElement(item, "link").text = audio_url
    ET.SubElement(item, "description").text = description
    ET.SubElement(item, _itunes("author")).text = author
    ET.SubElement(item, _itunes("title")).text = title
    ET.SubElement(item, _itunes("explicit")).text = "false"
    ET.SubElement(item, _itunes("duration")).text = format_duration(duration_seconds)
    ET.SubElement(item, "pubDate").text = format_datetime(pub_date)
    ET.SubElement(item, "guid", {"isPermaLink": "false"}).text = guid
    ET.SubElement(
        item,
        "enclosure",
        {
            "url": audio_url,
            "length": str(audio_length),
            "type": AUDIO_MIME,
        },
    )

    ET.indent(rss, space="  ")
    body = ET.tostring(rss, encoding="unicode")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + body + "\n"


def transcode_m4a(
    audio: str | Path,
    output: str | Path,
    bitrate: int,
    runner: CommandRunner,
) -> None:
    """Transcode source audio to mono AAC in an M4A container."""

    output = Path(output)
    temporary = output.with_name(f".tmp-{output.name}")
    command = [
        "ffmpeg",
        "-y",
        "-loglevel",
        "error",
        "-i",
        str(audio),
        "-vn",
        "-ac",
        "1",
        "-c:a",
        "aac",
        "-b:a",
        f"{bitrate}k",
        "-movflags",
        "+faststart",
        str(temporary),
    ]
    try:
        _run_checked(runner, command, "transcode M4A")
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)


def render_cover(
    cover: str | Path,
    output: str | Path,
    runner: CommandRunner,
) -> None:
    """Render a square JPEG cover padded to 1400x1400."""

    output = Path(output)
    temporary = output.with_name(f".tmp-{output.name}")
    filters = (
        f"scale={COVER_SIZE}:{COVER_SIZE}:force_original_aspect_ratio=decrease,"
        f"pad={COVER_SIZE}:{COVER_SIZE}:(ow-iw)/2:(oh-ih)/2:color=black"
    )
    command = [
        "ffmpeg",
        "-y",
        "-loglevel",
        "error",
        "-i",
        str(cover),
        "-vf",
        filters,
        "-frames:v",
        "1",
        "-q:v",
        "2",
        str(temporary),
    ]
    try:
        _run_checked(runner, command, "render cover")
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)


def probe_duration(audio: str | Path, runner: CommandRunner) -> float:
    """Read the media duration in seconds with ffprobe."""

    command = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(audio),
    ]
    result = _run_checked(runner, command, "probe duration")
    try:
        duration = float(result.stdout.strip())
    except ValueError as exc:
        raise PublishError(f"ffprobe returned no duration for {audio}") from exc
    if duration <= 0:
        raise PublishError(f"ffprobe returned a non-positive duration for {audio}")
    return duration


def publish(
    *,
    audio: str | Path,
    title: str,
    author: str,
    description: str,
    cover: str | Path,
    bucket: str = "",
    prefix: str,
    public_base: str,
    bitrate: int = DEFAULT_BITRATE,
    skip_upload: bool = False,
    force: bool = False,
    language: str = DEFAULT_LANGUAGE,
    output_dir: str | Path | None = None,
    runner: CommandRunner | None = None,
    remote: RemoteHeadClient | None = None,
    uploader: Uploader | None = None,
) -> PublishResult:
    """Package one episode and optionally upload it with verified object sizes."""

    clean_prefix = normalize_prefix(prefix)
    clean_base = normalize_public_base(public_base)
    if bitrate <= 0:
        raise PublishError("--bitrate must be positive")
    clean_bucket = bucket.strip()
    if not skip_upload and not clean_bucket:
        raise PublishError("--bucket is required unless --skip-upload is set")

    audio_path = Path(audio).expanduser().resolve()
    cover_path = Path(cover).expanduser().resolve()
    if not audio_path.is_file():
        raise PublishError(f"audio file not found: {audio_path}")
    if not cover_path.is_file():
        raise PublishError(f"cover file not found: {cover_path}")

    runner = runner or SubprocessRunner()
    destination = (
        Path(output_dir).expanduser().resolve()
        if output_dir is not None
        else audio_path.parent
    )
    destination.mkdir(parents=True, exist_ok=True)

    m4a_path = destination / f"{audio_path.stem}.m4a"
    cover_output = destination / f"{audio_path.stem}-cover.jpg"
    feed_path = destination / "feed.xml"

    for output in (m4a_path, cover_output, feed_path):
        if output in {audio_path, cover_path}:
            raise PublishError(
                f"output path {output} would overwrite an input source; "
                "pass distinct source and output files"
            )

    needs_transcode = (
        force
        or not m4a_path.exists()
        or audio_path.stat().st_mtime > m4a_path.stat().st_mtime
    )
    if needs_transcode:
        transcode_m4a(audio_path, m4a_path, bitrate, runner)
    if (
        force
        or not cover_output.exists()
        or cover_path.stat().st_mtime > cover_output.stat().st_mtime
    ):
        render_cover(cover_path, cover_output, runner)

    duration = probe_duration(m4a_path, runner)
    pub_date = datetime.fromtimestamp(m4a_path.stat().st_mtime, tz=UTC)
    audio_key = _object_key(clean_prefix, m4a_path.name)
    cover_key = _object_key(clean_prefix, cover_output.name)
    feed_key = _object_key(clean_prefix, feed_path.name)
    audio_url = _public_url(clean_base, audio_key)
    cover_url = _public_url(clean_base, cover_key)
    feed_url = _public_url(clean_base, feed_key)
    channel_link = feed_url

    feed_text = build_feed(
        title=title,
        author=author,
        description=description,
        language=language,
        audio_url=audio_url,
        audio_length=m4a_path.stat().st_size,
        cover_url=cover_url,
        duration_seconds=duration,
        guid=stable_guid(clean_prefix, m4a_path.name),
        pub_date=pub_date,
        channel_link=channel_link,
    )
    _write_text_atomic(feed_path, feed_text)

    entries = [
        ("audio", m4a_path, audio_key, audio_url, AUDIO_MIME),
        ("cover", cover_output, cover_key, cover_url, "image/jpeg"),
        (
            "feed",
            feed_path,
            feed_key,
            feed_url,
            "application/rss+xml; charset=utf-8",
        ),
    ]
    objects: dict[str, PublishedObject] = {}

    if skip_upload:
        for role, path, key, url, content_type in entries:
            objects[role] = _published(role, key, url, path, content_type, False)
    else:
        remote = remote or UrllibHeadClient()
        uploader = uploader or WranglerUploader(clean_bucket, runner)
        for role, path, key, url, content_type in entries:
            size = path.stat().st_size
            current = remote.head(url)
            already_present = (
                not force
                and current.status == 200
                and current.content_length == size
            )
            if not already_present:
                uploader.upload(key, path, content_type)
            objects[role] = _published(
                role,
                key,
                url,
                path,
                content_type,
                uploaded=not already_present,
            )
        for published in objects.values():
            _verify_public(remote, published)

    return PublishResult(
        audio=objects["audio"],
        cover=objects["cover"],
        feed=objects["feed"],
        skipped_upload=skip_upload,
    )


def _itunes(name: str) -> str:
    return f"{{{ITUNES_NAMESPACE}}}{name}"


def _run_checked(
    runner: CommandRunner,
    command: Sequence[str],
    action: str,
) -> CommandResult:
    result = runner.run(command)
    if result.returncode != 0:
        lines = (result.stderr or result.stdout).strip().splitlines()
        detail = f": {lines[-1]}" if lines else ""
        raise PublishError(f"{action} failed (exit {result.returncode}){detail}")
    return result


def _object_key(prefix: str, name: str) -> str:
    return f"{prefix}/{name}"


def _public_url(public_base: str, key: str) -> str:
    return f"{public_base}/{quote(key, safe='/')}"


def _write_text_atomic(path: Path, text: str) -> None:
    temporary = path.with_name(f".tmp-{path.name}")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


def _published(
    role: str,
    key: str,
    url: str,
    path: Path,
    content_type: str,
    uploaded: bool,
) -> PublishedObject:
    return PublishedObject(
        role=role,
        key=key,
        url=url,
        path=str(path),
        size=path.stat().st_size,
        content_type=content_type,
        uploaded=uploaded,
    )


def _verify_public(remote: RemoteHeadClient, published: PublishedObject) -> None:
    last = RemoteHead(status=None, content_length=None)
    for attempt in range(VERIFY_ATTEMPTS):
        last = remote.head(published.url)
        if last.status == 200 and last.content_length == published.size:
            return
        if attempt + 1 < VERIFY_ATTEMPTS:
            time.sleep(VERIFY_DELAY_SECONDS)
    raise PublishError(
        "public verification failed for "
        f"{published.key}: status={last.status}, "
        f"content-length={last.content_length}, expected={published.size}"
    )
