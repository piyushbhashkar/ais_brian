from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel

from .models import DataTier, Freebie, Language, Offer
from .thai import format_date_en, format_date_th, format_number, to_buddhist_year, vat_phrase

PriceRole = Literal["target", "current", "delta", "after_price", "excess_rate"]
QuantityKind = Literal["gb", "mbps", "minutes", "hours", "months", "month_ordinal"]

VAT_REQUIRED_ROLES: frozenset[PriceRole] = frozenset({"target", "current", "delta"})


class PricePoint(BaseModel):
    value: float
    role: PriceRole

    @property
    def vat_required(self) -> bool:
        return self.role in VAT_REQUIRED_ROLES


class Benefit(BaseModel):
    key: str
    th: str
    en: str


class FactSheet(BaseModel):
    """Every number and token an offer allows in copy, plus canonical TH/EN phrasings for the prompt.
    Durations are held in hours so "1 วัน" and "24 ชม." are the same fact."""

    vat_mode: Literal["incl", "excl"]
    prices: list[PricePoint]
    quantities: dict[QuantityKind, list[float]]
    ussd: str | None
    link: str | None
    end_date: date
    end_date_th: str
    end_date_en: str
    end_year_be: int
    benefits: list[Benefit]

    def allowed(self, kind: QuantityKind | Literal["thb"]) -> set[float]:
        if kind == "thb":
            return {p.value for p in self.prices}
        return set(self.quantities.get(kind, []))

    def price_roles(self, value: float) -> set[PriceRole]:
        return {p.role for p in self.prices if p.value == value}

    def all_numbers(self) -> set[float]:
        nums = self.allowed("thb")
        for values in self.quantities.values():
            nums |= set(values)
        nums |= {h / 24 for h in self.quantities.get("hours", []) if h % 24 == 0}
        return nums


def _is_5g_max(speed: str) -> bool:
    return "5g" in speed.lower() and "max" in speed.lower()


def _mbps(speed: str) -> float | None:
    digits = "".join(c for c in speed if c.isdigit() or c == ".")
    return float(digits) if digits and "mbps" in speed.lower() else None


def _price_th(offer: Offer, value: float) -> str:
    per = "/เดือน" if offer.product_line == "postpaid" else ""
    return f"{format_number(value)} บ.{per} {vat_phrase(offer.vat_mode, 'th')}"


def _price_en(offer: Offer, value: float) -> str:
    per = "/month" if offer.product_line == "postpaid" else ""
    return f"THB {format_number(value)}{per} {vat_phrase(offer.vat_mode, 'en')}"


def data_tiers_th(tiers: list[DataTier]) -> str:
    parts: list[str] = []
    for i, tier in enumerate(tiers):
        speed = "5G เต็มสปีด" if _is_5g_max(tier.speed) else tier.speed
        if tier.amount_gb is None:
            lead = "เน็ต" if i == 0 else ("และเล่นเน็ต" if i > 1 else "จากนั้นเล่นเน็ต")
            parts.append(f"{lead}ต่อเนื่องไม่อั้นที่ {speed}")
        elif i == 0:
            parts.append(f"เน็ต {speed} {format_number(tier.amount_gb)}GB")
        else:
            parts.append(f"จากนั้น {speed} {format_number(tier.amount_gb)}GB")
    return " ".join(parts)


def data_tiers_en(tiers: list[DataTier]) -> str:
    parts: list[str] = []
    for i, tier in enumerate(tiers):
        speed = "5G max speed" if _is_5g_max(tier.speed) else tier.speed
        if tier.amount_gb is None:
            parts.append(f"{'then ' if i else ''}unlimited at {speed}")
        else:
            parts.append(f"{'then ' if i else ''}{format_number(tier.amount_gb)}GB at {speed}")
    return ", ".join(parts)


def _voice_phrases(offer: Offer) -> tuple[str, str] | None:
    v = offer.voice
    th: list[str] = []
    en: list[str] = []
    if v.onnet_free_24h:
        cap_th = f" (ครั้งละ {v.onnet_per_call_cap_min} นาที)" if v.onnet_per_call_cap_min else ""
        cap_en = f" ({v.onnet_per_call_cap_min}mins/time)" if v.onnet_per_call_cap_min else ""
        th.append(f"โทรฟรีในเครือข่าย AIS 24ชม.{cap_th}")
        en.append(f"free AIS calls 24hrs{cap_en}")
    if v.all_networks_min:
        th.append(f"โทรทุกเครือข่าย {v.all_networks_min} นาที")
        en.append(f"{v.all_networks_min} mins for all networks")
    if v.per_call_cap_min:
        th.append(f"โทรทุกเครือข่ายสูงสุด {v.per_call_cap_min} นาที/ครั้ง")
        en.append(f"calls to all networks up to {v.per_call_cap_min}min/call")
    if not th:
        return None
    th_text, en_text = " + ".join(th), " + ".join(en)
    if v.excess_rate_thb_per_min is not None:
        rate = format_number(v.excess_rate_thb_per_min)
        th_text += f" ส่วนเกิน {rate} บ./นาที"
        en_text += f", excess usage is THB {rate}/min"
    return th_text, en_text


def _freebie_phrases(f: Freebie) -> tuple[str, str]:
    if f.kind == "data":
        gb = format_number(f.data_gb or 0)
        if f.validity_days:
            return (f"ฟรีเน็ตความเร็วสูง {gb}GB นาน {f.validity_days} วัน",
                    f"{gb}GB of FREE high-speed data for {f.validity_days} days")
        if f.validity_hours:
            return (f"ฟรีเน็ต 5G เต็มสปีด {gb}GB ใช้งานได้นาน {f.validity_hours} ชม.",
                    f"{gb}GB of FREE 5G at full speed, valid for {f.validity_hours} hours")
        return f"ฟรีเน็ตความเร็วสูง {gb}GB", f"{gb}GB of FREE high-speed data"
    th = f"ฟรี {f.name_th}"
    en = f"FREE {f.name_en}"
    if f.free_months:
        th += f" {f.free_months} เดือนแรก"
        en += f" for the first {f.free_months} months"
        if f.price_after_thb is not None:
            price = format_number(f.price_after_thb)
            th += f" เดือนที่ {f.free_months + 1} ค่าบริการ {price} บ./เดือน ยกเลิกได้ภายหลัง"
            en += f", then THB {price}/month from month {f.free_months + 1}; you can cancel later"
    return th, en


def _benefits(offer: Offer) -> list[Benefit]:
    out: list[Benefit] = []
    for i, f in enumerate(offer.freebies):
        th, en = _freebie_phrases(f)
        out.append(Benefit(key=f"freebie_{i + 1}_{f.kind}", th=th, en=en))
    name_th = f"{offer.plan_name_th} " if offer.plan_name_th else ""
    name_en = f"{offer.plan_name_en} at " if offer.plan_name_en else ""
    out.append(Benefit(key="target_price",
                       th=f"แพ็กเกจ {name_th}{_price_th(offer, offer.target_price_thb)}",
                       en=f"{name_en}{_price_en(offer, offer.target_price_thb)}"))
    if offer.current_price_thb is not None:
        out.append(Benefit(key="current_price",
                           th=f"จากแพ็กเกจปัจจุบัน {_price_th(offer, offer.current_price_thb)}",
                           en=f"from your current {_price_en(offer, offer.current_price_thb)}"))
    delta = offer.price_delta_thb
    if delta is not None and delta > 0:
        vat_th, vat_en = vat_phrase(offer.vat_mode, "th"), vat_phrase(offer.vat_mode, "en")
        out.append(Benefit(key="price_delta",
                           th=f"เพิ่มเพียง {format_number(delta)} บ. {vat_th}",
                           en=f"just THB {format_number(delta)} more {vat_en}"))
    if offer.data_tiers:
        out.append(Benefit(key="data", th=data_tiers_th(offer.data_tiers), en=data_tiers_en(offer.data_tiers)))
    voice = _voice_phrases(offer)
    if voice:
        out.append(Benefit(key="voice", th=voice[0], en=voice[1]))
    if offer.activation_next_billing_cycle:
        has_data_freebie = any(f.kind == "data" for f in offer.freebies)
        out.append(Benefit(
            key="activation",
            th="ทั้งเน็ตฟรีและแพ็กเกจใหม่เริ่มพร้อมกันรอบบิลถัดไป" if has_data_freebie else "แพ็กเกจใหม่เริ่มรอบบิลถัดไป",
            en=("Free data and your new plan start together next billing cycle."
                if has_data_freebie else "Your new plan starts next billing cycle."),
        ))
    if offer.no_sim_change:
        out.append(Benefit(key="no_sim_change", th="ไม่ต้องเปลี่ยนซิม", en="No SIM change needed"))
    if offer.ussd:
        out.append(Benefit(key="cta_ussd", th=f"กด {offer.ussd}", en=f"Dial {offer.ussd}"))
    if offer.action_link:
        out.append(Benefit(key="cta_link", th=f"คลิก {offer.action_link}", en=f"click {offer.action_link}"))
    out.append(Benefit(key="end_date",
                       th=f"รับสิทธิ์ภายใน {format_date_th(offer.offer_end_date)}",
                       en=f"Offer ends {format_date_en(offer.offer_end_date)}"))
    return out


def build_fact_sheet(offer: Offer) -> FactSheet:
    prices = [PricePoint(value=offer.target_price_thb, role="target")]
    if offer.current_price_thb is not None:
        prices.append(PricePoint(value=offer.current_price_thb, role="current"))
    if offer.price_delta_thb:
        prices.append(PricePoint(value=offer.price_delta_thb, role="delta"))
    for f in offer.freebies:
        if f.price_after_thb is not None:
            prices.append(PricePoint(value=f.price_after_thb, role="after_price"))
    if offer.voice.excess_rate_thb_per_min is not None:
        prices.append(PricePoint(value=offer.voice.excess_rate_thb_per_min, role="excess_rate"))

    gb = [t.amount_gb for t in offer.data_tiers if t.amount_gb is not None]
    gb += [f.data_gb for f in offer.freebies if f.data_gb is not None]
    mbps = [m for t in offer.data_tiers if (m := _mbps(t.speed)) is not None]
    v = offer.voice
    minutes = [m for m in (v.all_networks_min, v.per_call_cap_min, v.onnet_per_call_cap_min) if m]
    hours = [24.0] if v.onnet_free_24h else []
    for f in offer.freebies:
        if f.validity_days:
            hours.append(f.validity_days * 24.0)
        if f.validity_hours:
            hours.append(float(f.validity_hours))
    months = [float(f.free_months) for f in offer.freebies if f.free_months]
    ordinals = [float(f.free_months + 1) for f in offer.freebies if f.free_months and f.price_after_thb is not None]

    return FactSheet(
        vat_mode=offer.vat_mode,
        prices=prices,
        quantities={
            "gb": sorted(set(gb)),
            "mbps": sorted(set(mbps)),
            "minutes": sorted({float(m) for m in minutes}),
            "hours": sorted(set(hours)),
            "months": sorted(set(months)),
            "month_ordinal": sorted(set(ordinals)),
        },
        ussd=offer.ussd,
        link=offer.action_link,
        end_date=offer.offer_end_date,
        end_date_th=format_date_th(offer.offer_end_date),
        end_date_en=format_date_en(offer.offer_end_date),
        end_year_be=to_buddhist_year(offer.offer_end_date.year),
        benefits=_benefits(offer),
    )


def _hours_label(h: float, lang: Language) -> str:
    if h % 24 == 0 and h > 24:
        return f"{format_number(h / 24)} {'วัน' if lang == 'th' else 'days'}"
    return f"{format_number(h)} {'ชม.' if lang == 'th' else 'hours'}"


def fact_sheet_text(offer: Offer, lang: Language) -> str:
    fs = build_fact_sheet(offer)
    vat = vat_phrase(offer.vat_mode, lang)
    lines = [
        "OFFER FACTS (use these phrasings; never introduce a number that is not listed here)"
        if lang == "en" else
        "ข้อมูลข้อเสนอ (ใช้ถ้อยคำเหล่านี้ ห้ามใส่ตัวเลขที่ไม่มีในรายการนี้)",
    ]
    lines += [f"- {b.key}: {getattr(b, lang)}" for b in fs.benefits]
    q = fs.quantities
    nums = [
        "THB " + ", ".join(format_number(p.value) for p in fs.prices),
        "GB " + ", ".join(format_number(x) for x in q["gb"]) if q["gb"] else "",
        "Mbps " + ", ".join(format_number(x) for x in q["mbps"]) if q["mbps"] else "",
        "minutes " + ", ".join(format_number(x) for x in q["minutes"]) if q["minutes"] else "",
        "durations " + ", ".join(_hours_label(h, lang) for h in q["hours"]) if q["hours"] else "",
        "months " + ", ".join(format_number(x) for x in q["months"]) if q["months"] else "",
    ]
    lines.append("Allowed numbers: " + "; ".join(n for n in nums if n))
    if fs.ussd:
        lines.append(f"USSD: {fs.ussd}")
    if fs.link:
        lines.append(f"Link: {fs.link}")
    end = fs.end_date_th if lang == "th" else fs.end_date_en
    calendar = "Buddhist Era year (CE + 543)" if lang == "th" else "Gregorian year"
    lines.append(f"End date: {end} ({calendar}); may be dropped only in the final-call stage.")
    lines.append(f"VAT: write {vat} immediately after the plan price, the current price and the price difference.")
    lines.append("'5G' is the network technology, not a quantity.")
    return "\n".join(lines)
