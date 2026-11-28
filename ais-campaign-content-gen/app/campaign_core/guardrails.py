"""Brand guardrails: prohibited terms, SMS length targets and the facts each channel must carry.

The live config lives in Lakebase (GET/PUT /api/config/guardrails); data/guardrails.json holds the defaults used when
Lakebase is not deployed or unreachable."""
from __future__ import annotations

import json
import logging
import re
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from .models import Channel, Language, Severity

log = logging.getLogger(__name__)

FactKey = Literal["price_vat", "key_benefit", "data_tiers", "voice", "activation", "cta", "end_date"]
TermWhen = Literal["always", "undisclosed_condition"]

_HERE = Path(__file__).resolve()
# The deployed app ships only app/, so app/data (filled by scripts/sync_seed.sh) wins over the repo-root data/.
DEFAULTS_PATH = next((p for p in (_HERE.parents[1] / "data" / "guardrails.json", _HERE.parents[2] / "data" / "guardrails.json")
                      if p.exists()), _HERE.parents[2] / "data" / "guardrails.json")
CACHE_SECONDS = 60.0


_FACT_KEYS = set(FactKey.__args__)  # type: ignore[attr-defined]
_FACT_ALIASES = {"price": "price_vat", "target_price": "price_vat", "ussd": "cta", "action_link": "cta",
                 "offer_end_date": "end_date", "freebie": "key_benefit", "benefit": "key_benefit",
                 "data": "data_tiers"}


class ProhibitedTerm(BaseModel):
    term: str
    reason: str
    severity: Severity = "error"
    category: str = "other"
    suggestion: str | None = None
    case_sensitive: bool = False
    when: TermWhen = "always"


class LengthRange(BaseModel):
    min: int
    max: int


class Guardrails(BaseModel):
    prohibited_terms: list[ProhibitedTerm] = Field(default_factory=list)
    sms_length: dict[Language, LengthRange] = Field(default_factory=dict)
    channel_mandatory_facts: dict[Channel, list[FactKey]] = Field(default_factory=dict)
    preview_line_chars: dict[Language, int] = Field(default_factory=lambda: {"th": 30, "en": 34})

    @field_validator("channel_mandatory_facts", mode="before")
    @classmethod
    def _fact_aliases(cls, value: object) -> object:
        """Accept the offer-column names other writers use (price, ussd, offer_end_date); drop unknown keys."""
        if not isinstance(value, dict):
            return value
        out: dict[str, list[str]] = {}
        for channel, keys in value.items():
            mapped = [_FACT_ALIASES.get(k, k) for k in keys]
            unknown = [k for k in mapped if k not in _FACT_KEYS]
            if unknown:
                log.warning("guardrails: ignoring unknown %s mandatory facts %s", channel, unknown)
            out[channel] = list(dict.fromkeys(k for k in mapped if k in _FACT_KEYS))
        return out

    def mandatory(self, channel: Channel) -> frozenset[FactKey]:
        """Facts the channel must carry. A channel missing from the config gets every fact."""
        facts = self.channel_mandatory_facts.get(channel)
        return frozenset(facts) if facts is not None else frozenset(FactKey.__args__)  # type: ignore[attr-defined]


def default_guardrails() -> Guardrails:
    return Guardrails.model_validate(json.loads(DEFAULTS_PATH.read_text(encoding="utf-8")))


_cache: tuple[float, Guardrails] | None = None


def load_guardrails(*, refresh: bool = False) -> Guardrails:
    """Lakebase config when campaign_core.lakebase exists and answers, else data/guardrails.json. Cached 60 s."""
    global _cache
    if _cache and not refresh and time.monotonic() - _cache[0] < CACHE_SECONDS:
        return _cache[1]
    g = _from_lakebase() or default_guardrails()
    _cache = (time.monotonic(), g)
    return g


def _from_lakebase() -> Guardrails | None:
    try:
        from . import lakebase  # type: ignore[attr-defined]
    except ImportError:
        return None
    getter = getattr(lakebase, "get_guardrails", None)
    if getter is None:
        return None
    try:
        raw = getter()
    except Exception as e:  # Lakebase down must not stop copy checks; the JSON defaults still apply
        log.warning("guardrails: Lakebase unavailable, using %s: %s", DEFAULTS_PATH.name, e)
        return None
    if raw is None:
        return None
    return raw if isinstance(raw, Guardrails) else Guardrails.model_validate(raw)


# Thai SARA AM (U+0E33) and Lao AM are spacing marks in UAX #29; ZWJ and variation selectors also extend a cluster.
_EXTEND = {"ำ", "ຳ", "‍"}


def grapheme_starts(text: str) -> list[int]:
    """Start offset of each user-perceived character (UAX #29 extended grapheme cluster, simplified for Thai and
    Latin): a Thai consonant with its above/below vowels and tone marks is one character, \\r\\n is one."""
    starts: list[int] = []
    for i, ch in enumerate(text):
        extends = ch in _EXTEND or unicodedata.category(ch) in ("Mn", "Me") or "\ufe00" <= ch <= "\ufe0f"
        crlf = ch == "\n" and i and text[i - 1] == "\r"
        if not starts or not (extends or crlf):
            starts.append(i)
    return starts


def grapheme_count(text: str) -> int:
    """"ที่" is 1, not 3 code points."""
    return len(grapheme_starts(text))


def length_of(text: str, language: Language) -> int:
    """Thai is measured in grapheme clusters, English in characters (identical for Latin text)."""
    return grapheme_count(text) if language == "th" else len(text)


_LATIN = re.compile(r"[A-Za-z0-9]")


def _term_pattern(t: ProhibitedTerm) -> re.Pattern[str]:
    body = r"\s+".join(re.escape(w) for w in t.term.replace("’", "'").split())
    left = r"(?<![A-Za-z0-9])" if _LATIN.match(t.term[0]) else ""
    right = r"(?![A-Za-z0-9])" if _LATIN.match(t.term[-1]) else ""
    return re.compile(left + body + right, 0 if t.case_sensitive else re.I)


@dataclass(frozen=True)
class TermHit:
    term: ProhibitedTerm
    start: int
    end: int
    text: str


def find_terms(text: str, terms: list[ProhibitedTerm]) -> list[TermHit]:
    """Every prohibited term in the text; an overlapping shorter term ("ทรู" inside "ทรูมูฟ") is dropped.
    Latin terms match whole words, Thai terms match anywhere (Thai has no spaces between words)."""
    norm = text.replace("’", "'").replace("‘", "'")
    hits = [TermHit(t, m.start(), m.end(), text[m.start():m.end()])
            for t in terms for m in _term_pattern(t).finditer(norm)]
    hits.sort(key=lambda h: (h.start, -(h.end - h.start)))
    out: list[TermHit] = []
    for h in hits:
        if out and h.start < out[-1].end:
            continue
        out.append(h)
    return out
