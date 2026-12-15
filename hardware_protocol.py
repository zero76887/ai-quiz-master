"""Line protocol and text rules shared by the PC controller and the Arduino sketch."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

COLS = 16
QUESTION_PHASE_MS = 10000
OPTION_PHASE_MS = 5000
ANSWER_WINDOW_MS = 10000
FEEDBACK_MS = 2500
SCROLL_STEP_MS = 250
# One 16-char row shows at once; the scroll reveals one more char per step.
# The two-char margin keeps the first and last frames readable.
QUESTION_MAX_CHARS = COLS + QUESTION_PHASE_MS // SCROLL_STEP_MS - 2
OPTION_MAX_CHARS = COLS + OPTION_PHASE_MS // SCROLL_STEP_MS - 2
LINE_MAX_BYTES = 256

_WS_RE = re.compile(r"\s+")
_ID_RE = re.compile(r"^[A-Za-z0-9_.\-]+$")
_PRINTABLE_ASCII_RE = re.compile(r"^[\x20-\x7e]*$")


def sanitize_field(text: str) -> str:
    """Make text safe for one protocol field: no '|', one-line, single spaces."""
    return _WS_RE.sub(" ", str(text).replace("|", "/")).strip()


def format_question(q: dict) -> str:
    options = q["options"]
    fields = ["Q", sanitize_field(q["id"]), sanitize_field(q["text"])]
    fields.extend(sanitize_field(option) for option in options)
    return "|".join(fields)


def format_result(question_id: str, correct: bool, score: int, answered: int, correct_index: int) -> str:
    return f"RESULT|{question_id}|{1 if correct else 0}|{score}|{answered}|{correct_index}"


def format_end(score: int, total: int) -> str:
    return f"END|{score}|{total}"


@dataclass(frozen=True)
class DeviceEvent:
    kind: str
    question_id: str | None = None
    index: int | None = None


def parse_device_line(line: str) -> DeviceEvent | None:
    """Parse one Arduino line; return None for anything malformed."""
    if not isinstance(line, str):
        return None
    parts = line.strip("\r\n").split("|")
    kind = parts[0]
    if kind == "READY":
        return DeviceEvent("READY") if len(parts) == 1 else None
    if kind in ("ANSWER_READY", "TIMEOUT", "NEXT"):
        if len(parts) == 2 and _ID_RE.match(parts[1]):
            return DeviceEvent(kind, parts[1])
        return None
    if kind == "ANSWER":
        if len(parts) == 3 and _ID_RE.match(parts[1]) and parts[2] in ("0", "1", "2", "3"):
            return DeviceEvent(kind, parts[1], int(parts[2]))
        return None
    return None


@dataclass
class Preflight:
    errors: dict[str, list[str]] = field(default_factory=dict)
    warnings: dict[str, list[str]] = field(default_factory=dict)


def preflight(questions: list[dict]) -> Preflight:
    """Check every question fits the 16x2 LCD timing and the ASCII-only link."""
    result = Preflight()
    for q in questions:
        qid = q["id"]
        errors: list[str] = []
        warnings: list[str] = []
        fields = [("text", q["text"], QUESTION_MAX_CHARS)]
        for letter, option in zip("ABCD", q["options"]):
            fields.append((f"option {letter}", option, OPTION_MAX_CHARS))
        for name, raw, limit in fields:
            clean = sanitize_field(raw)
            if not _PRINTABLE_ASCII_RE.match(clean):
                errors.append(f"{name}: non-ASCII characters (LCD shows ASCII only)")
            if len(clean) > limit:
                errors.append(f"{name}: {len(clean)} chars, limit {limit}")
            if "\\" in clean or "~" in clean:
                warnings.append(f"{name}: '\\' or '~' may render as another symbol on the LCD")
        if not _ID_RE.match(str(qid)):
            errors.append("id: must be letters, digits, '_', '.', '-'")
        if errors:
            result.errors[qid] = errors
        if warnings:
            result.warnings[qid] = warnings
    return result
