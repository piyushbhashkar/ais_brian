from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from .facts import FactSheet, build_fact_sheet
from .guardrails import Guardrails, find_terms, grapheme_starts, length_of, load_guardrails
from .models import CampaignBrief, Creative, CreativeCopy, Issue, Language, MessageCopy, Severity, Stage, ValidationReport
from .thai import (
    EN_MONTH_ABBR,
    THAI_MONTH_ABBR,
    THAI_MONTH_FULL,
    en_month_number,
    find_vat_phrases,
    format_date_en,
    format_date_th,
    format_number,
    has_thai,
    parse_number,
    sms_segments,
    thai_month_number,
    vat_phrase,
)

TokenKind = Literal[
    "thb", "gb", "mbps", "minutes", "hours", "months", "month_ordinal", "date", "ussd", "link", "bare",
]

VAT_WINDOW_MESSAGE = 12
VAT_WINDOW_CREATIVE = 40
OPENER_WINDOW = 80
PLAN_DELTA_STAGES = 2


@dataclass(frozen=True)
class Token:
    kind: TokenKind
    value: float | str | tuple[int, int, int | None]
    start: int
    end: int
    text: str
    calendar: Literal["th", "en"] | None = None


_NUM = r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
_TH_MONTHS = "|".join(re.escape(m) for m in sorted(THAI_MONTH_ABBR + THAI_MONTH_FULL, key=len, reverse=True))
_EN_MONTHS = "|".join(EN_MONTH_ABBR)
_NOT_LATIN = r"(?![A-Za-z])"

_MASK_ONLY = [
    re.compile(r"\{\{\s*[\w.]+\s*\}\}"),
    re.compile(r"(?<![\d.])[2-6]G(?![A-Za-z0-9])"),
]

# Order matters: each match is masked before the next pattern runs, so a URL's digits never become
# quantities and "0.99บ./นาที" is read as a price, not as minutes.
_PATTERNS: list[tuple[TokenKind, re.Pattern[str]]] = [
    ("link", re.compile(r"(?:https?://|\bm\.ais\.co\.th/)[^\s<>\"')]+", re.I)),
    ("ussd", re.compile(r"\*\d+(?:\*\d+)*#")),
    ("date", re.compile(rf"(?<!\d)(\d{{1,2}})[ \t]*({_TH_MONTHS})(?:[ \t]*(\d{{4}}))?")),
    ("date", re.compile(rf"(?<!\d)(\d{{1,2}})[ \t]+({_EN_MONTHS})[a-z]*\.?(?:,?[ \t]+(\d{{4}}))?{_NOT_LATIN}", re.I)),
    ("thb", re.compile(rf"(?:THB|฿|Baht)[ \t]*{_NUM}", re.I)),
    ("thb", re.compile(rf"{_NUM}[ \t]*(?:บาท|บ\.|THB|Baht|฿)", re.I)),
    ("gb", re.compile(rf"{_NUM}[ \t]*GB{_NOT_LATIN}", re.I)),
    ("mbps", re.compile(rf"{_NUM}[ \t]*Mbps{_NOT_LATIN}", re.I)),
    ("month_ordinal", re.compile(r"เดือนที่[ \t]*(\d+)")),
    ("month_ordinal", re.compile(r"\bmonth[ \t]+(\d+)", re.I)),
    ("month_ordinal", re.compile(r"(\d+)(?:st|nd|rd|th)[ \t]+month", re.I)),
    ("minutes", re.compile(rf"{_NUM}[ \t]*(?:(?:free|voice|call|talk)[ \t]+){{0,2}}(?:นาที|minutes?|mins?){_NOT_LATIN}", re.I)),
    ("hours", re.compile(rf"{_NUM}[ \t]*(?:ชั่วโมง|ชม\.?|hours?|hrs?){_NOT_LATIN}", re.I)),
    ("days", re.compile(rf"{_NUM}[ \t]*(?:วัน|days?){_NOT_LATIN}", re.I)),
    ("months", re.compile(rf"{_NUM}[ \t]*(?:(?:whole|full)[ \t]+)?(?:เดือน|months?){_NOT_LATIN}", re.I)),
    ("bare", re.compile(_NUM)),
]


def extract_tokens(text: str) -> list[Token]:
    """Every number-bearing token in copy, in reading order. Durations come back in hours."""
    masked = text
    for pattern in _MASK_ONLY:
        masked = pattern.sub(lambda m: "\x00" * len(m.group(0)), masked)
    tokens: list[Token] = []
    for kind, pattern in _PATTERNS:
        for m in pattern.finditer(masked):
            raw = text[m.start():m.end()]
            token = _make_token(kind, m, raw)
            if token is not None:
                tokens.append(token)
            masked = masked[:m.start()] + "\x00" * (m.end() - m.start()) + masked[m.end():]
    return sorted(tokens, key=lambda t: t.start)


def _make_token(kind: str, m: re.Match[str], raw: str) -> Token | None:
    s, e = m.start(), m.end()
    if kind == "link":
        url = raw.rstrip(".,;:!?")
        return Token("link", url, s, s + len(url), url)
    if kind == "ussd":
        return Token("ussd", raw, s, e, raw)
    if kind == "date":
        day = int(m.group(1))
        month_text = m.group(2)
        th = thai_month_number(month_text)
        month = th if th is not None else en_month_number(month_text)
        if month is None or not 1 <= day <= 31:
            return None
        year = int(m.group(3)) if m.group(3) else None
        return Token("date", (day, month, year), s, e, raw, "th" if th is not None else "en")
    value = parse_number(m.group(1))
    if kind == "days":
        return Token("hours", value * 24, s, e, raw)
    return Token(kind, value, s, e, raw)  # type: ignore[arg-type]


def _mention(token: Token) -> str:
    return f"'{token.text.strip()}'"


def _fmt_list(values: Iterable[float], unit: str = "") -> str:
    vals = sorted(set(values))
    return ", ".join(f"{format_number(v)}{unit}" for v in vals) if vals else "none"


def _duration_label(h: float) -> str:
    return f"{format_number(h / 24)} days" if h % 24 == 0 and h >= 48 else f"{format_number(h)} hours"


def fact_issues(tokens: list[Token], fs: FactSheet, rule: str, field: str | None,
                language: Language | None) -> list[Issue]:
    """F1-style check: every number, date, USSD and link must come from the offer."""
    issues: list[Issue] = []

    def err(msg: str, severity: Severity = "error") -> None:
        issues.append(Issue(severity=severity, rule=rule, message=msg, field=field, language=language))

    units = {"gb": "GB", "mbps": "Mbps", "minutes": " min", "months": " months", "month_ordinal": ""}
    for t in tokens:
        if t.kind == "thb":
            if t.value not in fs.allowed("thb"):
                err(f"Price {_mention(t)} is not in the offer. Allowed prices: THB {_fmt_list(fs.allowed('thb'))}. "
                    "Replace it with the correct price or remove it.")
        elif t.kind in units:
            if t.value not in fs.allowed(t.kind):  # type: ignore[arg-type]
                label = {"month_ordinal": "month number", "minutes": "minutes"}.get(t.kind, t.kind)
                err(f"{_mention(t)} does not match the offer. Allowed {label}: "
                    f"{_fmt_list(fs.allowed(t.kind), units[t.kind])}. Use the offer value.")  # type: ignore[arg-type]
        elif t.kind == "hours":
            if t.value not in fs.allowed("hours"):
                allowed = ", ".join(_duration_label(h) for h in sorted(fs.allowed("hours"))) or "none"
                err(f"Duration {_mention(t)} does not match the offer. Allowed durations: {allowed}.")
        elif t.kind == "ussd":
            if t.value != fs.ussd:
                want = f"use {fs.ussd}" if fs.ussd else "the offer has no USSD code, remove it"
                err(f"USSD {_mention(t)} is wrong; {want}.")
        elif t.kind == "link":
            if t.value != fs.link:
                want = f"use {fs.link}" if fs.link else "the offer has no action link, remove it"
                err(f"Link {_mention(t)} is wrong; {want}.")
        elif t.kind == "date":
            day, month, year = t.value  # type: ignore[misc]
            end = fs.end_date
            want = fs.end_date_th if t.calendar == "th" else fs.end_date_en
            if (day, month) != (end.day, end.month):
                err(f"Date {_mention(t)} does not match the offer end date. Write {want}.")
            elif year is not None and t.calendar == "th" and year != fs.end_year_be:
                hint = " (that is the Gregorian year; Thai dates use Buddhist Era = CE + 543)" if year == end.year else ""
                err(f"Thai date {_mention(t)} has the wrong year{hint}. Write {fs.end_date_th}.")
            elif year is not None and t.calendar == "en" and year != end.year:
                hint = " (that is the Buddhist Era year; English dates use CE)" if year == fs.end_year_be else ""
                err(f"English date {_mention(t)} has the wrong year{hint}. Write {fs.end_date_en}.")
        elif t.kind == "bare":
            if t.value in fs.all_numbers():
                err(f"Number {_mention(t)} has no unit; add its unit (THB, GB, Mbps, minutes, days) so it is unambiguous.",
                    "info")
            else:
                err(f"Number {_mention(t)} is not part of the offer. Remove it or replace it with an offer value.")
    return issues


def _fact_keys(tokens: list[Token]) -> set[tuple]:
    keys: set[tuple] = set()
    for t in tokens:
        if t.kind == "date":
            day, month, _ = t.value  # type: ignore[misc]
            keys.add(("date", (day, month)))
        else:
            keys.add((t.kind, t.value))
    return keys


def _key_label(key: tuple) -> str:
    kind, value = key
    if kind == "date":
        return f"date {value[0]} {EN_MONTH_ABBR[value[1] - 1]}"
    if kind == "hours":
        return _duration_label(value)
    if kind == "thb":
        return f"THB {format_number(value)}"
    if kind in ("ussd", "link"):
        return str(value)
    unit = {"gb": "GB", "mbps": "Mbps", "minutes": " minutes", "months": " months", "month_ordinal": ""}.get(kind, "")
    prefix = "month " if kind == "month_ordinal" else ""
    return f"{prefix}{format_number(value)}{unit}"


def _vat_issues(text: str, tokens: list[Token], fs: FactSheet, window: int, rule_field: str | None,
                language: Language | None) -> list[Issue]:
    issues: list[Issue] = []
    phrases = find_vat_phrases(text)
    langs: list[Language] = [language] if language else ["th", "en"]
    want = " or ".join(vat_phrase(fs.vat_mode, lang) for lang in langs)
    for p in phrases:
        if p.mode != fs.vat_mode:
            issues.append(Issue(severity="error", rule="R5", field=rule_field, language=language,
                                message=f"VAT phrase '{text[p.start:p.end]}' contradicts the offer (prices are "
                                        f"{'VAT-inclusive' if fs.vat_mode == 'incl' else 'VAT-exclusive'}). Replace it with {want}."))
    for t in tokens:
        if t.kind != "thb":
            continue
        roles = fs.price_roles(t.value)  # type: ignore[arg-type]
        if not roles:
            continue
        beside = any(t.end <= p.start <= t.end + window and p.mode == fs.vat_mode for p in phrases)
        if beside:
            continue
        required = bool(roles & {"target", "current", "delta"})
        role = "/".join(sorted(roles))
        issues.append(Issue(
            severity="error" if required else "info", rule="R5", field=rule_field, language=language,
            message=f"Price {_mention(t)} ({role}) has no {want} immediately after it. Write it as "
                    f"'{t.text.strip()} {vat_phrase(fs.vat_mode, langs[0])}'."
            if required else
            f"Price {_mention(t)} ({role}) has no VAT phrase beside it. Optional for this price; add "
            f"{vat_phrase(fs.vat_mode, langs[0])} if space allows.",
        ))
    return issues


_SPELLING_FIXES = {
    "hight": "high", "recieve": "receive", "recieved": "received", "unlimted": "unlimited",
    "unlimitted": "unlimited", "ulimited": "unlimited", "netwrok": "network", "netowrk": "network",
    "speeed": "speed", "packge": "package", "pakage": "package", "pacakge": "package", "upgarde": "upgrade",
    "upgrad": "upgrade", "subcribe": "subscribe", "suscribe": "subscribe", "exlcusive": "exclusive",
    "exclusivly": "exclusively", "exculsive": "exclusive", "untill": "until", "availabe": "available",
    "avaliable": "available", "minuets": "minutes", "seperate": "separate", "definately": "definitely",
    "thier": "their", "acheive": "achieve", "calender": "calendar", "teh": "the", "offfer": "offer",
    "mpbs": "Mbps", "mbs": "Mbps", "billling": "billing", "bliling": "billing", "cylce": "cycle",
    "dail": "dial", "claimm": "claim", "expirey": "expiry", "expiery": "expiry", "freee": "free",
    "dowload": "download", "donwload": "download", "streamming": "streaming", "seris": "series",
    "experiance": "experience", "experince": "experience", "potentail": "potential", "monthes": "months",
    "speedy": "speedy", "allways": "always", "begining": "beginning", "occured": "occurred",
}

_TELCO_WORDS = {
    "unlimited", "speed", "network", "networks", "package", "packages", "minutes", "exclusive", "exclusively",
    "upgrade", "billing", "cycle", "offer", "claim", "months", "month", "subscribe", "streaming", "download",
    "downloads", "experience", "potential", "available", "until", "receive", "series", "expiring", "expires",
    "reminder", "special", "calls", "high", "data", "free", "dial", "click", "plan", "today", "before",
}

# Real English words one edit away from a telco word; the near-miss check must not call them typos.
_REAL_NEAR_MISSES = {
    "clock", "clack", "cluck", "clink", "chick", "crick", "flick", "slick", "spend", "minute", "expire",
    "deceive", "willing", "filling", "killing", "milling", "steaming", "screaming", "remainder", "untie",
    "especial", "coffer",
}


def _edit1(a: str, b: str) -> bool:
    if abs(len(a) - len(b)) > 1 or a == b:
        return False
    if len(a) == len(b):
        diffs = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diffs) == 1 or (len(diffs) == 2 and diffs[1] == diffs[0] + 1
                                   and a[diffs[0]] == b[diffs[1]] and a[diffs[1]] == b[diffs[0]])
    short, long_ = (a, b) if len(a) < len(b) else (b, a)
    return any(long_[:i] + long_[i + 1:] == short for i in range(len(long_)))


def spelling_issues(text: str, field: str | None = None) -> list[Issue]:
    """R12: known misspellings are errors; one-edit near-misses of telco words are warnings."""
    issues: list[Issue] = []
    seen: set[str] = set()
    for m in re.finditer(r"[A-Za-z]+", re.sub(r"(?:https?://|m\.ais\.co\.th/)\S+", " ", text)):
        word = m.group(0)
        low = word.lower()
        if low in seen:
            continue
        seen.add(low)
        fix = _SPELLING_FIXES.get(low)
        if fix and fix != low:
            cased = fix if fix[0].isupper() else (fix.capitalize() if word[0].isupper() else fix)
            issues.append(Issue(severity="error", rule="R12", field=field, language="en",
                                message=f"Spelling: '{word}' should be '{cased}'."))
            continue
        if len(low) < 5 or low in _TELCO_WORDS or low in _REAL_NEAR_MISSES or any(low.startswith(w) for w in _TELCO_WORDS):
            continue
        near = [w for w in _TELCO_WORDS if len(w) >= 5 and _edit1(low, w)]
        if near:
            issues.append(Issue(severity="warning", rule="R12", field=field, language="en",
                                message=f"Possible typo: '{word}', did you mean '{near[0]}'?"))
    return issues


_OPENER = {"th": re.compile(r"เฉพาะคุณ|สิทธิพิเศษ|พิเศษ"),
           "en": re.compile(r"exclusive|just for you|for you|special offer", re.I)}
_BILLING = {"th": re.compile(r"รอบบิลถัดไป"), "en": re.compile(r"next bill(?:ing)? cycle", re.I)}
_INSTANT = {"th": re.compile(r"ทันที"), "en": re.compile(r"\binstant(?:ly)?\b|\bimmediately\b", re.I)}
_TAP = {"th": re.compile(r"กด"), "en": re.compile(r"\btap\b|\bclick\b", re.I)}
# Firm, not pushy: urgency comes from the stated deadline. Pressure words (อย่าพลาด, รีบ, Hurry) are G1 terms.
_URGENT = {"th": re.compile(r"หมดเขต|สุดท้าย|ก่อนหมด|ไม่กี่วัน|สิ้นสุด|หมดสิทธิ์|กำลังจะหมด|ใกล้หมด|ใกล้ปิด|ยังทัน"),
           "en": re.compile(r"\blast\b|final|ends?\b|expir|before it|days left|closes|still time", re.I)}
_PURCHASE = {"th": re.compile(r"สมัคร|ซื้อ|ชำระ|จ่าย"),
             "en": re.compile(r"\bbuy\b|purchase|sign up|subscribe|\bpay\b|\bdial\b", re.I)}
_GRANTED = {"th": re.compile(r"มอบ|ได้รับ|เปิดใช้|ใช้งานได้ทันที|ให้คุณ|ให้แล้ว|เรียบร้อย"),
            "en": re.compile(r"giving you|gi(?:ven|ve) you|gave you|gift|has been (?:added|activated)|activated|"
                             r"is yours|added to|already on your", re.I)}
_CANCEL = {"th": re.compile(r"ยกเลิก"), "en": re.compile(r"cancel", re.I)}


def is_granted_freebie_stage(brief: CampaignBrief, stage: Stage) -> bool:
    """Prepaid D0 free trial: the data freebie is already on the customer's line; nothing is being sold."""
    return (brief.offer.product_line == "prepaid" and stage.send_offset == "D0"
            and any(f.kind == "data" for f in brief.offer.freebies))


def _condition_disclosed(brief: CampaignBrief, tokens: list[Token]) -> bool:
    """A freebie tied to a paid plan may be called free only when the same copy states that plan's price."""
    return any(t.kind == "thb" and t.value == brief.offer.target_price_thb for t in tokens)


def term_issues(brief: CampaignBrief, text: str, g: Guardrails, lang: Language | None, field: str | None = None, *,
                granted: bool = False, disclosed: bool | None = None) -> list[Issue]:
    """G1: configured prohibited terms. `granted` marks copy about a freebie already given (truly unconditional);
    `disclosed` overrides whether the paid condition is stated (creatives judge it over all their fields)."""
    fs = build_fact_sheet(brief.offer)
    if disclosed is None:
        disclosed = _condition_disclosed(brief, extract_tokens(text))
    out: list[Issue] = []
    for hit in find_terms(text, g.prohibited_terms):
        t = hit.term
        if t.when == "undisclosed_condition" and (granted or disclosed):
            continue
        fix = (t.suggestion or "Remove it.").replace("{end_date_th}", fs.end_date_th).replace("{end_date_en}", fs.end_date_en)
        out.append(_issue(t.severity, "G1", f"Prohibited term '{hit.text}' ({t.category.replace('_', ' ')}): {t.reason} "
                                            f"Suggested rewrite: {fix}", lang, field))
    return out


def mentions_content_trial(brief: CampaignBrief, text: str) -> bool:
    """True when the copy names a content trial whose R11 disclosure (charge after the trial, cancel later) is mandatory."""
    low = text.lower()
    return any(f.kind == "content" and f.free_months and f.price_after_thb is not None
               and (f.name_en.lower() in low or f.name_th.lower() in low) for f in brief.offer.freebies)


def sms_length_issues(body: str, g: Guardrails, lang: Language, field: str | None = None,
                      disclosure_required: bool = False) -> list[Issue]:
    """S1: SMS body against the configured target. Thai counts grapheme clusters, English counts characters.
    A mandatory disclosure (R11) outranks the length guideline, so then an over-length SMS is a warning."""
    target = g.sms_length.get(lang)
    if target is None:
        return []
    n = length_of(body, lang)
    unit = "Thai characters (grapheme clusters: a consonant with its vowel and tone marks counts once)" \
        if lang == "th" else "characters"
    if n > target.max and disclosure_required:
        return [_issue("warning", "S1", f"SMS is {n} {unit}, over the {target.min}-{target.max} target, because the "
                                        "trial's mandatory disclosure (charge after the free period and that the customer "
                                        "can cancel) has to be included. Keep everything else to the minimum.", lang, field)]
    if n > target.max:
        return [_issue("error", "S1", f"SMS is {n} {unit}; the target is {target.min}-{target.max}. Cut {n - target.max} "
                                      "or more: keep the price with VAT, the key benefit, the USSD code and the end date, "
                                      "and drop data tiers, voice and activation detail (MMS/PNS carry them).", lang, field)]
    if n < target.min:
        return [_issue("warning", "S1", f"SMS is {n} {unit}; the target is {target.min}-{target.max}. There is room to "
                                        "state the key benefit more fully.", lang, field)]
    return []


PREVIEW_WIDTH_PX = 320


def _protected_spans(brief: CampaignBrief, text: str, tokens: list[Token]) -> list[tuple[int, int]]:
    spans = [(t.start, t.end) for t in tokens if t.kind not in ("link",)]
    for name in (brief.offer.plan_name_th, brief.offer.plan_name_en):
        if name and len(name.split()) > 1:
            spans += [(m.start(), m.end()) for m in re.finditer(re.escape(name), text, re.I)]
    return spans


def preview_breaks(text: str, chars_per_line: int) -> list[int]:
    """Offsets where a narrow phone preview starts a new line: greedy wrap at spaces, and a hard break inside a run
    longer than a whole line (Thai has no spaces between words). Width is in grapheme clusters."""
    starts = grapheme_starts(text)
    index = {pos: n for n, pos in enumerate(starts)}
    breaks: list[int] = []
    used = 0
    for m in re.finditer(r"\n|[^\s]+", text):
        if m.group(0) == "\n":
            used = 0
            continue
        first = index.get(m.start(), 0)
        width = sum(1 for p in starts if m.start() <= p < m.end())
        if used and used + 1 + width > chars_per_line:
            breaks.append(m.start())
            used = 0
        elif used:
            used += 1
        while used + width > chars_per_line:
            take = chars_per_line - used
            first += take
            breaks.append(starts[first])
            width -= take
            used = 0
        used += width
    return breaks


def line_break_issues(brief: CampaignBrief, text: str, g: Guardrails, lang: Language, field: str | None = None) -> list[Issue]:
    """L1: a price, plan name or number that a 320 px preview would split across two lines. The preview is
    approximated by `preview_line_chars` characters per line (default TH 30, EN 34: a 320 px screen leaves about
    270 px inside an SMS bubble, at about 8 px per Latin character and 9 px per Thai cluster at 15 px type)."""
    budget = g.preview_line_chars.get(lang)
    if not budget:
        return []
    breaks = preview_breaks(text, budget)
    out: list[Issue] = []
    for s, e in _protected_spans(brief, text, extract_tokens(text)):
        if any(s < b < e for b in breaks):
            out.append(_issue("warning", "L1", f"'{text[s:e].strip()}' would wrap across two lines in a {PREVIEW_WIDTH_PX} px "
                                               f"preview (about {budget} characters a line). Shorten the words before it "
                                               "or move it so it stays on one line.", lang, field))
    return out


@dataclass
class _Lang:
    lang: Language
    header: str
    body: str

    @property
    def text(self) -> str:
        return f"{self.header}\n{self.body}" if self.header else self.body


def _issue(severity: Severity, rule: str, message: str, lang: Language | None, field: str | None = None) -> Issue:
    return Issue(severity=severity, rule=rule, message=message, field=field, language=lang)


def _content_freebie_issues(brief: CampaignBrief, text: str, tokens: list[Token], lang: Language | None,
                            severity: Severity) -> list[Issue]:
    """R11: a content trial must state the charge from month free_months+1 and that the customer can cancel."""
    issues: list[Issue] = []
    for f in brief.offer.freebies:
        if f.kind != "content" or not f.free_months or f.price_after_thb is None:
            continue
        if f.name_en.lower() not in text.lower() and f.name_th.lower() not in text.lower():
            continue
        month = f.free_months + 1
        price = f.price_after_thb
        has_price = any(t.kind == "thb" and t.value == price for t in tokens)
        has_month = any(t.kind == "month_ordinal" and t.value == month for t in tokens)
        if not (has_price and has_month):
            want = (f"เดือนที่ {month} ค่าบริการ {format_number(price)} บ./เดือน" if lang == "th"
                    else f"then THB {format_number(price)}/month from month {month}")
            issues.append(_issue(severity, "R11", f"{f.name_en} trial must disclose the charge after the free period: "
                                                  f"add '{want}'.", lang))
        cancel_pattern = _CANCEL[lang] if lang else re.compile(r"ยกเลิก|cancel", re.I)
        if not cancel_pattern.search(text):
            want = "ยกเลิกได้ภายหลัง" if lang == "th" else "you can cancel later"
            issues.append(_issue(severity, "R11", f"{f.name_en} trial must say the customer can cancel later: "
                                                  f"add '{want}'.", lang))
    return issues


def _language_issues(brief: CampaignBrief, msg: MessageCopy, stage: Stage, side: _Lang, fs: FactSheet,
                     g: Guardrails) -> list[Issue]:
    lang = side.lang
    offer = brief.offer
    text = side.text
    tokens = extract_tokens(text)
    granted = is_granted_freebie_stage(brief, stage)
    need = g.mandatory(msg.channel)
    out = fact_issues(tokens, fs, "F1", None, lang)
    out += term_issues(brief, text, g, lang, granted=granted)
    out += _vat_issues(text, tokens, fs, VAT_WINDOW_MESSAGE, None, lang)

    for t in tokens:
        if t.kind == "date" and t.calendar != lang:
            want = fs.end_date_th if lang == "th" else fs.end_date_en
            out.append(_issue("error", "R7", f"Date {_mention(t)} uses the wrong language format; write {want}.", lang))

    if granted:
        if _PURCHASE[lang].search(text) or any(t.kind in ("ussd", "thb") for t in tokens):
            out.append(_issue("error", "R10", "This free trial is already granted; remove any purchase ask, price or "
                                              "USSD and say the data has been given to the customer.", lang))
        if not _GRANTED[lang].search(text):
            want = "AIS มอบ... ให้คุณ" if lang == "th" else "AIS is giving you..."
            out.append(_issue("warning", "R10", f"Say the free data has already been given ('{want}').", lang))
    else:
        if not _OPENER[lang].search(text[:OPENER_WINDOW + len(side.header)]):
            want = "พิเศษเฉพาะคุณ" if lang == "th" else "Exclusively for you"
            out.append(_issue("warning", "R1", f"Open with a personalised/exclusive hook such as '{want}' near the start.", lang))
        out += _structure_issues(brief, text, tokens, lang, need)
        out += _cta_issues(brief, msg, stage, text, tokens, lang, need)
        has_end_date = any(t.kind == "date" and t.value[:2] == (offer.offer_end_date.day, offer.offer_end_date.month)
                           for t in tokens)
        if not has_end_date and stage.cta_strength != "final" and "end_date" in need:
            want = f"รับสิทธิ์ภายใน {fs.end_date_th}" if lang == "th" else f"Offer ends {fs.end_date_en}"
            out.append(_issue("error", "R7", f"End date missing; add '{want}' (only the final-call stage may drop it).", lang))

    if offer.activation_next_billing_cycle:
        if _INSTANT[lang].search(text):
            out.append(_issue("error", "R6", "Copy implies instant activation, but the freebie and plan start next billing "
                                             "cycle. Remove the instant wording.", lang))
        if "activation" in need and not _BILLING[lang].search(text):
            want = next(b for b in fs.benefits if b.key == "activation")
            out.append(_issue("warning", "R6", f"State that the freebie and plan start together next billing cycle: "
                                               f"'{getattr(want, lang)}'.", lang))

    out += _content_freebie_issues(brief, text, tokens, lang, "error")
    if lang == "en":
        out += spelling_issues(text)
    if msg.channel == "SMS":
        seg = sms_segments(side.body)
        out.append(_issue("info", "SMS", f"{length_of(side.body, lang)} {'Thai characters' if lang == 'th' else 'chars'}, "
                                         f"{seg.units} code units, {seg.encoding}, {seg.segments} segment(s) "
                                         f"({seg.single_limit}/{seg.multipart_limit} per segment).", lang, "body"))
        out += sms_length_issues(side.body, g, lang, f"body_{lang}",
                                 disclosure_required=mentions_content_trial(brief, side.body))
        out += line_break_issues(brief, side.body, g, lang, f"body_{lang}")
    return out


def _structure_issues(brief: CampaignBrief, text: str, tokens: list[Token], lang: Language,
                      need: frozenset[str]) -> list[Issue]:
    """R2/R3 for the facts this channel must carry (guardrails channel_mandatory_facts)."""
    offer = brief.offer
    out: list[Issue] = []
    price_pos = next((t.start for t in tokens if t.kind == "thb" and t.value == offer.target_price_thb), None)
    if price_pos is None and "price_vat" in need:
        want = next(b for b in build_fact_sheet(offer).benefits if b.key == "target_price")
        out.append(_issue("error", "R3", f"Plan price missing; state '{getattr(want, lang)}'.", lang))

    freebie_pos: list[int] = []
    for f in offer.freebies:
        for name in (f.name_en, f.name_th):
            i = text.lower().find(name.lower())
            if i >= 0:
                freebie_pos.append(i)
        if f.kind == "data" and f.data_gb is not None:
            freebie_pos += [t.start for t in tokens if t.kind == "gb" and t.value == f.data_gb]
    if offer.freebies and not freebie_pos:
        out.append(_issue("error" if "key_benefit" in need else "warning", "R2",
                          "No freebie is mentioned; lead with the free benefit.", lang))
    elif freebie_pos and price_pos is not None and min(freebie_pos) > price_pos:
        out.append(_issue("warning", "R2", "State the freebie before the paid upgrade price.", lang))

    gb_in_copy = {t.value for t in tokens if t.kind == "gb"}
    mbps_in_copy = {t.value for t in tokens if t.kind == "mbps"}
    missing: list[str] = []
    for tier in offer.data_tiers:
        if tier.amount_gb is not None and tier.amount_gb not in gb_in_copy:
            missing.append(f"{format_number(tier.amount_gb)}GB")
        mbps = re.search(r"([\d.]+)\s*Mbps", tier.speed, re.I)
        if mbps and float(mbps.group(1)) not in mbps_in_copy:
            missing.append(tier.speed)
    if missing and "data_tiers" in need:
        out.append(_issue("warning", "R3", f"Data tiers not fully stated (missing {', '.join(missing)}); "
                                           "include each allowance and the throttled speed after it.", lang))
    if "voice" in need and any((offer.voice.all_networks_min, offer.voice.per_call_cap_min, offer.voice.onnet_free_24h)) and \
            not any(t.kind == "minutes" for t in tokens) and not re.search(r"24\s*(?:ชม|hrs)", text, re.I):
        out.append(_issue("warning", "R3", "Voice benefit missing; state the call minutes.", lang))

    delta = offer.price_delta_thb
    if delta and not any(t.kind == "thb" and t.value == delta for t in tokens):
        want = f"เพิ่มเพียง {format_number(delta)} บ." if lang == "th" else f"just THB {format_number(delta)} more"
        out.append(_issue("info", "R4", f"No price-delta framing in this message ('{want}'); the plan needs it in at "
                                        f"least {PLAN_DELTA_STAGES} stages (checked by validate_plan).", lang))
    return out


def _cta_issues(brief: CampaignBrief, msg: MessageCopy, stage: Stage, text: str, tokens: list[Token],
                lang: Language, need: frozenset[str]) -> list[Issue]:
    offer = brief.offer
    out: list[Issue] = []
    if msg.channel in ("SMS", "MMS"):
        if "cta" in need and offer.ussd and not any(t.kind == "ussd" for t in tokens):
            want = f"กด {offer.ussd}" if lang == "th" else f"Dial {offer.ussd}"
            out.append(_issue("error", "R8", f"SMS/MMS call to action must use the USSD code: add '{want}'.", lang))
    elif "cta" in need and not _TAP[lang].search(text):
        want = "กดเพื่อรับสิทธิ์" if lang == "th" else "Tap to claim"
        out.append(_issue("warning", "R8", f"Push notification needs tap wording such as '{want}'.", lang))
    if stage.cta_strength in ("urgent", "final") and not _URGENT[lang].search(text):
        want = f"สมัครก่อนหมดเขต {build_fact_sheet(offer).end_date_th}" if lang == "th" else \
            f"Offer ends {build_fact_sheet(offer).end_date_en}"
        out.append(_issue("warning", "R8", f"{stage.cta_strength.title()} stage needs firm deadline wording such as "
                                           f"'{want}' (state the deadline; do not rush the customer).", lang))
    return out


def _bilingual_issues(th: _Lang, en: _Lang) -> list[Issue]:
    th_keys = _fact_keys(extract_tokens(th.text))
    en_keys = _fact_keys(extract_tokens(en.text))
    out: list[Issue] = []
    for key in sorted(th_keys - en_keys, key=str):
        out.append(_issue("error", "F2", f"Thai copy states {_key_label(key)} but the English copy does not; add it to the "
                                         "English copy or remove it from the Thai copy.", "en"))
    for key in sorted(en_keys - th_keys, key=str):
        out.append(_issue("error", "F2", f"English copy states {_key_label(key)} but the Thai copy does not; add it to the "
                                         "Thai copy or remove it from the English copy.", "th"))
    return out


def _report(issues: list[Issue]) -> ValidationReport:
    unique: dict[tuple, Issue] = {}
    for i in issues:
        unique.setdefault((i.rule, i.message, i.field, i.language), i)
    return ValidationReport(passed=not any(i.severity == "error" for i in unique.values()),
                            issues=list(unique.values()))


def validate_message(brief: CampaignBrief, msg: MessageCopy, guardrails: Guardrails | None = None) -> ValidationReport:
    """Every message rule. `guardrails` defaults to the live config (Lakebase, else data/guardrails.json)."""
    g = guardrails or load_guardrails()
    stage = next((s for s in brief.stages if s.key == msg.stage_key), None)
    if stage is None:
        keys = ", ".join(s.key for s in brief.stages)
        return _report([_issue("error", "R9", f"Unknown stage '{msg.stage_key}'; use one of {keys}.", None)])
    fs = build_fact_sheet(brief.offer)
    sides = [_Lang("th", msg.header_th or "", msg.body_th.strip()), _Lang("en", msg.header_en or "", msg.body_en.strip())]
    issues: list[Issue] = []
    for side in sides:
        if not side.body:
            issues.append(_issue("error", "R9", f"{'Thai' if side.lang == 'th' else 'English'} body is empty; write it "
                                                "so TH and EN match in meaning and every number.", side.lang, f"body_{side.lang}"))
        if msg.channel != "SMS" and not side.header.strip():
            issues.append(_issue("error", "R9", f"{msg.channel} needs a {'Thai' if side.lang == 'th' else 'English'} "
                                                "header.", side.lang, f"header_{side.lang}"))
    for side in sides:
        if side.body:
            issues += _language_issues(brief, msg, stage, side, fs, g)
    if all(side.body for side in sides):
        issues += _bilingual_issues(*sides)
    return _report(issues)


_CREATIVE_FIELDS = ("headline", "subheadline", "hero_value", "hero_unit", "badge", "price_main", "price_sub",
                    "benefit_main", "benefit_sub", "footer", "cta")


def _creative_text_issues(brief: CampaignBrief, text: str, language: Language | None, g: Guardrails,
                          terms: bool = True) -> list[Issue]:
    """Checks shared by structured creative copy and OCR'd creative text: strict on numbers, dates, VAT and
    spelling, lenient on structure."""
    fs = build_fact_sheet(brief.offer)
    tokens = extract_tokens(text)
    issues = fact_issues(tokens, fs, "R13", None, language)
    issues += _vat_issues(text, tokens, fs, VAT_WINDOW_CREATIVE, None, language)
    for t in tokens:
        if t.kind == "date" and language and t.calendar != language:
            want = fs.end_date_th if language == "th" else fs.end_date_en
            issues.append(_issue("error", "R7", f"Date {_mention(t)} uses the wrong language format; write {want}.", language))
    if not any(t.kind == "date" for t in tokens):
        want = fs.end_date_th if language == "th" else fs.end_date_en
        issues.append(_issue("warning", "R7", f"No offer end date on the creative; add '{want}' in the footer.", language,
                             "footer"))
    issues += _content_freebie_issues(brief, text, tokens, language, "warning")
    if terms:
        issues += term_issues(brief, text, g, language)
    if language != "th":
        issues += spelling_issues(text)
    return issues


def _on_image_fields(cc: CreativeCopy) -> dict[str, str]:
    """Each separately drawn text unit; hero value and unit read as one figure."""
    return {name: f"{cc.hero_value} {cc.hero_unit}" if name == "hero_value" else getattr(cc, name)
            for name in _CREATIVE_FIELDS if name != "hero_unit"}


_PHRASE_MIN_CHARS = 6
_NOT_WORDING = re.compile(r"/\s*(?:เดือน|month)|[.,!?;:'\"]", re.I)


def _repeat_issues(cc: CreativeCopy) -> list[Issue]:
    """A later field that restates a price, or the whole wording, of an earlier field wastes space on the creative."""
    issues: list[Issue] = []
    prices: dict[float, tuple[str, str]] = {}
    phrases: dict[str, str] = {}
    for name, text in _on_image_fields(cc).items():
        vats = find_vat_phrases(text)
        thb = [t for t in extract_tokens(text) if t.kind == "thb"]
        cut = sorted([(v.start, v.end) for v in vats] + [(t.start, t.end) for t in thb])
        for t in thb:
            vat = next((v for v in vats if t.end <= v.start <= t.end + VAT_WINDOW_MESSAGE), None)
            mention = text[t.start:vat.end] if vat else t.text.strip()
            first = prices.setdefault(float(t.value), (name, mention if vat else ""))  # type: ignore[arg-type]
            if first[0] == name:
                continue
            full = bool(vat and first[1])
            issues.append(_issue(
                "error" if full else "warning", "R14",
                f"{name} repeats the price {mention!r} already stated in {first[0]}. State each price once: keep it in "
                f"{first[0]} and rewrite {name} with a different fact from the offer (plan name, data, speed or "
                "freebie) and no price.", cc.language, name))
        rest = text
        for s, e in reversed(cut):
            rest = rest[:s] + " " + rest[e:]
        key = " ".join(_NOT_WORDING.sub(" ", rest).lower().split())
        if len(key) < _PHRASE_MIN_CHARS:
            continue
        for other, okey in phrases.items():
            short, whole = (key, okey) if len(key) <= len(okey) else (okey, key)
            if short in whole:
                issues.append(_issue(
                    "warning", "R14",
                    f"{name} repeats the wording {short!r} that {other} already shows. Rewrite {name} with a "
                    "different fact from the offer, or drop the repeated words.", cc.language, name))
                break
        phrases[name] = key
    return issues


def validate_creative_copy(brief: CampaignBrief, cc: CreativeCopy, channel: str,
                           guardrails: Guardrails | None = None) -> ValidationReport:
    g = guardrails or load_guardrails()
    fields = _on_image_fields(cc)
    text = "\n".join(fields.values())
    issues = _creative_text_issues(brief, text, cc.language, g, terms=False)
    disclosed = _condition_disclosed(brief, extract_tokens(text))
    for name, value in fields.items():
        issues += term_issues(brief, value, g, cc.language, name, disclosed=disclosed)
    issues += _repeat_issues(cc)
    offer = brief.offer
    if channel == "MMS" and offer.ussd and offer.ussd not in cc.cta:
        want = f"กด {offer.ussd}" if cc.language == "th" else f"Dial {offer.ussd}"
        issues.append(_issue("error", "R8", f"MMS creative CTA must carry the USSD code: set cta to '{want}'.",
                             cc.language, "cta"))
    elif channel == "PNS" and not _TAP[cc.language].search(cc.cta) and not re.search(r"สมัคร|claim", cc.cta, re.I):
        want = "กดเลย" if cc.language == "th" else "CLICK"
        issues.append(_issue("warning", "R8", f"PNS creative CTA should be tap wording such as '{want}'.", cc.language, "cta"))
    return _report(issues)


def headline_key(headline: str) -> str:
    return " ".join(headline.lower().split())


def validate_creative(brief: CampaignBrief, creative: Creative, guardrails: Guardrails | None = None) -> ValidationReport:
    return validate_creative_languages(brief, [creative.copy_th, creative.copy_en], creative.channel,
                                       guardrails=guardrails)


def validate_creative_languages(brief: CampaignBrief, copies: Iterable[CreativeCopy | None], channel: str,
                                taken: Iterable[str] = (), guardrails: Guardrails | None = None) -> ValidationReport:
    """Every language of one creative; `taken` holds headlines other creatives of the plan already use."""
    taken = {headline_key(h) for h in taken}
    issues: list[Issue] = []
    for cc in copies:
        if cc is None:
            continue
        issues += [i if i.language else i.model_copy(update={"language": cc.language})
                   for i in validate_creative_copy(brief, cc, channel, guardrails).issues]
        if headline_key(cc.headline) in taken:
            issues.append(_issue("error", "P", f"Headline {cc.headline!r} is already used by another creative in this "
                                               "plan; write a new one.", cc.language, "headline"))
    return _report(issues)


def headline_repeats(creatives: Iterable[Creative]) -> dict[str, list[tuple[Language, str, str]]]:
    """Later creatives whose TH or EN headline repeats an earlier one: creative_id -> [(language, headline, first id)]."""
    seen: dict[str, str] = {}
    out: dict[str, list[tuple[Language, str, str]]] = {}
    for c in creatives:
        for cc in (c.copy_th, c.copy_en):
            if cc is None or not cc.headline.strip():
                continue
            key = headline_key(cc.headline)
            if key in seen and seen[key] != c.creative_id:
                out.setdefault(c.creative_id, []).append((cc.language, cc.headline, seen[key]))
            seen.setdefault(key, c.creative_id)
    return out


_THAI_DIGITS = str.maketrans("๐๑๒๓๔๕๖๗๘๙", "0123456789")
_LOOSE_USSD = re.compile(r"(?<![\d*])\*?[ \t]*\d+(?:[ \t]*\*[ \t]*\d+)+[ \t]*#?")


def normalize_ocr_text(text: str, ussd: str | None) -> str:
    """OCR of a rendered creative spaces or drops USSD symbols ("* 788 * 1061 #", "788*1061#") and may return Thai
    digits; rewrite those to the printed form so the fact checks see the code and the prices, not bare numbers."""
    text = text.translate(_THAI_DIGITS)
    if ussd:
        groups = re.findall(r"\d+", ussd)
        text = re.sub(r"(?<![\d*])\*?[ \t]*" + r"[ \t]*\*?[ \t]*".join(groups) + r"(?:[ \t]*#)?(?!\d)", ussd, text)

    def compact(m: re.Match[str]) -> str:
        code = re.sub(r"[ \t]", "", m.group(0))
        return f"*{code.strip('*#')}#" if code.startswith("*") or code.endswith("#") else m.group(0)
    return _LOOSE_USSD.sub(compact, text)


def validate_extracted_creative_text(brief: CampaignBrief, text: str, language: Language | None,
                                     guardrails: Guardrails | None = None) -> ValidationReport:
    text = normalize_ocr_text(text, brief.offer.ussd)
    return _report(_creative_text_issues(brief, text, language, guardrails or load_guardrails()))


def first_sentence(body: str) -> str:
    """The opening line a customer reads first: up to the first sentence break, else the first 30 characters.
    Thai breaks only on ! or ? because its abbreviations (บ., ต.ค.) carry full stops."""
    text = " ".join(body.split())
    end = r"[!?]" if has_thai(text) else r"(?<!incl)(?<!excl)[!?.]"
    m = re.match(rf"(.{{6,80}}?{end})(?:\s|$)", text)
    return (m.group(1) if m else text[:30]).strip()


def _states_delta(msg: MessageCopy, delta: float) -> bool:
    return all(any(t.kind == "thb" and t.value == delta for t in extract_tokens(f"{header or ''}\n{body}"))
               for header, body in ((msg.header_th, msg.body_th), (msg.header_en, msg.body_en)))


def validate_plan(brief: CampaignBrief, messages: list[MessageCopy], creatives: Iterable[Creative] = ()) -> list[Issue]:
    """Plan-level checks no single message can answer: R4 delta framing across stages, P (no two messages
    open with the same header or first sentence), and P (no two creatives share a headline)."""
    issues: list[Issue] = [
        _issue("error", "P", f"{cid} repeats the headline of {first}: {headline!r}. Every creative in the plan needs "
                             "its own headline.", lang, "headline")
        for cid, repeats in headline_repeats(creatives).items() for lang, headline, first in repeats
    ]
    end, launch = brief.offer.offer_end_date, brief.launch_date
    if end < launch:
        issues.append(_issue("error", "R7", f"The offer ends {format_date_en(end)} / {format_date_th(end)}, before the "
                                            f"launch on {format_date_en(launch)}. Set an end date on or after launch.", None))
    delta = brief.offer.price_delta_thb
    need = min(PLAN_DELTA_STAGES, sum(not is_granted_freebie_stage(brief, s) for s in brief.stages))
    framed = sorted({m.stage_key for m in messages if delta and _states_delta(m, delta)})
    if delta and delta > 0 and len(framed) < need:
        d = format_number(delta)
        issues.append(_issue("warning", "R4", f"Price-delta framing ('เพิ่มเพียง {d} บ.' / 'just THB {d} more') appears in "
                                              f"{', '.join(framed) or 'no stage'}; state it in both languages in at least "
                                              f"{need} stages.", None))
    for lang in ("th", "en"):
        for part, what in (("header", "header"), ("body", "first sentence")):
            seen: dict[str, str] = {}
            for m in messages:
                text = getattr(m, f"{part}_{lang}") or ""
                line = first_sentence(text) if part == "body" else text
                key = " ".join(line.lower().split())
                if key and key in seen:
                    issues.append(_issue("warning", "P", f"{m.message_id} repeats the {what} of {seen[key]}: {line!r}. "
                                                         "Give every message in the plan its own opening.", lang, f"{part}_{lang}"))
                seen.setdefault(key, m.message_id)
    return issues


def plan_report(brief: CampaignBrief, messages: list[MessageCopy], creatives: Iterable[Creative]) -> ValidationReport:
    return _report(validate_plan(brief, messages, creatives))
