"""Turn OCR lines into something an agent can read, search and trust only as data."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from cella.core.models import Box, Line, Word, union

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f​-‏ -‮⁠-⁤﻿]")
_LOOKALIKE = re.compile(r"[A-Za-z]\d|\d[A-Za-z]")
_SUSPECT = re.compile(r"\d|[A-Z]{3}")
# OCR confuses these; fold both sides of a search to the same letter.
_FOLD = str.maketrans("0|1!5$8", "oll1ssb")
_DASHES = str.maketrans("—–‐‑−", "-----")
# OCR puts spaces around path and URL punctuation: `links .txt`, `https : //host . com`.
_PUNCT_GAP = re.compile(r"\s+(?=[.:/\\])|(?<=[./\\])\s+|(?<=:)\s+(?=/)")
# A terminal's caret after its prompt reads as a letter: `PS C:\repo>I`.
_CARET = re.compile(r"(?<=[>$#])\s*[I|_l]$")


def clean(s: str) -> str:
    return _CONTROL.sub("", s)


def lookalike(word: str) -> bool:
    return bool(_LOOKALIKE.search(word))


def suspect(line: Line) -> bool:
    """Lines where a lookalike misread would hide: any digit, or a run of capitals (an ID
    misread as `T-IO 34` has no letter-digit mix left to flag)."""
    return bool(_SUSPECT.search(line.text))


def agree(a: str, b: str) -> bool:
    """Same reading apart from spacing, which the two engines split differently."""
    return "".join(a.split()) == "".join(b.split())


def wrap_untrusted(text: str) -> str:
    text = text.replace("</screen_text", "&lt;/screen_text")
    return f'<screen_text source="ocr" untrusted="true">\n{text}\n</screen_text>'


def _page(lines: list[Line], offset: int, limit: int) -> tuple[list[Line], str]:
    page = lines[offset : offset + limit]
    end = offset + len(page)
    note = ""
    if end < len(lines):
        note = (
            f"\n[truncated: lines {offset}-{end - 1} of {len(lines)}; "
            f"pass offset={end}, a region, or use cella_find]"
        )
    return page, note


def format_concise(
    lines: list[Line], offset: int = 0, limit: int = 200, alt: dict[int, str] | None = None
) -> str:
    """alt holds second readings by line index; one that disagrees is shown after a `|`."""
    alt = alt or {}
    page, note = _page(lines, offset, limit)
    out = []
    for n, ln in enumerate(page, offset):
        text = clean(ln.text)
        row = f"L{n} {text}"
        if n in alt and not agree(alt[n], text):
            row += f" | verify: {alt[n]}"
        out.append(row)
    return wrap_untrusted("\n".join(out) or "(no text)") + note


def format_detailed(
    lines: list[Line], offset: int = 0, limit: int = 200, alt: dict[int, str] | None = None
) -> str:
    alt = alt or {}
    page, note = _page(lines, offset, limit)
    out = [
        {
            "ref": f"L{n}",
            "text": clean(ln.text),
            "box": ln.box,
            "words": [
                {
                    "text": clean(w.text),
                    "box": w.box,
                    **({"lookalike": True} if lookalike(w.text) else {}),
                }
                for w in ln.words
            ],
            **({"verify": alt[n], "agree": agree(alt[n], ln.text)} if n in alt else {}),
        }
        for n, ln in enumerate(page, offset)
    ]
    return wrap_untrusted(json.dumps(out, separators=(",", ":"))) + note


@dataclass(frozen=True)
class Match:
    ref: str
    text: str
    box: Box
    center: tuple[int, int]


def normalize(s: str) -> str:
    """Undo what OCR does to punctuation: dashes of any kind (and runs of them) as `-`/`--`,
    spaces it puts around `.`, `/`, `\\` and `:`, and a caret read as a letter after a
    prompt."""
    s = re.sub(r"-{2,}", "--", clean(s).translate(_DASHES))
    return _CARET.sub("", _PUNCT_GAP.sub("", s))


def fold(s: str) -> str:
    """s as find compares it: normalized, lower case, lookalikes folded."""
    return normalize(s).lower().translate(_FOLD)


def _match(ref: str, words: tuple[Word, ...]) -> Match:
    box = union(w.box for w in words)
    return Match(
        ref,
        clean(" ".join(w.text for w in words)),
        box,
        (box[0] + box[2] // 2, box[1] + box[3] // 2),
    )


def find(lines: list[Line], query: str, regex: bool = False, all: bool = False) -> list[Match]:
    """Find plain text with OCR tolerance or run a regex on the displayed line."""
    found: list[Match] = []
    n = max(1, len(query.split()))
    pat = re.compile(query) if regex else None
    q = fold(query)
    bare = q.replace(" ", "")
    for i, ln in enumerate(lines):
        ref = f"L{i}"
        if pat:
            displayed = clean(ln.text)
            if match := pat.search(displayed):
                words = re.finditer(r"\S+", displayed)
                hit = [
                    word.box
                    for word, span in zip(ln.words, words, strict=False)
                    if span.start() < match.end() and span.end() > match.start()
                ]
                box = union(hit) if hit else ln.box
                x, y, width, height = box
                found.append(Match(ref, match[0], box, (x + width // 2, y + height // 2)))
            continue
        spans = (
            ln.words[s : s + size] for size in (n, n + 1) for s in range(len(ln.words) - size + 1)
        )
        for span in spans:
            folded = fold(" ".join(w.text for w in span))
            if q in folded or bare in folded.replace(" ", ""):
                found.append(_match(ref, span))
                break
        else:
            # OCR split one word into more pieces than the spans cover (a URL, a path).
            if bare in fold(ln.text).replace(" ", ""):
                found.append(_match(ref, ln.words))
    return found if all else found[:1]
