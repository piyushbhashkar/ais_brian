from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Literal

from .models import Language, VatMode

BE_OFFSET = 543

THAI_MONTH_ABBR: tuple[str, ...] = (
    "ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
    "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค.",
)
THAI_MONTH_FULL: tuple[str, ...] = (
    "มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน",
    "กรกฎาคม", "สิงหาคม", "กันยายน", "ตุลาคม", "พฤศจิกายน", "ธันวาคม",
)
EN_MONTH_ABBR: tuple[str, ...] = (
    "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
)


def to_buddhist_year(gregorian_year: int) -> int:
    return gregorian_year + BE_OFFSET


def format_date_th(d: date) -> str:
    return f"{d.day} {THAI_MONTH_ABBR[d.month - 1]} {to_buddhist_year(d.year)}"


def format_date_en(d: date) -> str:
    return f"{d.day} {EN_MONTH_ABBR[d.month - 1]} {d.year}"


def format_date(d: date, lang: Language) -> str:
    return format_date_th(d) if lang == "th" else format_date_en(d)


def thai_month_number(token: str) -> int | None:
    token = token.replace(" ", "")
    for table in (THAI_MONTH_ABBR, THAI_MONTH_FULL):
        if token in table:
            return table.index(token) + 1
    return None


def en_month_number(token: str) -> int | None:
    key = token[:3].title()
    return EN_MONTH_ABBR.index(key) + 1 if key in EN_MONTH_ABBR else None


def format_number(x: float) -> str:
    """220.0 -> "220", 0.99 -> "0.99", 1299 -> "1,299"."""
    if float(x).is_integer():
        return f"{int(x):,}"
    return f"{x:,.2f}".rstrip("0").rstrip(".")


def format_thb_th(x: float) -> str:
    return f"{format_number(x)} บ."


def format_thb_en(x: float) -> str:
    return f"THB {format_number(x)}"


def parse_number(text: str) -> float:
    return float(text.replace(",", ""))


VAT_PHRASES: dict[tuple[VatMode, Language], str] = {
    ("incl", "th"): "(รวม VAT)",
    ("excl", "th"): "(ไม่รวม VAT)",
    ("incl", "en"): "(incl. VAT)",
    ("excl", "en"): "(excl. VAT)",
}

_VAT_PATTERNS: dict[tuple[VatMode, Language], re.Pattern[str]] = {
    ("incl", "th"): re.compile(r"\(\s*รวม\s*VAT\s*\)", re.I),
    ("excl", "th"): re.compile(r"\(\s*ไม่\s*รวม\s*VAT\s*\)", re.I),
    ("incl", "en"): re.compile(r"\(\s*incl(?:\.|uding|usive of)?\s*VAT\s*\)", re.I),
    ("excl", "en"): re.compile(r"\(\s*excl(?:\.|uding|usive of)?\s*VAT\s*\)", re.I),
}


def vat_phrase(vat_mode: VatMode, lang: Language) -> str:
    return VAT_PHRASES[(vat_mode, lang)]


def vat_pattern(vat_mode: VatMode, lang: Language) -> re.Pattern[str]:
    """Matches the canonical phrase and tolerated variants such as "(รวมVAT)" and "(incl.VAT)"."""
    return _VAT_PATTERNS[(vat_mode, lang)]


@dataclass(frozen=True)
class VatMatch:
    start: int
    end: int
    mode: VatMode
    lang: Language


def find_vat_phrases(text: str) -> list[VatMatch]:
    found = [
        VatMatch(m.start(), m.end(), mode, lang)
        for (mode, lang), pattern in _VAT_PATTERNS.items()
        for m in pattern.finditer(text)
    ]
    return sorted(found, key=lambda v: v.start)


_THAI_CHAR = re.compile(r"[฀-๿]")


def has_thai(text: str) -> bool:
    return bool(_THAI_CHAR.search(text))


_GSM7_BASIC = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
_GSM7_EXTENSION = set("^{}\\[~]|€\f")

SmsEncoding = Literal["GSM-7", "UCS-2"]


@dataclass(frozen=True)
class SmsSegments:
    encoding: SmsEncoding
    units: int
    segments: int
    single_limit: int
    multipart_limit: int


def sms_segments(text: str) -> SmsSegments:
    """GSM-7 fits 160 per single SMS / 153 per concatenated part; anything else (Thai included) forces
    UCS-2 at 70 / 67. Extension characters cost two GSM-7 septets; astral characters cost two UCS-2 units."""
    if all(c in _GSM7_BASIC or c in _GSM7_EXTENSION for c in text):
        encoding: SmsEncoding = "GSM-7"
        units = sum(2 if c in _GSM7_EXTENSION else 1 for c in text)
        single, multi = 160, 153
    else:
        encoding = "UCS-2"
        units = sum(2 if ord(c) > 0xFFFF else 1 for c in text)
        single, multi = 70, 67
    if units == 0:
        segments = 0
    elif units <= single:
        segments = 1
    else:
        segments = -(-units // multi)
    return SmsSegments(encoding, units, segments, single, multi)
