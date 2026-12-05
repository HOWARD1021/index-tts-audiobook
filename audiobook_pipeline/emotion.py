"""Deterministic per-chunk emotion planning from narration text."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .config import PipelineConfig
from .runner import plan_chunks, sha256_text

EMOTIONS = (
    "happy",
    "angry",
    "sad",
    "afraid",
    "disgusted",
    "melancholic",
    "surprised",
    "calm",
)
IMPERATIVE = re.compile(
    r"^(be|do|don't|never|give|stop|start|try|ask|build|kill|ship|check|decide|make)\b",
    re.I,
)
CONTRAST = re.compile(r"\b(but|however|instead|yet|not|never)\b", re.I)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _score(text: str, first: bool, last: bool) -> dict[str, Any]:
    vector = [0.30, 0.0, 0.0, 0.0, 0.0, 0.0, 0.15, 0.25]
    speed = 1.0
    sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", text) if part.strip()]
    words = len(re.findall(r"\b[\w'-]+\b", text))
    avg_words = words / max(len(sentences), 1)

    if first:
        vector[6] += 0.05
        vector[7] += 0.05
        speed = 0.95
    if last:
        vector[0] += 0.10
        vector[7] += 0.05
        speed += 0.03
    if "?" in text:
        vector[6] += 0.15
        vector[0] += 0.05
    if "!" in text:
        vector[0] += 0.15
        speed += 0.02
    if IMPERATIVE.search(text):
        vector[0] += 0.10
        vector[7] = max(0.0, vector[7] - 0.10)
        speed += 0.05
    if CONTRAST.search(text):
        vector[6] += 0.05
        vector[7] = max(0.0, vector[7] - 0.05)
    if re.search(r"\d", text):
        vector[6] += 0.05
    if avg_words > 28:
        vector[7] += 0.10
        speed -= 0.04
    elif avg_words < 10:
        vector[0] += 0.05
        speed += 0.03
    if '"' in text or "\u201c" in text:
        vector[7] += 0.05
        vector[5] += 0.05

    vector = [_clamp(round(value, 2), 0.0, 0.5) for value in vector]
    total = sum(vector)
    if total > 0.8:
        vector = [round(value * 0.8 / total, 2) for value in vector]
    return {"vector": vector, "alpha": 1.0, "speed": round(_clamp(speed, 0.9, 1.12), 2)}


def build_emotion_plan(
    script: str | Path, config: PipelineConfig
) -> dict[str, dict[str, Any]]:
    """Build a stable plan keyed by chunk index with a text guard."""

    chunks = plan_chunks(script, config)
    plan: dict[str, dict[str, Any]] = {}
    for position, chunk in enumerate(chunks):
        entry = _score(
            chunk.text,
            first=position == 0,
            last=position == len(chunks) - 1,
        )
        entry["text_sha256"] = sha256_text(chunk.text)
        plan[str(chunk.index)] = entry
    return plan
