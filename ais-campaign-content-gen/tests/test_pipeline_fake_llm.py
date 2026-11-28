"""The plan pipeline end to end against a scripted serving endpoint: real prompts, parsing, validator and judge flow."""
import json
import re
import threading
from collections import Counter
from types import SimpleNamespace

import pytest

from campaign_core import llm, pipeline, validator

from campaign_core.guardrails import load_guardrails  # noqa: E402

SEG3 = "postpaid-seg3-399"
CREATIVE = {
    "MMS": {
        "th": {"subheadline": "กดครั้งเดียว ไม่ต้องเปลี่ยนซิม", "hero_value": "20GB", "hero_unit": "5G เต็มสปีด",
               "badge": "รับฟรีเน็ต 3GB", "price_main": "แพ็กเกจ 5G 399 บ./เดือน", "price_sub": "(ไม่รวม VAT)",
               "benefit_main": "ฟรีเน็ตความเร็วสูง 3GB นาน 30 วัน", "benefit_sub": "จากนั้น 1Mbps โทร 100 นาที",
               "footer": "รับสิทธิ์ภายใน 9 ต.ค. 2569", "cta": "กด *788*1061#"},
        "en": {"subheadline": "One dial. No SIM change.", "hero_value": "20GB", "hero_unit": "at 5G max speed",
               "badge": "FREE 3GB inside", "price_main": "5G at THB 399/month", "price_sub": "(excl. VAT)",
               "benefit_main": "3GB of FREE high-speed data", "benefit_sub": "for 30 days, then 1Mbps, 100 mins",
               "footer": "Offer ends 9 Oct 2026", "cta": "Dial *788*1061#"},
    },
    "PNS": {
        "th": {"subheadline": "รับสิทธิ์พิเศษสำหรับคุณ", "hero_value": "3GB", "hero_unit": "30 วัน",
               "badge": "รับฟรีเน็ตความเร็วสูง", "price_main": "แพ็กเกจ 5G 399 บ./เดือน",
               "price_sub": "(ไม่รวม VAT) ไม่ต้องเปลี่ยนซิม", "benefit_main": "เน็ต 5G เต็มสปีด 20GB",
               "benefit_sub": "จากนั้น 1Mbps โทร 100 นาที", "footer": "รับสิทธิ์ภายใน 9 ต.ค. 2569", "cta": "กดเลย"},
        "en": {"subheadline": "A FREE gift to start", "hero_value": "3GB", "hero_unit": "30 days",
               "badge": "FREE high-speed data", "price_main": "5G at THB 399/month",
               "price_sub": "(excl. VAT), no SIM change needed", "benefit_main": "20GB at 5G max speed",
               "benefit_sub": "then 1Mbps, plus 100 mins", "footer": "Offer ends 9 Oct 2026", "cta": "TAP NOW"},
    },
}
FRESH_OPENERS = [("ข่าวดี", "Good news"), ("มาแล้ว", "It is here"), ("ลองเลย", "Try it"), ("สวัสดี", "Hello"),
                 ("อัปเดต", "Update"), ("เตือนความจำ", "Reminder"), ("ฟังทางนี้", "Listen up"), ("ด่วน", "Quick note"),
                 ("ถึงคุณ", "For you"), ("พร้อมยัง", "Ready"), ("ใกล้แล้ว", "Nearly there"), ("ดูนี่", "Look"),
                 ("เยี่ยม", "Great"), ("ไปกัน", "Let us go"), ("สนุกเลย", "Have fun"), ("เร็วเข้า", "Hurry up"),
                 ("อย่ารอ", "Do not wait"), ("เปิดดู", "Take a look"), ("ใช่เลย", "Yes"), ("เริ่มเลย", "Start now"),
                 ("มาสิ", "Come on"), ("ดีจัง", "Nice"), ("รู้ยัง", "Did you know"), ("เลือกเลย", "Pick it")]
WRITE_LINE = re.compile(r"^Wrote (\S+) · (\d+) of (\d+) messages written, (\d+) repaired, (\d+) failed$")


class ScriptedEndpoint:
    """Answers each structured-output call by schema name, the way the serving endpoint would.

    Journeys return the Deloitte golden copy, with SMS-S1 broken on its first draft. Creative sets reuse one headline
    until the prompt lists the plan's taken headlines. The judge scores PNS-S1 8.0 until it has been polished once.
    """

    def __init__(self, golden):
        self.golden = {m.message_id: m for b, m in golden if b == SEG3}
        self.calls = Counter()
        self.taken_prompts: list[str] = []
        self.fresh_headlines: list[str] = []
        self.lock = threading.Lock()
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kw):
        schema = kw["response_format"]["json_schema"]["name"]
        prompt = kw["messages"][-1]["content"]
        with self.lock:
            self.calls[schema] += 1
            body = getattr(self, schema)(prompt)
        usage = SimpleNamespace(model_dump=lambda: {"prompt_tokens": 1000, "completion_tokens": 100})
        choice = SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=json.dumps(body, ensure_ascii=False)))
        return SimpleNamespace(usage=usage, choices=[choice])

    def JourneyDraft(self, prompt):
        channel = re.search(r"Write the (\w+) journey", prompt).group(1)
        keys = re.search(r"exactly the stage keys ([^.]+)\.", prompt).group(1).split(", ")
        out = []
        for key in keys:
            g = self.golden[f"{channel}-{key}"]
            body_en = g.body_en
            if g.message_id == "SMS-S1" and not self.calls["sms_s1"]:
                self.calls["sms_s1"] += 1
                body_en = ""
            header_th, body_th, header_en = g.header_th, g.body_th, g.header_en
            if "REVISE ONLY" in prompt and f"- {key}:" in prompt and "[J " in prompt + "[P]":
                n = self.calls[f"polish {channel}-{key}"] = self.calls[f"polish {channel}-{key}"] + 1
                th, en = FRESH_OPENERS[(sorted(self.golden).index(g.message_id) + 12 * (n - 1)) % len(FRESH_OPENERS)]
                body_th, body_en = f"{th}! {body_th}", f"{en}! {body_en}"
                header_th, header_en = (header_th and f"{th} {header_th}"), (header_en and f"{en} {header_en}")
            out.append({"stage_key": key, "header_th": header_th, "body_th": body_th,
                        "header_en": header_en, "body_en": body_en})
        return {"messages": out}

    def CreativeSetDraft(self, prompt):
        channel = "MMS" if "for the MMS creatives" in prompt else "PNS"
        fresh = "already use; never reuse one" in prompt
        if fresh:
            self.taken_prompts.append(prompt)
        variants = []
        for v in sorted({int(n) for n in re.findall(r"^- V(\d+):", prompt, re.M)}):
            if fresh:
                th, en = FRESH_OPENERS[len(self.fresh_headlines) % len(FRESH_OPENERS)]
                th, en = f"{th} {channel}", f"{en} {channel}"
                self.fresh_headlines.append(en)
            else:
                th, en = "5G พร้อมแล้ว", "5G is ready"
            variants.append({"variant": v, "th": {"language": "th", "headline": th, **CREATIVE[channel]["th"]},
                             "en": {"language": "en", "headline": en, **CREATIVE[channel]["en"]}})
        return {"variants": variants}

    def Verdicts(self, prompt):
        ids = re.findall(r'"message_id": "([^"]+)"', prompt)
        polished = self.calls["polish PNS-S1"] > 0
        return {"verdicts": [{"message_id": i, "notes": "ok",
                              "score": 8.0 if i == "PNS-S1" and not polished else 9.5} for i in ids]}


@pytest.fixture()
def endpoint(monkeypatch, golden):
    fake = ScriptedEndpoint(golden)
    monkeypatch.setattr(llm, "get_client", lambda: fake)
    return fake


def test_progress_reports_each_message_then_each_phase(endpoint, briefs):
    lines: list[str] = []
    no_sms_length = load_guardrails().model_copy(update={"sms_length": {}})
    plan = pipeline.generate_comm_plan(briefs[SEG3], variants_per_message=1, progress=lines.append,
                                       guardrails=no_sms_length)

    total = sum(len(s.channels) for s in briefs[SEG3].stages)
    writes = [WRITE_LINE.match(line) for line in lines if line.startswith("Wrote ")]
    assert all(writes), [line for line in lines if line.startswith("Wrote ")]
    assert [int(m.group(2)) for m in writes] == list(range(1, total + 1))
    assert {m.group(3) for m in writes} == {str(total)}
    assert sorted(m.group(1) for m in writes) == sorted(m.message_id for m in plan.messages)
    failed = sorted(m for m, r in plan.reports.items() if m in {x.message_id for x in plan.messages} and not r.passed)
    assert failed == ["MMS-S2", "MMS-S3", "PNS-S3"], "the three Deloitte defects survive every repair"
    assert writes[-1].group(4, 5) == ("1", "3"), "SMS-S1 passed on repair; three messages stayed failed"

    phases = [line for line in lines if not line.startswith("Wrote ")]
    assert phases[0].startswith("Writing 3 channel journeys")
    assert phases[1:4] == ["Writing creative copy", "Judging the plan", "Polishing 6 messages"]
    assert all(re.fullmatch(r"Polishing \d+ messages", p) for p in phases[4:]) and len(phases) <= 5
    assert lines.index("Writing creative copy") > max(lines.index(m.group(0)) for m in writes)


def test_polish_keeps_a_higher_scoring_rewrite_and_stops_at_the_bar(endpoint, briefs):
    plan = pipeline.generate_comm_plan(briefs[SEG3], variants_per_message=1)

    assert endpoint.calls["polish PNS-S1"] == 1, "one round lifts PNS-S1 over 9.0, so no second round"
    assert plan.reports["PNS-S1"].judge_score == 9.5
    assert min(plan.reports[m.message_id].judge_score for m in plan.messages) == 9.5
    assert plan.usage.calls == sum(v for k, v in endpoint.calls.items() if k[0].isupper())
    assert plan.usage.prompt_tokens == 1000 * plan.usage.calls


def test_polish_gives_up_after_two_rounds(endpoint, briefs, monkeypatch):
    monkeypatch.setattr(endpoint, "Verdicts", lambda prompt: {"verdicts": [
        {"message_id": i, "notes": "flat", "score": 8.0 if i == "PNS-S1" else 9.5}
        for i in re.findall(r'"message_id": "([^"]+)"', prompt)]})
    plan = pipeline.generate_comm_plan(briefs[SEG3], variants_per_message=1)

    assert endpoint.calls["polish PNS-S1"] == 2
    assert plan.reports["PNS-S1"].judge_score == 8.0, "an equal-scoring rewrite is not kept"


def test_no_two_creatives_share_a_headline(endpoint, briefs):
    plan = pipeline.generate_comm_plan(briefs[SEG3], variants_per_message=2, with_judge=False)

    headlines = [cc.headline for c in plan.creatives for cc in (c.copy_th, c.copy_en)]
    assert len(headlines) == len(set(headlines)), Counter(headlines).most_common(3)
    assert endpoint.taken_prompts and all("5G is ready" in p for p in endpoint.taken_prompts), \
        "rewrites are told which headlines the plan already uses"
    assert not [i for i in plan.reports["PLAN"].issues if i.rule == "P" and i.field == "headline"]
    assert all(plan.reports[c.creative_id].passed for c in plan.creatives), [
        i.message for c in plan.creatives for i in plan.reports[c.creative_id].issues if i.severity == "error"][:3]
    assert sum(1 for c in plan.creatives if c.copy_en.headline == "5G is ready") == 1


def test_plan_check_flags_a_repeated_headline(briefs):
    from test_export import make_plan

    plan = make_plan(briefs[SEG3])
    issues = validator.validate_plan(briefs[SEG3], plan.messages, plan.creatives)
    repeats = [i for i in issues if i.rule == "P" and i.field == "headline"]
    assert len(repeats) == len(plan.creatives) - 1 and all(i.severity == "error" for i in repeats)
