"""Text folding for the verifier: the same fact written with different characters compares equal.

Datasheet PDFs and the model write the same thing differently: µ (U+00B5, micro sign) vs μ (U+03BC, Greek mu),
Ω (U+2126) vs Ω (U+03A9), − (minus) / – (en dash) / ‐ (hyphen) vs '-', NBSP and thin spaces, ﬁ ligatures,
℃, º (ordinal indicator used as a degree sign), soft hyphens and zero-width spaces, and glyphs a PDF font could
not map (control characters, private-use code points, U+FFFD) where a symbol such as ≤ or Ω stood.

fold()          NFKC plus a small explicit map, then core.tokenizer.normalize (µ -> u, Ω -> ohm, dashes -> '-',
                hex canonicalised). Used for value extraction and word matching.
match_form()    fold(), lower-cased, with table pipes, quotes and every symbol that is not part of a value or a
                condition removed and whitespace collapsed. Used for quote matching only: a quote that differs
                from the source only in such symbols (a '^' typed where the PDF has an unmappable glyph, '|'
                dropped, a curly quote) still matches; digits, letters, signs and units must be identical.
"""
from __future__ import annotations

import re
import unicodedata

from .tokenizer import normalize

# applied BEFORE NFKC (NFKC would turn the ordinal indicator º into 'o' and superscript minus into a plain '-')
_PRE = str.maketrans({
    "º": "°", "˚": "°", "℃": "°C", "℉": "°F",
    "­": "", "​": "", "‌": "", "‍": "", "⁠": "", "﻿": "",
    "⁄": "/", "∕": "/", "∼": "~", "〜": "~", "′": "'", "″": '"', "‚": ",", "„": '"',
    "∙": "-", "⋅": "-", "▪": "-", "●": "-", "◦": "-", "■": "-", "❐": "-",
    "≈": "~", "≦": "<=", "≧": ">=", "÷": "/", "∆": "Δ",
})
# glyphs a PDF font could not map: they carry no recoverable character
_UNMAPPED_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-�]")


def fold(text: str) -> str:
    t = (text or "").translate(_PRE)
    t = _UNMAPPED_RE.sub(" ", t)
    t = unicodedata.normalize("NFKC", t)
    return normalize(t)


# characters kept for quote matching: letters, digits and what changes a value or a condition
_DROP_RE = re.compile(r"[^\w\s.,%+\-/<>=±°:()]")


def match_form(text: str) -> str:
    t = fold(text).lower().replace("|", " ")
    t = re.sub(r"[-]{3,}", " ", t)
    t = _DROP_RE.sub(" ", t)
    t = re.sub(r"\s*([()])\s*", r" \1 ", t)                 # 'Product (GBWP)' and 'Product(GBWP)' read alike
    return re.sub(r"\s+", " ", t).strip(" .;:,\"'")
