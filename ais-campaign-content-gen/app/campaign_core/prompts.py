from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from typing import Literal, get_args

from .art_direction import CONCEPTS
from . import facts
from .facts import build_fact_sheet
from .models import CampaignBrief, Channel, CommPlan, Freebie, Language, MessageCopy, Stage
from .thai import format_date_en, format_date_th, format_number, vat_phrase
from .guardrails import Guardrails
from .validator import PLAN_DELTA_STAGES, first_sentence, is_granted_freebie_stage

_ROLE_AND_FACTS = """You are a senior AIS (Advanced Info Service, Thailand) CVM copywriter who writes bilingual Thai and English
SMS, MMS and push-notification (PNS) upsell messages. You have written hundreds of AIS campaigns; your Thai reads like
native AIS marketing copy and your English reads like a native English telco marketer wrote it, not a translation.

HARD RULE, FACTS. Use ONLY the facts in the FACT SHEET you are given. Copy every number, price, data amount, speed, minute
count, day/month count, date, USSD code and link character-for-character as it appears there. Never round, convert, add up
or invent a number. Never invent a benefit, condition, app path, link, code or deadline the fact sheet does not contain.
If the fact sheet has no USSD code, write no USSD code; if it has no link, write no link. The Thai and English versions
must contain exactly the same numbers, the same number of times where practical, and say the same thing.

"""

_CHECKLIST = """AIS ELEMENT CHECKLIST (the AIS/Deloitte review gate; every message is checked against it automatically):
R1 Personal / exclusivity signal in the header or the first sentence ("พิเศษเฉพาะคุณ", "สิทธิพิเศษ 5G สำหรับคุณ" /
   "Exclusively for you", "your exclusive 5G offer", "just for you") so it reads as a targeted offer, not a mass blast.
   Vary its wording and position across the plan; at most one message in a plan opens its body with the bare
   "พิเศษเฉพาะคุณ!" / "Exclusively for you!".
R2 Freebie / bonus benefit FIRST: lead with the free benefit before the paid upgrade ask. Never bury it mid-sentence.
R3 Main offer after the freebie hook: the new price, each data tier including the throttled speed after the allowance
   (e.g. "เน็ต 5G เต็มสปีด 20GB จากนั้นเล่นเน็ตต่อเนื่องไม่อั้นที่ 1Mbps"), and the voice minutes.
R4 Price-delta framing is a PLAN-level element: the MESSAGE STRATEGY tells you whether this stage carries it. When it
   does, write "เพิ่มเพียง X บ. (ไม่รวม VAT)" / "just THB X more (excl. VAT)" once, X = price_delta from the fact sheet
   (with the VAT phrase the fact sheet uses). Never present the delta as the new price and never add it to the new
   price. When it does not, leave out both the current price and the delta.
R5 VAT phrase immediately after every price point, exactly as the fact sheet words it: postpaid "(ไม่รวม VAT)" / "(excl. VAT)",
   prepaid "(รวม VAT)" / "(incl. VAT)".
R6 Activation timing: when the fact sheet says the plan starts next billing cycle, say that the freebie and the new plan start
   TOGETHER on the next billing cycle ("ทั้งเน็ตฟรีและแพ็กเกจใหม่เริ่มพร้อมกันรอบบิลถัดไป" / "Your free data and new plan both
   start next billing cycle."). Never imply the freebie is instant in that case.
R7 Campaign end date: Thai uses Buddhist Era with Thai month abbreviations ("รับสิทธิ์ภายใน 9 ต.ค. 2569"); English uses
   "9 Oct 2026" ("Offer ends 9 Oct 2026" / "by 9 Oct 2026"). Use the exact date strings from the fact sheet. Include it in every
   message; only a final-call message may drop it. Write "final day" / "วันสุดท้าย" only when the MESSAGE STRATEGY says
   this message is sent on the last day.
R8 CTA matched to the stage, firm but never pushy (AIS reviewer: ห้ามเร่งเกินไป, do not rush the customer): soft
   ("สมัครเลย" / "Sign up today") -> medium -> urgent ("สมัครก่อนหมดเขต 9 ต.ค. 2569" / "Offer ends 9 Oct 2026") -> final
   ("แจ้งเตือนครั้งสุดท้าย" / "Final reminder"). Urgency comes from stating the deadline, never from pressure words
   (no อย่าพลาด, รีบ, ด่วน / Don't miss out, Hurry, Act now). SMS and MMS CTAs use the USSD code
   ("กด *788*xxxx#" / "Dial *788*xxxx#"). PNS CTAs use tap wording ("กดเพื่อรับสิทธิ์" / "Tap to claim") and no USSD code.
R9 Thai and English versions both exist and match in meaning and in every number.
R10 Freebie already granted: when the stage says the free trial/bonus has already been given (e.g. prepaid D0 free trial),
   say AIS has given/activated it for the customer ("AIS มอบ...ให้คุณแล้ว" / "AIS is giving you ..."). Never frame an
   already-granted freebie as something to buy, claim or sign up for.
R11 Content subscription trials (e.g. ReelShort free for 3 months): always disclose the charge that follows, exactly as the
   fact sheet gives it (e.g. "เดือนที่ 4 ค่าบริการ 39 บ./เดือน" / "then THB 39/month from month 4"), and that the customer can
   cancel later ("ยกเลิกได้ภายหลัง" / "cancel anytime"), in both languages.
R12 English spelling and grammar must be correct (e.g. "high-speed", never "hight-speed").

MESSAGE STRATEGY. The CAMPAIGN PLAN gives each stage a strategy: what the header and first sentence lead with, the
angle, which facts are mandatory or optional or left out, opener patterns from the AIS "Opener Examples by Tone" sheet,
and phrasings to avoid. Follow it. The plan is read as a sequence by one customer, so each message must open
differently and feel like a new beat, while the mandatory facts stay complete and exact. After the lead, keep the
mandatory facts compact: one clear run of plan price, data tiers and voice, not a restated list.

"""

_VOICE = """NATIVE THAI. Write the Thai first, as an AIS Thai copywriter would, then the English to match it. Never carry English
structure into Thai: no "ทั้งสอง...", no stacked "สำหรับคุณ" / "ของคุณ", no calques such as "แถมสิทธิ์สำหรับคุณ" or
"อยู่ห่างแค่แตะเดียว" (one tap away). Natural forms: "รับสิทธิ์พิเศษ", "แค่แตะเดียวก็พร้อมใช้". Activation in Thai is always
"ทั้งเน็ตฟรีและแพ็กเกจใหม่เริ่มพร้อมกันรอบบิลถัดไป" (or "เริ่มใช้งานพร้อมกันรอบบิลถัดไป"). The body never opens with the header's
words, and no word repeats inside one sentence.

AIS VOICE. Friendly, upbeat, confident, concise; a helpful brand talking to one customer. Benefit-led verbs (รับ, สัมผัส,
อัปเกรด / get, enjoy, move up). No emoji, no hashtags, no ALL-CAPS sentences (single emphasis words like FREE are fine),
no double quotes in PNS copy, no competitor names, no superlatives the facts do not support. Do not write "on us" next
to FREE (AIS reviewers flagged it as redundant).

THAI TYPOGRAPHY (follow the approved AIS copy):
- Baht: number, space, "บ." e.g. "399 บ./เดือน (ไม่รวม VAT)", "220 บ. (รวม VAT)", "เพิ่มเพียง 100 บ."
- Units stick to numbers: "20GB", "1Mbps", "15Mbps"; minutes "100 นาที"; validity "นาน 30 วัน"; "24ชม."
- Plan data: "เน็ต 5G เต็มสปีด 20GB จากนั้นเล่นเน็ตต่อเนื่องไม่อั้นที่ 1Mbps"; voice "โทรทุกเครือข่าย 100 นาที".
- Dates: "9 ต.ค. 2569" (Buddhist Era). USSD: "กด *788*1061#".
- Freebie: "รับฟรีเน็ตความเร็วสูง 3GB นาน 30 วัน".
ENGLISH STYLE: "THB 399/month (excl. VAT)", "20GB at 5G max speed, then unlimited at 1Mbps", "100 mins for all networks",
"3GB of FREE high-speed data for 30 days", "Dial *788*1061# by 9 Oct 2026", "Tap to claim."

"""

COPYWRITER_SYSTEM = _ROLE_AND_FACTS + _CHECKLIST + _VOICE


JUDGE_SYSTEM = """You are an independent reviewer for AIS, Thailand's largest mobile operator: a native-Thai senior copy
editor who also edits English telco copy. You review CRM messages (SMS, MMS, push notification), each in Thai and
English. Deterministic checks for prices, numbers, dates, VAT, USSD codes and the element checklist run separately; do
not re-check arithmetic. Score each message on:
1. Native Thai: reads as if an AIS Thai copywriter wrote it, not translated from English. Penalise translationese
   (English word order, stacked "ของคุณ", literal calques, noun-heavy phrasing), wrong or missing particles (เลย, นะ,
   กัน, สิ) where a native writer would use them, register that does not suit AIS broadcast copy (friendly and polite,
   no slang the brand would not print), spelling, tone marks and Thai number/unit typography.
2. Lock-screen hook: the first 40 characters (header for MMS/PNS, body for SMS) tell the customer what is in it for
   them and make them want to open it.
3. TH/EN parity: same offer, conditions, CTA intent and emphasis; the English reads like a native telco marketer.
4. Stage fit: matches the stage tone, objective and CTA strength, and opens differently from a generic offer blast.
5. Brand fit: confident, warm AIS voice; no hype the facts do not support; no emoji.
Score 0-10 with one decimal: 10 flawless; 9 send as is, a nit at most; 8 minor edits; 6 acceptable with edits; below 6
rewrite. Notes: each concrete problem with the exact phrase and a better alternative, under 60 words; empty if none."""


def _data_dirs() -> list[Path]:
    here = Path(__file__).resolve()
    return [here.parents[1] / "data", here.parents[2] / "data"]


class GoldenMessage(MessageCopy):
    brief_id: str


@lru_cache(maxsize=1)
def golden_messages() -> tuple[GoldenMessage, ...]:
    for d in _data_dirs():
        path = d / "golden_messages.json"
        if path.exists():
            return tuple(GoldenMessage.model_validate(m) for m in json.loads(path.read_text(encoding="utf-8")))
    return ()


def _example_json(m: MessageCopy) -> str:
    return json.dumps(
        {"header_th": m.header_th, "body_th": m.body_th, "header_en": m.header_en, "body_en": m.body_en},
        ensure_ascii=False,
    )


def personalise(brief: CampaignBrief) -> bool:
    notes = brief.brand_notes.lower()
    return "personalise" in notes or "personalize" in notes


def prior_lines(prior_plan: CommPlan | None) -> list[str]:
    if prior_plan is None:
        return []
    lines: list[str] = []
    for m in prior_plan.messages:
        lines += [h for h in (m.header_th, m.header_en) if h]
        lines += [first_sentence(m.body_th), first_sentence(m.body_en)]
    for c in prior_plan.creatives:
        lines += [cc.headline for cc in (c.copy_th, c.copy_en) if cc]
    return sorted({ln for ln in lines if ln})


HeroKind = Literal["freebie", "speed", "delta", "deadline"]


@dataclass(frozen=True)
class MessageStrategy:
    """How one journey stage sells. Openers may use {freebie_th|en}, {delta_th|en}, {end_th|en}; one whose
    placeholder this offer or stage cannot fill is skipped."""

    key: str
    tone_words: tuple[str, ...]
    lead: str
    angle: str
    openers: tuple[tuple[str, str], ...]
    avoid: tuple[str, ...]
    heroes: tuple[HeroKind, ...]
    carries_delta: bool = False
    must: tuple[str, ...] = ()


# Match order matters: "Gift-led value" hits gift_value before gift_offer, "Urgency - final call" final_call before
# urgency, "Playful imagery" playful_imagery before playful_prompt.
STRATEGIES = (
    MessageStrategy(
        "free_trial", ("free trial", "trial"), "the gift itself: AIS has already put the free 5G data on the customer's number",
        "A warm gift note. Say it is already active and how to enjoy it now. Nothing to buy, claim or dial.",
        (("ของขวัญพิเศษ สำหรับคนพิเศษ AIS มอบเน็ต 5G เต็มสปีดให้คุณแล้ว", "Your exclusive gift from AIS is here: 5G at full speed, already on your number."),
         ("AIS มอบสิทธิพิเศษเฉพาะคุณ รับเน็ต 5G เต็มสปีดฟรี", "AIS is giving you FREE 5G at full speed to try.")),
        ("any price, USSD code, sign-up or upgrade wording",), ("freebie",)),
    MessageStrategy(
        "continuity", ("continuity",), "keeping the 5G they just tried: liked it? keep it going",
        "Bridge from the finished trial to the plan; the plan keeps the 5G feeling going, the content freebie is the bonus.",
        (("ไปต่อกับ 5G สนุกกับ 5G ต่อแบบยาวๆ", "Loving the 5G experience? Keep the 5G fun going."),
         ("คิดถึง 5G ไหม?", "Missing 5G already?"), ("ติดใจความเร็ว 5G แล้วใช่ไหม?", "Hooked on 5G speed already?")),
        ("offering the finished free data trial again",), ("speed", "freebie")),
    MessageStrategy(
        "final_call", ("final", "last"), "last chance: this is the final reminder before the offer ends",
        "The shortest, most direct message of the plan: last-chance line, freebie and plan in one breath, CTA. A closing "
        "thank-you fits ('ขอบคุณที่ไว้วางใจ AIS' / 'Thank you for being with AIS').",
        (("สิทธิพิเศษ 5G ของคุณกำลังจะหมด", "Your 5G offer is expiring soon."),
         ("แจ้งเตือนครั้งสุดท้ายก่อนสิทธิพิเศษ 5G ของคุณสิ้นสุด {end_th}", "Last reminder before your 5G offer ends on {end_en}."),
         ("ยังทันนะ! สิทธิพิเศษ 5G ของคุณใกล้ปิดแล้ว", "Still time! Your 5G offer closes soon.")),
        ("opening the body with the freebie sentence", "a long benefit list before the CTA"), ("deadline", "freebie")),
    MessageStrategy(
        "urgency", ("days left", "urgency", "deadline", "remind"),
        "the deadline: only a few days left, with the end date in the header or first sentence",
        "Time pressure without panic: end date up front, then the freebie still waiting, then the plan. Firm CTA that "
        "states the deadline ('สมัครก่อนหมดเขต' / 'Offer ends'), never pressure words.",
        (("เหลือเวลาอีกไม่กี่วัน สิทธิ์ 5G ของคุณยังรออยู่", "Only days left. Your 5G offer is still waiting."),
         ("สิทธิพิเศษ 5G สำหรับคุณสิ้นสุด {end_th}", "Your exclusive 5G offer ends on {end_en}, and time is running short."),
         ("พร้อมสัมผัสความต่างของ 5G หรือยัง? รับสิทธิ์ก่อนหมดเขต", "Ready to feel the difference with 5G? Claim it before the offer ends.")),
        ("leading with the freebie or the price instead of the deadline",), ("deadline", "freebie")),
    MessageStrategy(
        "gift_value", ("gift-led value", "value", "price"), "the value of the freebie, then how small the step up in price is",
        "Rational and benefit-led: what the price difference buys. Price-difference line straight after the freebie; "
        "the current plan price may appear once for comparison.",
        (("{delta_th} รับความเร็ว 5G ที่เหนือกว่า ดูวิดีโอลื่นไหล ดาวน์โหลดไวขึ้น", "For {delta_en}, get a faster 5G experience, smoother streaming, quicker downloads."),
         ("{freebie_th} รอคุณอยู่", "Your {freebie_en} is waiting."), ("ดูให้สุด! {freebie_th}", "Binge {freebie_en}!")),
        ("stacking new price, current price and delta in one sentence",), ("freebie", "delta"), carries_delta=True),
    MessageStrategy(
        "playful_imagery", ("imagery", "stream", "binge", "series"),
        "one vivid everyday moment 5G speed makes better (a download done before you blink, the next episode playing)",
        "Paint the scene in the header or first sentence, then turn it into the facts ('that is life on this plan'). "
        "The freebie comes after the scene and before the price.",
        (("สัมผัส 5G เร็วแค่พริบตา", "Imagine your next download finishing before you can blink."),
         ("ดาวน์โหลดเร็วแค่พริบตากับ 5G", "Blink and your download is done."),
         ("5G พร้อม ซีรีส์พร้อม! {delta_th}", "5G ready. Your next binge is {delta_en}!")),
        ("abstract claims ('experience the difference') instead of a concrete scene",
         "'ทันที' / 'instantly', even about downloads: it reads as instant activation"), ("speed", "delta"), carries_delta=True),
    MessageStrategy(
        "playful_prompt", ("prompt", "playful", "ease", "easy"),
        "how easy the upgrade is: one dial (SMS/MMS) or one tap (PNS), no SIM change",
        "Light and teasing: short sentences or a playful question. Ease is the hook, then the freebie, then the plan.",
        (("พร้อมไป 5G ด้วยกันไหม?", "Ready. Set. 5G. Shall we?"), ("แค่กดรับสิทธิ์ ก็ไป 5G ได้เลย", "One tap. That is the whole story."),
         ("เปลี่ยนเป็น 5G ง่ายนิดเดียว", "Your 5G plan is one dial away, and yes, it really is that easy.")),
        ("leading with the freebie or the price instead of the ease",), ("speed", "freebie"), must=("no_sim_change",)),
    MessageStrategy(
        "gift_offer", ("gift", "intro", "welcome", "relevance"), "the free data gift, as a warm welcome: the phone is ready for 5G",
        "Warm and welcoming: gift first, then the plan in plain terms. The one stage where opening with the "
        "exclusivity hook is expected.",
        (("มือถือของคุณพร้อมใช้ 5G แล้ว พิเศษเฉพาะคุณ! {freebie_th}", "Your phone is ready for 5G. Enjoy an exclusive offer just for you: {freebie_en}."),
         ("ปลดล็อก 5G ให้เครื่องคุณ", "Unlock your phone's 5G potential."),
         ("สัมผัสประสบการณ์ที่ดียิ่งขึ้นกับ 5G", "Step into a better experience with 5G.")),
        (), ("freebie", "speed")),
)
_BY_CTA = {cta: next(s for s in STRATEGIES if s.key == key) for cta, key in
           (("soft", "gift_offer"), ("medium", "gift_value"), ("urgent", "urgency"), ("final", "final_call"))}
# Stages that pick up the price difference when the strategies alone give fewer than PLAN_DELTA_STAGES.
_DELTA_FALLBACK = ("playful_prompt", "gift_offer", "continuity", "urgency", "final_call", "gift_value", "playful_imagery")
LAST_DAY_OPENER = ("วันสุดท้าย! รับสิทธิ์อัปเกรด 5G ภายในวันนี้", "Final day to claim your 5G upgrade!")
PLAN_AVOID = (
    'opening the body with the bare "พิเศษเฉพาะคุณ!" / "Exclusively for you!" (only the gift-led offer stage may)',
    'opening with the freebie-plus-price formula ("Get 3GB ... when you move up to ... at THB ...") unless the lead is the freebie',
)


def strategy_for(stage: Stage) -> MessageStrategy:
    tone = stage.tone.lower()
    return next((s for s in STRATEGIES if any(w in tone for w in s.tone_words)), _BY_CTA[stage.cta_strength])


def delta_stages(brief: CampaignBrief) -> frozenset[str]:
    """Stage keys that carry the price-delta framing: the value-led strategies, topped up to PLAN_DELTA_STAGES."""
    if not brief.offer.price_delta_thb or brief.offer.price_delta_thb <= 0:
        return frozenset()
    eligible = [s for s in brief.stages if not is_granted_freebie_stage(brief, s)]
    chosen = [s.key for s in eligible if strategy_for(s).carries_delta]
    rank = {k: i for i, k in enumerate(_DELTA_FALLBACK)}
    rest = [s.key for s in sorted(eligible, key=lambda s: rank.get(strategy_for(s).key, len(rank))) if s.key not in chosen]
    return frozenset(chosen + rest[: max(0, PLAN_DELTA_STAGES - len(chosen))])


def sends_on_last_day(brief: CampaignBrief, stage: Stage) -> bool:
    """True when the stage goes out on (or after) the offer end date; D1 is the launch date."""
    m = re.fullmatch(r"D(\d+)(?:\+(\d+))?", stage.send_offset.replace(" ", ""))
    return bool(m) and brief.launch_date + timedelta(days=int(m[1]) - 1 + int(m[2] or 0)) >= brief.offer.offer_end_date


def selling_freebies(brief: CampaignBrief, stage: Stage) -> list[Freebie]:
    """Freebies this stage may talk about: the granted data trial only on its own stage, never after it."""
    freebies = brief.offer.freebies
    if is_granted_freebie_stage(brief, stage):
        return [f for f in freebies if f.kind == "data"]
    if any(is_granted_freebie_stage(brief, s) for s in brief.stages):
        return [f for f in freebies if f.kind != "data"]
    return list(freebies)


def strategy_openers(brief: CampaignBrief, stage: Stage) -> list[tuple[str, str]]:
    offer = brief.offer
    slots = {"end_th": format_date_th(offer.offer_end_date), "end_en": format_date_en(offer.offer_end_date)}
    f = next(iter(selling_freebies(brief, stage)), None)
    if f is not None and f.kind == "data" and f.data_gb:
        slots |= {"freebie_th": f"ฟรีเน็ต {format_number(f.data_gb)}GB", "freebie_en": f"FREE {format_number(f.data_gb)}GB"}
    elif f is not None and f.free_months:
        slots |= {"freebie_th": f"{f.name_th} ฟรี {f.free_months} เดือน", "freebie_en": f"{f.name_en} FREE for {f.free_months} months"}
    if stage.key in delta_stages(brief):
        d = format_number(offer.price_delta_thb or 0)
        slots |= {"delta_th": f"เพิ่มเพียง {d} บ. {vat_phrase(offer.vat_mode, 'th')}",
                  "delta_en": f"just THB {d} more {vat_phrase(offer.vat_mode, 'en')}"}
    out = [LAST_DAY_OPENER] if strategy_for(stage).key == "final_call" and sends_on_last_day(brief, stage) else []
    for th, en in strategy_for(stage).openers:
        try:
            out.append((th.format_map(slots), en.format_map(slots)))
        except KeyError:
            continue
    return out


CREATIVE_RULES = """
ON-IMAGE CREATIVE COPY. You also write the short text that a designer lays over a 1040x1040 MMS/PNS image. Every field is a
few words; the image carries the mood, the words carry the facts. Reference layout (AIS-approved creative, Thai / English):
- headline: "สัมผัสประสบการณ์ที่ดียิ่งขึ้นกับ 5G" / "FREE! high-speed data"   (hook, <= 40 characters)
- subheadline: "ฟรี เน็ตความเร็วสูง" / "Exclusively for you"   (<= 30 characters)
- hero_value: "3GB"   (the single biggest number; the prompt fixes which fact it is for this creative)
- hero_unit: "30 วัน" / "30 days"   (what qualifies the hero value)
- badge: "เมื่ออัปแพ็กเกจหลัก" / "exclusively for you"   (pill label, <= 24 characters)
- price_main: "เพิ่มเพียง 100 บ." / "For an extra 100 THB"   (the price difference only on stages that carry it, else the plan price)
- price_sub: "เป็น 399 บ./เดือน (ไม่รวม VAT)" / "to 399 THB/month (excl. VAT)"
- benefit_main: "เน็ต 5G เต็มสปีด 20GB" / "20GB of 5G data at top speed"
- benefit_sub: "จากนั้น 1Mbps โทร 100 นาที" / "then 1Mbps, plus 100 voice mins"
- footer: "รับสิทธิ์ภายใน 9 ต.ค. 2569" / "Offer ends 9 Oct 2026"
- cta: MMS "กด *788*1061#" / "Dial *788*1061#"; PNS "กดเลย" / "TAP NOW"
If any field names a content trial (e.g. ReelShort), benefit_sub or footer must also carry its after-trial charge and
that the customer can cancel later, worded as in the fact sheet (R11); otherwise leave the content trial off the image.
The headline follows the VISUAL CONCEPT (a gift box says FREE, a magnifier and alarm clock say the deadline, a hand
reaching out says claim it now), so two creatives of one message never share a headline. Every number and date on the
image must equal the fact sheet exactly. Write all fields in the requested language only
(numbers, GB, Mbps, 5G and USSD codes are language-neutral)."""


# Headline direction per art_direction concept id, with Deloitte-style examples (TH, EN).
CONCEPT_HEADLINES: dict[str, tuple[str, tuple[tuple[str, str], ...]]] = {
    "neon_gift_box": ("unwrapping a gift: lead with FREE", (("ฟรี! เน็ตความเร็วสูง", "FREE! high-speed data"),)),
    "cloud_lounger": ("light, floating, carefree", (("สัมผัสประสบการณ์ที่ดียิ่งขึ้นกับ 5G", "Step into a better experience with 5G"),)),
    "studio_reach": ("a hand reaching out to hand it over: claim it now", (
        ("รับสิทธิ์เลยตอนนี้ ก่อนหมดเขต", "Claim it right now, before it's gone."),
        ("แค่เอื้อมมือ ก็ไป 5G ได้เลย", "5G, right within reach"))),
    "urban_fisheye_dancer": ("energy, unlocking the phone", (("ปลดล็อก 5G ให้เครื่องคุณ", "Unlock your phone's 5G potential."),)),
    "bts_commuter_series": ("a series on the commute with no buffering", (("ซีรีส์ลื่นทุกสถานี", "Every stop, zero buffering"),)),
    "pastel_glam_rollers": ("glam and playful, series-ready", (("5G พร้อม ซีรีส์พร้อม!", "5G ready. Series ready."),)),
    "lush_set_selfie": ("a picnic-day treat: big value for a small step up", (("อัปเป็น 5G คุ้มกว่าที่คิด", "More 5G for a small step up"),)),
    "bluesky_bubbles_selfie": ("fresh air: feel the difference", (("พร้อมสัมผัสความต่างของ 5G หรือยัง?", "Ready to feel the difference with 5G?"),)),
    "final_day_magnifier": ("looking hard at the clock: the deadline", (("แจ้งเตือนครั้งสุดท้าย", "Final reminder"),)),
    "balloon_release": ("do not let it float away", (("อย่าปล่อยให้ 5G หลุดมือ!", "Don't let your 5G float away!"),)),
    "scooter_rider_giant_phone": ("speed on the move", (("5G เต็มสปีด ไปได้ทุกที่", "Full-speed 5G, wherever you ride"),)),
    "cyber_cubes": ("digital, next level", (("ยกระดับสู่ 5G", "Level up to 5G"),)),
}
LAST_DAY_HEADLINE = ("วันสุดท้าย!", "Final day")


def hero_spec(brief: CampaignBrief, stage: Stage, kind: HeroKind, language: Language) -> tuple[str, str] | None:
    """The fixed hero_value / hero_unit for one hero kind, or None when this offer or stage has no such fact."""
    offer = brief.offer
    th = language == "th"
    if kind == "freebie":
        f = next(iter(selling_freebies(brief, stage)), None)
        if f is None:
            return None
        if f.kind == "data" and f.data_gb:
            gb = f"{format_number(f.data_gb)}GB"
            if f.validity_days:
                return gb, f"{f.validity_days} {'วัน' if th else 'days'}"
            if f.validity_hours:
                return gb, f"{f.validity_hours} {'ชม.' if th else 'hours'}"
            return gb, "ฟรี" if th else "FREE"
        if f.free_months:
            return str(f.free_months), f"เดือน ดู {f.name_th} ฟรี" if th else f"months of FREE {f.name_en}"
        return None
    if kind == "speed":
        tier = next((t for t in offer.data_tiers if t.amount_gb), None)
        if tier is None:
            return None
        five_g = "5g" in tier.speed.lower() and "max" in tier.speed.lower()
        unit = ("5G เต็มสปีด" if five_g else f"ที่ {tier.speed}") if th else ("at 5G max speed" if five_g else f"at {tier.speed}")
        return f"{format_number(tier.amount_gb)}GB", unit
    if kind == "delta":
        if stage.key not in delta_stages(brief):
            return None
        d = format_number(offer.price_delta_thb or 0)
        vat = vat_phrase(offer.vat_mode, language)
        return (f"{d} บ.", f"เพิ่มเพียงเท่านี้ {vat}") if th else (f"THB {d}", f"more {vat}")
    end = format_date_th(offer.offer_end_date) if th else format_date_en(offer.offer_end_date)
    return end.rsplit(" ", 1)[0], "หมดเขตรับสิทธิ์" if th else "offer ends"


def hero_for_slot(brief: CampaignBrief, stage: Stage, index: int) -> HeroKind:
    """Hero kind for the index-th creative of a stage: the strategy's preferences in turn, skipping unavailable ones."""
    kinds: list[HeroKind] = [k for k in strategy_for(stage).heroes if hero_spec(brief, stage, k, "en")]
    kinds = kinds or [k for k in get_args(HeroKind) if hero_spec(brief, stage, k, "en")]
    return kinds[index % len(kinds)]


_CTA_KEYS = {"cta_ussd", "cta_link"}


def fact_plan(brief: CampaignBrief, stage: Stage) -> tuple[list[str], list[str], list[str]]:
    """Fact-sheet keys a stage must include, may include, and must leave out (the CTA is per channel)."""
    keys = [b.key for b in build_fact_sheet(brief.offer).benefits if b.key not in _CTA_KEYS]
    allowed = {f"freebie_{i + 1}_{f.kind}" for i, f in enumerate(brief.offer.freebies) if f in selling_freebies(brief, stage)}
    if is_granted_freebie_stage(brief, stage):
        must = [k for k in keys if k in allowed]
        return must, [], [k for k in keys if k not in must]
    must_keys = {"target_price", "data", "voice", "activation", *strategy_for(stage).must}
    may_keys = {"no_sim_change"}
    (may_keys if stage.cta_strength == "final" else must_keys).add("end_date")
    if stage.key in delta_stages(brief):
        must_keys.add("price_delta")
        may_keys.add("current_price")
    must = [k for k in keys if k in allowed or k in must_keys]
    may = [k for k in keys if k in may_keys and k not in must]
    return must, may, [k for k in keys if k not in must and k not in may]


def _stage_block(brief: CampaignBrief, stage: Stage) -> str:
    strategy = strategy_for(stage)
    must, may, leave = fact_plan(brief, stage)
    granted = is_granted_freebie_stage(brief, stage)
    lines = [
        f"STAGE {stage.key} ({stage.send_offset}, {stage.tone}; objective: {stage.objective}; CTA strength "
        f"{stage.cta_strength}; channels {', '.join(stage.channels)}). Strategy {strategy.key}.",
        f"- Lead (header and first sentence): {strategy.lead}.",
        f"- Angle: {strategy.angle}",
        "- Opener patterns (write fresh lines in this spirit):",
        *(f"    {n}. TH: {th} | EN: {en}" for n, (th, en) in enumerate(strategy_openers(brief, stage)[:3], 1)),
        f"- Facts. Must include: {', '.join(must) or 'none'}. May include: {', '.join(may) or 'none'}. "
        f"Leave out: {', '.join(leave) or 'none'}.",
    ]
    if granted:
        lines.append("- FREE TRIAL (R10): the free data is already on the customer's line. Say AIS has given it. No price, "
                     "no USSD code, no link, no sign-up or purchase words, no upgrade ask.")
    elif stage.key in delta_stages(brief):
        lines.append("- Price difference: this stage carries the plan's delta framing; state price_delta once.")
    elif brief.offer.price_delta_thb:
        lines.append("- Price difference: other stages carry it; leave out the current price and the delta.")
    if strategy.key == "final_call":
        lines.append("- Sent on the last day of the offer: 'final day' / 'วันสุดท้าย' wording is true."
                     if sends_on_last_day(brief, stage) else
                     "- Sent before the last day: no 'final day', 'today only', 'วันสุดท้าย' or 'วันนี้วันเดียว'.")
    lines.append("- Avoid: " + "; ".join(strategy.avoid) + ".")
    return "\n".join(lines)


def _plan_examples(brief: CampaignBrief, k: int = 2) -> list[GoldenMessage]:
    """One AIS-approved message from another campaign per stage tone, nearest tone first, deduplicated."""
    pool = [m for m in golden_messages() if m.brief_id != brief.brief_id]
    picked: list[GoldenMessage] = []
    for stage in brief.stages:
        words = set(stage.tone.lower().split())
        best = max(pool, key=lambda m: (len(words & set(m.tone.lower().split())), m.channel != "SMS"), default=None)
        if best is not None and best not in picked:
            picked.append(best)
    return picked[:k]


def _campaign_facts(brief: CampaignBrief) -> list[str]:
    return [
        f"CAMPAIGN: {brief.campaign_name}\nSEGMENT: {brief.segment_name}. {brief.segment_description}"
        + (f"\nBRAND NOTES: {brief.brand_notes}" if brief.brand_notes else ""),
        "THAI FACTS:\n" + facts.fact_sheet_text(brief.offer, "th") + "\n\nENGLISH FACTS:\n"
        + facts.fact_sheet_text(brief.offer, "en"),
    ]


def _freshness(avoid: Sequence[str]) -> list[str]:
    return ["FRESHNESS: this campaign ran before. Never reuse these earlier headers, openers or headlines, or close "
            "paraphrases:\n" + "\n".join(f"- {a}" for a in avoid)] if avoid else []


def prohibited_block(g: Guardrails | None) -> list[str]:
    """The configured prohibited terms as a negative constraint (rule G1 checks them after writing)."""
    if g is None or not g.prohibited_terms:
        return []
    by_cat: dict[str, list[str]] = {}
    for t in g.prohibited_terms:
        by_cat.setdefault(t.category, []).append(t.term)
    lines = [f"- {cat.replace('_', ' ')}: " + ", ".join(f'"{w}"' for w in words) for cat, words in by_cat.items()]
    return ["PROHIBITED WORDING (G1, checked automatically; never write these in either language, in any form):\n"
            + "\n".join(lines) + "\n'Free' / 'ฟรี' on a paid-plan freebie is allowed only in copy that also states the "
            "plan price. Urgency comes from the stated end date, never from pressure words."]


def sms_rules(g: Guardrails | None) -> str:
    if g is None or not g.sms_length:
        return _CHANNEL_RULES["SMS"]
    th, en = g.sms_length.get("th"), g.sms_length.get("en")
    need = ", ".join(sorted(g.mandatory("SMS")))
    return (_CHANNEL_RULES["SMS"] + " SMS LENGTH (S1, hard limit): "
            + (f"body_th {th.min}-{th.max} Thai characters (a consonant with its vowel and tone marks counts as one), " if th else "")
            + (f"body_en {en.min}-{en.max} characters including spaces. " if en else "")
            + f"SMS carries ONLY these facts: {need} (price_vat = the plan price with its VAT phrase; key_benefit = the "
            "freebie amount; cta = the USSD code; end_date = the exact end date). This overrides the stage's Must "
            "include list: leave out data tiers, voice minutes, activation timing, current price and price difference "
            "(MMS/PNS carry them). No opener longer than two words. Keep the price, the USSD code and the date "
            "each in one piece.")


def plan_system(brief: CampaignBrief, avoid: Sequence[str] = (), guardrails: Guardrails | None = None) -> str:
    """System prompt shared byte-for-byte by every journey call of one plan, so the endpoint can cache it."""
    parts = [
        COPYWRITER_SYSTEM, *_campaign_facts(brief), *prohibited_block(guardrails),
        "CAMPAIGN PLAN (one customer receives these stages in order; every message is a distinct beat, and the "
        "channels of one stage open differently from each other). In every paid stage avoid: " + "; ".join(PLAN_AVOID)
        + ".\n\n" + "\n\n".join(_stage_block(brief, s) for s in brief.stages),
    ]
    if personalise(brief):
        parts.append('PERSONALISATION: open every body with the merge tag {{first_name}} in both languages '
                     '(e.g. "คุณ{{first_name}} ..." / "{{first_name}}, ..."). Use no other merge tags.')
    examples = _plan_examples(brief)
    if examples:
        parts.append("STYLE EXAMPLES (AIS-approved copy from a DIFFERENT campaign; match rhythm and typography, NEVER "
                     "their facts or numbers):\n" + "\n".join(f"- {m.channel} / {m.tone}: {_example_json(m)}" for m in examples))
    return "\n\n".join(parts + _freshness(avoid))


def creative_system(brief: CampaignBrief, avoid: Sequence[str] = (), guardrails: Guardrails | None = None) -> str:
    """System prompt shared byte-for-byte by every creative call of one plan."""
    return "\n\n".join([_ROLE_AND_FACTS + _VOICE + CREATIVE_RULES, *_campaign_facts(brief), *prohibited_block(guardrails),
                        *_freshness(avoid)])


_CHANNEL_RULES: dict[Channel, str] = {
    "SMS": "SMS: header_th and header_en are null. CTA dials cta_ussd.",
    "MMS": "MMS: short punchy header (15-60 characters). CTA dials cta_ussd; cta_link may follow.",
    "PNS": "PNS: the header is a lock-screen hook, its first 40 characters must make the customer open it. Tap "
           "wording CTA (กดเพื่อรับสิทธิ์ / Tap to claim), no USSD code, no link, no double quotes.",
}


def _lane(brief: CampaignBrief, channel: Channel) -> int:
    """Opener pattern each channel starts from, so parallel journeys of one stage open differently."""
    return {"SMS": 1, "MMS": 2, "PNS": 3}[channel]


def journey_prompt(brief: CampaignBrief, channel: Channel, stage_keys: Sequence[str],
                   revise: dict[str, tuple[MessageCopy, str]] | None = None, request: str | None = None,
                   guardrails: Guardrails | None = None) -> str:
    rules = sms_rules(guardrails) if channel == "SMS" else _CHANNEL_RULES[channel]
    parts = [
        f"Write the {channel} journey: one {channel} message for each of stages {', '.join(stage_keys)}, each following "
        f"its stage strategy in the CAMPAIGN PLAN. {rules} No two messages of this journey share a "
        f"header or first sentence. Other channels of the same stage are written in parallel, so start each opening "
        f"from the stage's opener pattern number {_lane(brief, channel)} (wrap around if the stage has fewer) and "
        f"never from the others.",
    ]
    if revise:
        parts.append("REVISE ONLY these drafts. Fix every issue listed; keep what already works:\n" + "\n".join(
            f"- {key}: {_example_json(msg)}\n  Issues:\n{issues}" for key, (msg, issues) in revise.items()))
    if request:
        parts.append(f"EDITOR REQUEST (applies to every message you write now): {request}")
    parts.append('Return JSON {"messages": [{"stage_key", "header_th", "body_th", "header_en", "body_en"}]} with '
                 f"exactly the stage keys {', '.join(stage_keys)}.")
    return "\n\n".join(parts)


@dataclass(frozen=True)
class CreativeSlot:
    message_id: str
    channel: Channel
    variant: int
    concept: str
    hero: HeroKind
    audience_variant: str


def creative_set_prompt(brief: CampaignBrief, stage: Stage, slots: Sequence[CreativeSlot],
                        revise: dict[int, str] | None = None, taken: Sequence[str] = ()) -> str:
    channel = slots[0].channel
    rows = []
    for s in slots:
        direction, examples = CONCEPT_HEADLINES.get(s.concept, ("play off the scene", ()))
        if s.concept == "final_day_magnifier" and sends_on_last_day(brief, stage):
            examples = (LAST_DAY_HEADLINE,)
        th_hero, en_hero = (hero_spec(brief, stage, s.hero, lang) for lang in ("th", "en"))
        scene = CONCEPTS[s.concept].scene if s.concept in CONCEPTS else s.concept
        rows.append(
            f"- V{s.variant}: concept {s.concept}: {scene}\n  Headline direction: {direction}; in the spirit of "
            + ("; ".join(f"TH {th!r} / EN {en!r}" for th, en in examples) or "the scene")
            + f".\n  Hero (fixed): TH {th_hero}, EN {en_hero}. {_price_rule(brief, stage, s.hero)}"
            + (f"\n  {audience_brief(s.audience_variant)}" if s.audience_variant != "core" else "")
        )
    strategy = strategy_for(stage)
    parts = [
        f"Stage strategy: lead with {strategy.lead}. {strategy.angle}"
        + ("" if strategy.key != "final_call" or sends_on_last_day(brief, stage)
           else " Sent before the last day: no 'final day' / 'today only' / 'วันสุดท้าย' wording."),
        f"Write the on-image copy for the {channel} creatives of stage {stage.key} ({stage.tone}): "
        f"{len(slots)} variants, each in THAI and ENGLISH. The headline comes from the variant's concept, so variants "
        "never share a headline. Other fields carry what the hero does not.\n" + "\n".join(rows),
        "CTA: " + (f"'กด {brief.offer.ussd}' / 'Dial {brief.offer.ussd}'." if channel == "MMS" and brief.offer.ussd
                   else "'กดเลย' / 'TAP NOW'."),
    ]
    if taken:
        parts.append("Headlines other creatives in this plan already use; never reuse one, in either language:\n"
                     + "\n".join(f"- {h}" for h in taken))
    if revise:
        parts.append("REVISE ONLY these variants; fix every issue:\n" + "\n".join(f"- V{v}:\n{i}" for v, i in revise.items()))
    parts.append('Return JSON {"variants": [{"variant", "th": {fields}, "en": {fields}}]}, fields: headline, '
                 "subheadline, hero_value, hero_unit, badge, price_main, price_sub, benefit_main, benefit_sub, footer, cta.")
    return "\n\n".join(parts)


def _price_rule(brief: CampaignBrief, stage: Stage, hero: HeroKind) -> str:
    if hero == "delta":
        return "price_main: the plan price with VAT (the hero already shows the price difference)."
    if stage.key in delta_stages(brief):
        return "price_main: the price difference (เพิ่มเพียง X บ. / just THB X more); price_sub: the plan price with VAT."
    return "price_main: the plan price with VAT; no current price or price difference."


def audience_brief(audience_variant: str) -> str:
    return (
        f"Audience micro-segment {audience_variant}: adapt the angle and imagery words to it (gamer: low lag and speed; "
        "streamer: smooth series; new_joiner: easy start, no SIM change); facts stay exactly as in the fact sheet."
    )


def judge_prompt(brief: CampaignBrief, messages: Sequence[MessageCopy]) -> str:
    stages = {s.key: s for s in brief.stages}
    rows = [
        json.dumps({"message_id": m.message_id, "channel": m.channel, "stage": m.stage_key, "tone": m.tone,
                    "objective": stages[m.stage_key].objective if m.stage_key in stages else "",
                    "cta_strength": stages[m.stage_key].cta_strength if m.stage_key in stages else "",
                    "header_th": m.header_th, "body_th": m.body_th, "header_en": m.header_en, "body_en": m.body_en},
                   ensure_ascii=False)
        for m in messages
    ]
    return (f"Campaign: {brief.campaign_name}. Segment: {brief.segment_name}.\nMessages:\n" + "\n".join(rows)
            + '\n\nReturn JSON {"verdicts": [{"message_id", "score", "notes"}]} with one verdict per message_id.')
