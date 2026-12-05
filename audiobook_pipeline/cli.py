"""Command-line entry points for preparation, planning, validation, and render."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path

os.environ.setdefault("USE_TF", "0")
os.environ.setdefault("TF_ENABLE_ONEDNN_OPTS", "0")

from .audio import normalize_wav, validate_wav
from .audition import audition
from .emotion import build_emotion_plan
from .backends import BACKEND_NAMES, INDEXTTS_25, output_format_for
from .config import load_config, with_overrides
from .publish import PublishError, publish
from .runner import plan_chapter, render_batch, render_chapter
from .text import prepare_file


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="audiobook")
    subparsers = parser.add_subparsers(dest="command", required=True)

    prepare = subparsers.add_parser(
        "prepare", help="derive a Simplified narration script"
    )
    prepare.add_argument("--input", required=True)
    prepare.add_argument("--output", required=True)
    prepare.add_argument("--keep-headings", action="store_true")

    plan = subparsers.add_parser("plan", help="inspect chunks without loading a model")
    plan.add_argument("--script", required=True)
    plan.add_argument("--config")
    plan.add_argument("--max-chars", type=int)

    validate = subparsers.add_parser("validate", help="validate a generated WAV")
    validate.add_argument("--wav", required=True)
    validate.add_argument("--text-chars", type=int)
    validate.add_argument("--config")
    validate.add_argument("--backend", choices=BACKEND_NAMES, default=INDEXTTS_25)

    render = subparsers.add_parser(
        "render", help="render a chapter with a selected backend"
    )
    render.add_argument("--backend", choices=BACKEND_NAMES, default=INDEXTTS_25)
    render.add_argument("--script", required=True)
    render.add_argument("--output", required=True)
    render.add_argument("--project-root")
    render.add_argument("--prompt", required=True)
    render.add_argument("--config")
    render.add_argument("--model-dir")
    render.add_argument("--device")
    render.add_argument("--dry-run", action="store_true")
    render.add_argument("--normalize", action="store_true")
    render.add_argument("--emotion-plan")

    batch = subparsers.add_parser(
        "render-batch", help="render several chapters with one model load"
    )
    batch.add_argument("--script-dir", required=True)
    batch.add_argument("--pattern", default="*.md")
    batch.add_argument("--output-dir", required=True)
    batch.add_argument("--backend", choices=BACKEND_NAMES, default=INDEXTTS_25)
    batch.add_argument("--project-root")
    batch.add_argument("--prompt", required=True)
    batch.add_argument("--config")
    batch.add_argument("--model-dir")
    batch.add_argument("--device")
    batch.add_argument("--sync-dir")
    batch.add_argument("--normalize", action="store_true")
    batch.add_argument("--emotion-plan")

    voice_test = subparsers.add_parser("audition", help="compare speaker references")
    voice_test.add_argument("--script", required=True)
    voice_test.add_argument("--voice", action="append", required=True)
    voice_test.add_argument("--output-dir", required=True)
    voice_test.add_argument("--backend", choices=BACKEND_NAMES, default=INDEXTTS_25)
    voice_test.add_argument("--project-root")
    voice_test.add_argument("--model-dir")
    voice_test.add_argument("--config")
    voice_test.add_argument("--device")

    emotion = subparsers.add_parser("emotion-plan", help="generate a per-chunk emotion plan")
    emotion.add_argument("--script", required=True)
    emotion.add_argument("--output", required=True)
    emotion.add_argument("--config")

    publish_parser = subparsers.add_parser(
        "publish", help="package and optionally upload a podcast episode"
    )
    publish_parser.add_argument("--audio", required=True)
    publish_parser.add_argument("--title", required=True)
    publish_parser.add_argument("--author", required=True)
    publish_parser.add_argument("--desc", required=True, dest="description")
    publish_parser.add_argument("--cover", required=True)
    publish_parser.add_argument("--bucket", default="")
    publish_parser.add_argument("--prefix", required=True)
    publish_parser.add_argument("--public-base", required=True)
    publish_parser.add_argument("--bitrate", type=int, default=64)
    publish_parser.add_argument("--skip-upload", action="store_true")
    publish_parser.add_argument("--force", action="store_true")

    return parser


def _normalize_output(path: Path, backend: str, config) -> None:
    normalize_wav(path)
    fmt = output_format_for(backend, config)
    result = validate_wav(
        path,
        expected_sample_rate=fmt.sample_rate,
        expected_channels=fmt.channels,
        expected_subtype=fmt.subtype,
        max_clipping_ratio=config.max_clipping_ratio,
    )
    manifest = path.with_suffix(".manifest.json")
    if manifest.is_file():
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["normalized"] = True
        data["final_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        data["final_audio"] = {
            "peak_dbfs": result.peak_dbfs,
            "rms_dbfs": result.rms_dbfs,
            "clipping_ratio": result.clipping_ratio,
            "dc_offset": result.dc_offset,
            "longest_silence_seconds": result.longest_silence_seconds,
            "warnings": list(result.warnings),
        }
        manifest.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    print(json.dumps(result.__dict__, ensure_ascii=False, indent=2))
    if not result.ok:
        raise SystemExit("normalized audio failed validation")


def _load_emotion_plan(path: str | None, script: str, config) -> dict | None:
    if not path:
        return None
    if path == "auto":
        return build_emotion_plan(script, config)
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    for key, entry in data.items():
        if not key.isdigit() or not isinstance(entry, dict):
            continue
        vector = entry.get("vector")
        if vector is not None and len(vector) != 8:
            raise SystemExit(f"emotion plan chunk {key}: vector must have 8 values")
        speed = entry.get("speed")
        if speed is not None and not 0.75 <= float(speed) <= 1.3:
            raise SystemExit(f"emotion plan chunk {key}: speed outside 0.75-1.3")
    return data


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "prepare":
        prepare_file(args.input, args.output, remove_headings=not args.keep_headings)
        return 0

    if args.command == "publish":
        try:
            published = publish(
                audio=args.audio,
                title=args.title,
                author=args.author,
                description=args.description,
                cover=args.cover,
                bucket=args.bucket,
                prefix=args.prefix,
                public_base=args.public_base,
                bitrate=args.bitrate,
                skip_upload=args.skip_upload,
                force=args.force,
            )
        except PublishError as exc:
            raise SystemExit(str(exc)) from exc
        print(json.dumps(published.as_dict(), ensure_ascii=False, indent=2))
        return 0

    config = load_config(args.config)
    if args.command == "plan":
        if args.max_chars is not None:
            config = with_overrides(config, max_chunk_chars=args.max_chars)
        print(
            json.dumps(plan_chapter(args.script, config), ensure_ascii=False, indent=2)
        )
        return 0

    if args.command == "validate":
        output_format = output_format_for(args.backend, config)
        result = validate_wav(
            args.wav,
            expected_sample_rate=output_format.sample_rate,
            expected_channels=output_format.channels,
            expected_subtype=output_format.subtype,
            max_seconds_per_char=config.max_seconds_per_char
            if args.text_chars
            else None,
            text_characters=args.text_chars,
            max_clipping_ratio=config.max_clipping_ratio,
            max_dc_offset=config.max_dc_offset,
            max_silence_seconds=config.max_silence_seconds,
        )
        print(json.dumps(result.__dict__, ensure_ascii=False, indent=2))
        return 0 if result.ok else 1

    if args.command == "render":
        if args.device:
            config = with_overrides(config, device=args.device)
        render_chapter(
            args.script,
            args.output,
            backend=args.backend,
            project_root=args.project_root,
            prompt_wav=args.prompt,
            config=config,
            model_dir=args.model_dir,
            dry_run=args.dry_run,
            emotion_plan=_load_emotion_plan(args.emotion_plan, args.script, config),
        )
        if not args.dry_run and args.emotion_plan == "auto":
            plan = build_emotion_plan(args.script, config)
            Path(args.output).with_suffix(".emotion-plan.json").write_text(
                json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
        if args.dry_run:
            print(
                json.dumps(
                    {
                        "backend": args.backend,
                        "output": str(Path(args.output).expanduser().resolve()),
                        "chunks": plan_chapter(args.script, config),
                        "output_format": output_format_for(
                            args.backend, config
                        ).as_dict(),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        elif args.normalize:
            _normalize_output(
                Path(args.output).expanduser().resolve(), args.backend, config
            )
        return 0

    if args.command == "render-batch":
        if args.device:
            config = with_overrides(config, device=args.device)
        scripts = sorted(Path(args.script_dir).expanduser().glob(args.pattern))
        if not scripts:
            raise SystemExit(f"no scripts matched {args.pattern} in {args.script_dir}")
        auto_plans = (
            [build_emotion_plan(script, config) for script in scripts]
            if args.emotion_plan == "auto"
            else None
        )
        outputs = render_batch(
            scripts,
            args.output_dir,
            backend=args.backend,
            project_root=args.project_root,
            prompt_wav=args.prompt,
            config=config,
            model_dir=args.model_dir,
            sync_dir=args.sync_dir,
            emotion_plan=(
                None
                if auto_plans
                else _load_emotion_plan(args.emotion_plan, scripts[0], config)
            ),
            emotion_plans=auto_plans,
        )
        if auto_plans:
            for plan, output in zip(auto_plans, outputs):
                output.with_suffix(".emotion-plan.json").write_text(
                    json.dumps(plan, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
        if args.normalize:
            for output in outputs:
                _normalize_output(output, args.backend, config)
        print(
            json.dumps(
                {"chapters": len(outputs), "outputs": [str(path) for path in outputs]},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.command == "emotion-plan":
        plan = build_emotion_plan(args.script, config)
        Path(args.output).write_text(
            json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(json.dumps({"chunks": len(plan), "output": args.output}, indent=2))
        return 0

    if args.command == "audition":
        if args.device:
            config = with_overrides(config, device=args.device)
        results = audition(
            args.script,
            args.voice,
            args.output_dir,
            backend=args.backend,
            project_root=args.project_root,
            model_dir=args.model_dir,
            config=config,
        )
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 0 if all(item["ok"] for item in results) else 1

    return 2
