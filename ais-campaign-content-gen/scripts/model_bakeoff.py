"""Model bakeoff: the same briefs and the same scoring for every Databricks-hosted candidate, per role.

    uv run python scripts/model_bakeoff.py copy  --model databricks-claude-opus-5-5 --brief postpaid-seg3-399
    uv run python scripts/model_bakeoff.py judge --pass 1
    uv run python scripts/model_bakeoff.py thai --pass 1
    uv run python scripts/model_bakeoff.py vision --model databricks-gemini-3-8-flash
    uv run python scripts/model_bakeoff.py image --runs 3
    uv run python scripts/model_bakeoff.py report

Results land in $BAKEOFF_DIR (default /tmp/ais_bakeoff). Run with STORAGE=local and DATABRICKS_CONFIG_PROFILE set.
Copy runs use with_judge=False, so they measure the copywriter (journeys, creatives, deterministic repairs) without the
judge-driven polish loop; the judge panel then scores the final messages.
"""
from __future__ import annotations

import argparse
import contextvars
import json
import os
import statistics
import sys
import time
from pathlib import Path

OUT = Path(os.environ.get("BAKEOFF_DIR", "/tmp/ais_bakeoff"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("MLFLOW_TRACKING_URI", f"sqlite:///{OUT}/mlflow.db")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from campaign_core import llm, pipeline, validator
from campaign_core.judge import judge_messages
from campaign_core.models import CampaignBrief, CommPlan, MessageCopy
from pydantic import BaseModel

CANDIDATES = [
    "databricks-claude-opus-5-5",
    "databricks-claude-sonnet-5-5",
    "databricks-gpt-6-1-sol",
    "databricks-gemini-4-argon",
    "databricks-qwen35-122b-a10b",
]
JUDGES = ["databricks-gemini-3-8-flash", "databricks-gpt-6-1-sol", "databricks-claude-opus-5-5"]
BRIEFS = ["postpaid-seg3-399", "prepaid-seg1-220"]
VISION_IMAGES = [
    "Postpaid/Images/MMS/MMS_P230820119_5G_MaxSP_399_V2_EN.jpg",
    "Postpaid/Images/MMS/MMS_P230820119_5G_MaxSP_399_V6_TH.jpg",
    "Postpaid/Images/PNS/PNS_P230820119_5G_MaxSP_399_V1_EN.jpg",
    "Postpaid/Images/PNS/PNS_P230820119_5G_MaxSP_399_V1_TH.jpg",
    "Prepaid/Images/MMS/MMS_5G220B5GB15M50GB_V3_EN.jpg",
    "Prepaid/Images/MMS/MMS_5G220B5GB15M50GB_V3_TH.jpg",
    "Prepaid/Images/MMS/MMS_5G220B5GB15M50GB_V5_TH.jpg",
    "Postpaid/Images/PNS/PNS_P230820119_5G_MaxSP_399_V4_EN.jpg",
]
SAMPLES_DIR = Path(os.environ.get("SAMPLES_DIR", "/tmp/ais_inputs/samples/Campaign Assets"))
REPO = Path(__file__).resolve().parents[1]


def family(model: str) -> str:
    name = model.removeprefix("databricks-")
    for fam in ("claude", "gemini", "gemma", "gpt", "qwen", "llama", "glm", "kimi", "grok", "deepseek"):
        if name.startswith(fam) or f"-{fam}" in name:
            return {"gemma": "gemini"}.get(fam, fam)
    return name


def short(model: str) -> str:
    return model.removeprefix("databricks-")


def load_brief(brief_id: str) -> CampaignBrief:
    briefs = json.loads((REPO / "data" / "sample_briefs.json").read_text(encoding="utf-8"))
    return CampaignBrief.model_validate(next(b for b in briefs if b["brief_id"] == brief_id))


def copy_path(model: str, brief_id: str) -> Path:
    return OUT / "copy" / f"{short(model)}__{brief_id}.json"


def _errors(report) -> int:
    return sum(i.severity == "error" for i in report.issues)


# ---- copywriter role -----------------------------------------------------------------------------------------------

_phase = contextvars.ContextVar("phase", default="write")


class _Recorder:
    def __init__(self, brief: CampaignBrief):
        self.brief, self.events = brief, []
        self.tallies: list[llm.UsageTally] = []

    def install(self) -> None:
        rec, brief = self, self.brief
        orig_journey, orig_creative, orig_dedupe = (pipeline.generate_journey, pipeline.generate_creative_set,
                                                     pipeline._dedupe_headlines)

        class Tally(llm.UsageTally):
            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                rec.tallies.append(self)

        def journey(brief_, system, channel, stages, **kw):
            t0 = time.monotonic()
            out = orig_journey(brief_, system, channel, stages, **kw)
            errs = {mid: _errors(validator.validate_message(brief, m)) for mid, m in out.items()}
            rec.events.append({"kind": "journey", "channel": channel, "repair": kw.get("revise") is not None,
                               "phase": _phase.get(), "asked": len(stages), "returned": len(out), "errors": errs,
                               "seconds": round(time.monotonic() - t0, 1)})
            return out

        def creative(brief_, system, stage, slots, **kw):
            t0 = time.monotonic()
            out = orig_creative(brief_, system, stage, slots, **kw)
            langs = pipeline.creative_languages(brief)
            taken = frozenset(kw.get("taken") or ())
            errs = {f"{stage.key}-V{v}": _errors(validator.validate_creative_languages(
                brief, [c.get(lang) for lang in langs], slots[0].channel, taken)) for v, c in out.items()}
            rec.events.append({"kind": "creative", "channel": slots[0].channel, "repair": kw.get("revise") is not None,
                               "phase": _phase.get(), "asked": len(slots), "returned": len(out), "errors": errs,
                               "seconds": round(time.monotonic() - t0, 1)})
            return out

        def dedupe(*a, **k):
            token = _phase.set("dedupe")
            try:
                return orig_dedupe(*a, **k)
            finally:
                _phase.reset(token)

        pipeline.UsageTally = Tally
        pipeline.generate_journey, pipeline.generate_creative_set, pipeline._dedupe_headlines = journey, creative, dedupe


def run_copy(model: str, brief_id: str) -> dict:
    brief = load_brief(brief_id)
    rec = _Recorder(brief)
    rec.install()
    started = time.monotonic()
    result: dict = {"model": model, "brief_id": brief_id, "run_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    try:
        plan = pipeline.generate_comm_plan(brief, model=model, with_judge=False, variants_per_message=1)
    except Exception as e:  # recorded, not raised: a model that cannot do the task is a result
        result.update(ok=False, error=f"{type(e).__name__}: {e}"[:2000], seconds=round(time.monotonic() - started, 1),
                      events=rec.events)
        return result
    seconds = round(time.monotonic() - started, 1)
    tally = rec.tallies[0]
    first = [e for e in rec.events if not e["repair"] and e["phase"] == "write"]
    repairs = [e for e in rec.events if e["repair"] or e["phase"] == "dedupe"]
    final_msg_errors = sum(_errors(plan.reports[m.message_id]) for m in plan.messages)
    final_cre_errors = sum(_errors(plan.reports[c.creative_id]) for c in plan.creatives if c.creative_id in plan.reports)
    expected_msgs = sum(len(s.channels) for s in brief.stages)
    result.update(
        ok=True, seconds=seconds,
        calls=tally.calls, prompt_tokens=tally.prompt, completion_tokens=tally.completion,
        reasoning_tokens=tally.reasoning, cache_read=tally.cache_read,
        first_pass_errors=sum(sum(e["errors"].values()) for e in first),
        first_pass_failing_units=sum(sum(v > 0 for v in e["errors"].values()) for e in first),
        first_pass_units=sum(e["returned"] for e in first),
        first_pass_missing=sum(e["asked"] - e["returned"] for e in first),
        repair_calls=len(repairs),
        final_message_errors=final_msg_errors, final_creative_errors=final_cre_errors,
        final_plan_errors=_errors(plan.reports["PLAN"]),
        messages=len(plan.messages), expected_messages=expected_msgs, creatives=len(plan.creatives),
        final_error_rules=sorted({f"{i.rule}" for r in plan.reports.values() for i in r.issues if i.severity == "error"}),
        events=rec.events, plan=json.loads(plan.model_dump_json()),
    )
    return result


# ---- judge role ----------------------------------------------------------------------------------------------------

def load_copy_runs() -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted((OUT / "copy").glob("*.json"))]


def judge_pass(n: int) -> None:
    runs = [r for r in load_copy_runs() if r.get("ok")]
    jobs = [(r, j) for r in runs for j in JUDGES if family(j) != family(r["model"])]

    def one(job):
        r, j = job
        brief = load_brief(r["brief_id"])
        plan = CommPlan.model_validate(r["plan"])
        t0, tally = time.monotonic(), llm.UsageTally()
        try:
            v = judge_messages(brief, plan.messages, model=j, tally=tally)
            err = None
        except Exception as e:
            v, err = {}, f"{type(e).__name__}: {e}"[:500]
        return {"pass": n, "candidate": r["model"], "brief_id": r["brief_id"], "judge": j,
                "seconds": round(time.monotonic() - t0, 1), "error": err,
                "scores": {mid: s for mid, (s, _) in v.items()}, "notes": {mid: nt for mid, (_, nt) in v.items()},
                "expected": len(plan.messages), "prompt_tokens": tally.prompt, "completion_tokens": tally.completion}

    rows = llm.fan_out(one, jobs, max_workers=8)
    (OUT / "judge").mkdir(exist_ok=True)
    (OUT / "judge" / f"pass{n}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"pass {n}: {len(rows)} judge calls, {sum(1 for r in rows if r['error'])} errors")


# ---- Thai rubric ---------------------------------------------------------------------------------------------------

THAI_SYSTEM = """You are a native-Thai senior copy editor at a Bangkok agency that writes AIS CRM copy (SMS, MMS, push).
Read ONLY the Thai fields. Score each message 0-10 (one decimal) on five native-Thai criteria:
1. natural: reads as if written in Thai first, not translated (no English word order, no calques, no stacked "ของคุณ",
   no noun-heavy phrasing such as "การได้รับ").
2. particles_register: polite, warm broadcast register for a telco brand; particles (เลย นะ กัน สิ ค่ะ/ครับ) used where a
   native writer would and nowhere they jar; no slang AIS would not print.
3. spelling: Thai spelling, tone marks, vowels and spacing are correct; no typos, no mixed-script errors.
4. typography: Thai conventions for numbers, units, prices, dates and abbreviations (บ., ต.ค. 2569, GB, Mbps).
5. word_choice: idiomatic collocations and telco vocabulary a Thai customer uses (เน็ต, สมัคร, กด, โทรฟรี).
overall is your own holistic 0-10 for "would a Thai AIS copy lead send this unchanged": 9+ send as is, 7-8 minor
edits, 5-6 rewrite parts, below 5 rewrite. flagged: each concrete problem as "<exact Thai phrase> -> <better Thai>",
at most 4, empty if none."""


class ThaiScore(BaseModel):
    message_id: str
    natural: float
    particles_register: float
    spelling: float
    typography: float
    word_choice: float
    overall: float
    flagged: list[str]


class ThaiScores(BaseModel):
    scores: list[ThaiScore]


def thai_sample(brief: CampaignBrief) -> list[str]:
    """Three fixed message ids per brief: the first SMS, the first MMS and the last PNS."""
    ids = [f"{c}-{s.key}" for s in brief.stages for c in s.channels]
    first_sms = next(i for i in ids if i.startswith("SMS-"))
    first_mms = next(i for i in ids if i.startswith("MMS-"))
    last_pns = [i for i in ids if i.startswith("PNS-")][-1]
    return [first_sms, first_mms, last_pns]


def thai_pass(n: int) -> None:
    runs = [r for r in load_copy_runs() if r.get("ok")]
    by_cand: dict[str, list[tuple[str, MessageCopy]]] = {}
    for r in runs:
        brief = load_brief(r["brief_id"])
        msgs = {m["message_id"]: MessageCopy.model_validate(m) for m in r["plan"]["messages"]}
        for mid in thai_sample(brief):
            if mid in msgs:
                by_cand.setdefault(r["model"], []).append((f"{r['brief_id']}/{mid}", msgs[mid]))
    jobs = [(c, j) for c in by_cand for j in JUDGES if family(j) != family(c)]

    def one(job):
        c, j = job
        rows = [json.dumps({"message_id": key, "channel": m.channel, "tone": m.tone, "header_th": m.header_th,
                            "body_th": m.body_th}, ensure_ascii=False) for key, m in by_cand[c]]
        user = "Messages:\n" + "\n".join(rows) + '\n\nReturn JSON {"scores": [...]} with one entry per message_id.'
        t0 = time.monotonic()
        try:
            out = llm.chat_json(j, THAI_SYSTEM, user, ThaiScores)
            scores, err = [s.model_dump() for s in out.scores], None
        except Exception as e:
            scores, err = [], f"{type(e).__name__}: {e}"[:500]
        return {"candidate": c, "judge": j, "seconds": round(time.monotonic() - t0, 1), "error": err,
                "expected": len(by_cand[c]), "scores": scores}

    rows = llm.fan_out(one, jobs, max_workers=8)
    (OUT / f"thai{n}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"thai pass {n}: {len(rows)} calls, {sum(1 for r in rows if r['error'])} errors")


# ---- vision QA role ------------------------------------------------------------------------------------------------

# Defects per image, checked by eye against the image in docs/DELOITTE_SAMPLE_QA.md.
VISION_TRUTH = {
    "MMS_P230820119_5G_MaxSP_399_V2_EN.jpg": ["date", "spelling"],
    "MMS_P230820119_5G_MaxSP_399_V6_TH.jpg": ["duration", "date"],
    "PNS_P230820119_5G_MaxSP_399_V1_EN.jpg": ["gb", "minutes", "date"],
    "PNS_P230820119_5G_MaxSP_399_V1_TH.jpg": ["gb", "minutes", "date"],
    "MMS_5G220B5GB15M50GB_V3_EN.jpg": ["vat:70"],
    "MMS_5G220B5GB15M50GB_V3_TH.jpg": ["vat:70", "vat:220"],
    "MMS_5G220B5GB15M50GB_V5_TH.jpg": [],
    "PNS_P230820119_5G_MaxSP_399_V4_EN.jpg": ["duration", "date"],
}


def defect_kind(message: str) -> str:
    import re
    if message.startswith("Date"):
        return "date"
    if message.startswith("Spelling"):
        return "spelling"
    if message.startswith("Duration"):
        return "duration"
    if (m := re.match(r"Price '(?:THB )?([\d,]+)", message)) and "VAT" in message:
        return f"vat:{m.group(1)}"
    if m := re.search(r"Allowed (\w+):", message):
        return m.group(1)
    return "other:" + message[:50]


def vision_score(rows: list[dict]) -> dict:
    from collections import Counter
    tp = fp = fn = 0
    for r in rows:
        truth = Counter(VISION_TRUTH[Path(r["image"]).name])
        found = Counter(defect_kind(i["message"]) for i in r.get("issues", []) if i["severity"] == "error")
        hit = sum((truth & found).values())
        tp, fp, fn = tp + hit, fp + sum(found.values()) - hit, fn + sum(truth.values()) - hit
    return {"tp": tp, "fp": fp, "fn": fn}


def vision_pass(model: str) -> None:
    from campaign_core import creative_qa

    def one(rel: str):
        brief = load_brief("prepaid-seg1-220" if rel.startswith("Prepaid") else "postpaid-seg3-399")
        data = (SAMPLES_DIR / rel).read_bytes()
        t0 = time.monotonic()
        try:
            ex = creative_qa.extract_text(data, model=model)
            lang = creative_qa.language_from_file_name(rel)
            rep = validator.validate_extracted_creative_text(brief, ex["full_text"], lang)
            return {"image": rel, "seconds": round(time.monotonic() - t0, 1), "error": None,
                    "text": ex["full_text"], "issues": [i.model_dump() for i in rep.issues]}
        except Exception as e:
            return {"image": rel, "seconds": round(time.monotonic() - t0, 1), "error": f"{type(e).__name__}: {e}"[:500]}

    rows = llm.fan_out(one, VISION_IMAGES, max_workers=4)
    (OUT / "vision").mkdir(exist_ok=True)
    (OUT / "vision" / f"{short(model)}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"vision {model}: {sum(1 for r in rows if r['error'])} errors, "
          f"{sum(sum(i['severity'] == 'error' for i in r.get('issues', [])) for r in rows)} validator errors")


# ---- image role ----------------------------------------------------------------------------------------------------

def image_pass(runs: int) -> None:
    from campaign_core import image_gen

    prompt = json.loads(Path("/tmp/ais_inputs/gen/f_sky_hero_pro.json").read_text())["prompt"]
    (OUT / "image").mkdir(exist_ok=True)
    rows = []
    for i in range(runs):
        for fast in (False, True):
            t0 = time.monotonic()
            png, meta = image_gen.generate_clean_background(prompt, fast=fast)
            meta.update(run=i, fast=fast, wall=round(time.monotonic() - t0, 1), bytes=len(png))
            (OUT / "image" / f"{'flash' if fast else 'pro'}_{i}.png").write_bytes(png)
            rows.append(meta)
            print(meta)
    (OUT / "image.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")


# ---- report --------------------------------------------------------------------------------------------------------

def _fmt(x, nd=1):
    return "n/a" if x is None else f"{x:.{nd}f}"


def report() -> None:
    runs = load_copy_runs()
    passes = [json.loads(p.read_text()) for p in sorted((OUT / "judge").glob("pass*.json"))]
    print("## copywriter")
    print("| model | brief | ok | s | calls | prompt | completion | reasoning | 1st-pass err | failing units | missing |"
          " repair calls | final err (msg/cre/plan) | msgs |")
    for r in runs:
        if not r.get("ok"):
            print(f"| {short(r['model'])} | {r['brief_id']} | FAIL {r['error'][:120]} |")
            continue
        print(f"| {short(r['model'])} | {r['brief_id']} | ok | {r['seconds']} | {r['calls']} | {r['prompt_tokens']} | "
              f"{r['completion_tokens']} | {r['reasoning_tokens']} | {r['first_pass_errors']} | "
              f"{r['first_pass_failing_units']}/{r['first_pass_units']} | {r['first_pass_missing']} | "
              f"{r['repair_calls']} ({sum(e['phase'] == 'dedupe' for e in r['events'])} dedupe) | "
              f"{r['final_message_errors']}/{r['final_creative_errors']}/{r['final_plan_errors']} | "
              f"{r['messages']}/{r['expected_messages']} | {r['final_error_rules']}")
    if not passes:
        print("no judge passes yet")
        return
    p1 = passes[0]
    cands = sorted({r["candidate"] for r in p1}, key=CANDIDATES.index)
    print(f"\n## judge: mean / min over {len(passes)} passes, per candidate x judge (both briefs pooled; min is the "
          "lowest per-message mean across passes)")
    for c in cands:
        cells = []
        for j in JUDGES:
            per_msg: dict = {}
            for p in passes:
                for r in p:
                    if r["candidate"] == c and r["judge"] == j:
                        for mid, v in r["scores"].items():
                            per_msg.setdefault((r["brief_id"], mid), []).append(v)
            if not per_msg:
                cells.append(f"{short(j)}: excluded")
                continue
            means = [statistics.mean(v) for v in per_msg.values()]
            low = sum(m < 7.0 for m in means)
            cells.append(f"{short(j)}: {statistics.mean(means):.2f} / {min(means):.1f} (n={len(means)}, <7: {low})")
        print(f"| {short(c)} | " + " | ".join(cells))
    print("\n## judge noise: per judge, per-message stdev across passes, and per-candidate mean spread")
    for j in JUDGES:
        per_msg = {}
        for p in passes:
            for r in p:
                if r["judge"] != j:
                    continue
                for mid, s in r["scores"].items():
                    per_msg.setdefault((r["candidate"], r["brief_id"], mid), []).append(s)
        sds = [statistics.pstdev(v) for v in per_msg.values() if len(v) == len(passes)]
        maxdiff = [max(v) - min(v) for v in per_msg.values() if len(v) == len(passes)]
        means = {}
        for p in passes:
            for c in cands:
                s = [v for r in p if r["candidate"] == c and r["judge"] == j for v in r["scores"].values()]
                if s:
                    means.setdefault(c, []).append(statistics.mean(s))
        spread = {short(c): f"{min(v):.2f}-{max(v):.2f}" for c, v in means.items()}
        errs = sum(1 for p in passes for r in p if r["judge"] == j and (r["error"] or len(r["scores"]) < r["expected"]))
        if sds:
            print(f"{short(j)}: msgs={len(sds)} mean sd={statistics.mean(sds):.2f} max range={max(maxdiff):.1f} "
                  f"short-or-failed calls={errs} cand-mean ranges={spread}")
    print("\n## judge agreement (pass 1): per-message Pearson and mean absolute difference")
    import itertools
    for a, b in itertools.combinations(JUDGES, 2):
        pairs = []
        for r in p1:
            if r["judge"] != a:
                continue
            other = next((o for o in p1 if o["judge"] == b and o["candidate"] == r["candidate"]
                          and o["brief_id"] == r["brief_id"]), None)
            if other:
                pairs += [(r["scores"][m], other["scores"][m]) for m in r["scores"] if m in other["scores"]]
        if len(pairs) > 2:
            xs, ys = zip(*pairs)
            corr = statistics.correlation(xs, ys) if statistics.pstdev(xs) and statistics.pstdev(ys) else float("nan")
            mad = statistics.mean(abs(x - y) for x, y in pairs)
            print(f"{short(a)} vs {short(b)}: n={len(pairs)} pearson={corr:.2f} mean |diff|={mad:.2f} "
                  f"mean {statistics.mean(xs):.2f} vs {statistics.mean(ys):.2f}")
        cand_a, cand_b = [], []
        for c in cands:
            sa = [v for r in p1 if r["candidate"] == c and r["judge"] == a for v in r["scores"].values()]
            sb = [v for r in p1 if r["candidate"] == c and r["judge"] == b for v in r["scores"].values()]
            if sa and sb:
                cand_a.append((short(c), round(statistics.mean(sa), 2)))
                cand_b.append((short(c), round(statistics.mean(sb), 2)))
        if cand_a:
            print(f"  shared candidates ranked by {short(a)}: {sorted(cand_a, key=lambda x: -x[1])}")
            print(f"  shared candidates ranked by {short(b)}: {sorted(cand_b, key=lambda x: -x[1])}")
    thai_passes = [json.loads(p.read_text()) for p in sorted(OUT.glob("thai*.json"))]
    if thai_passes:
        keys = ("overall", "natural", "particles_register", "spelling", "typography", "word_choice")
        print(f"\n## thai rubric over {len(thai_passes)} passes: overall mean [range of pass means] then "
              "natural/particles/spelling/typography/word_choice means, min overall, flags per pass")
        for c in CANDIDATES:
            cells = []
            for j in JUDGES:
                if family(j) == family(c):
                    cells.append(f"{short(j)}: excluded")
                    continue
                per = [r["scores"] for p in thai_passes for r in p if r["candidate"] == c and r["judge"] == j and r["scores"]]
                if not per:
                    cells.append(f"{short(j)}: n/a")
                    continue
                pm = [statistics.mean(s["overall"] for s in sc) for sc in per]
                allsc = [s for sc in per for s in sc]
                sub = "/".join(f"{statistics.mean(s[k] for s in allsc):.1f}" for k in keys[1:])
                cells.append(f"{short(j)}: {statistics.mean(pm):.2f} [{min(pm):.2f}-{max(pm):.2f}] {sub} "
                             f"min={min(s['overall'] for s in allsc):.1f} n={len(allsc)} "
                             f"flags/pass={sum(len(s['flagged']) for s in allsc) / len(per):.1f}")
            print(f"| {short(c)} | " + " | ".join(cells))
    vdir = OUT / "vision"
    if vdir.exists():
        print("\n## vision")
        for p in sorted(vdir.glob("*.json")):
            rows = json.loads(p.read_text())
            secs = [r["seconds"] for r in rows]
            print(f"{p.stem}: {vision_score(rows)} failed={sum(1 for r in rows if r['error'])} "
                  f"median s={statistics.median(secs)} "
                  f"max s={max(secs)} total errors={sum(sum(i['severity'] == 'error' for i in r.get('issues', [])) for r in rows)}")
            for r in rows:
                errs = [f"{i['rule']}:{i['message'][:70]}" for i in r.get("issues", []) if i["severity"] == "error"]
                print(f"   {Path(r['image']).name}: {len(errs)} {errs}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("copy")
    c.add_argument("--model", required=True)
    c.add_argument("--brief", required=True)
    j = sub.add_parser("judge")
    j.add_argument("--pass", dest="n", type=int, required=True)
    t = sub.add_parser("thai")
    t.add_argument("--pass", dest="n", type=int, required=True)
    v = sub.add_parser("vision")
    v.add_argument("--model", required=True)
    i = sub.add_parser("image")
    i.add_argument("--runs", type=int, default=3)
    sub.add_parser("report")
    a = ap.parse_args()
    if a.cmd == "copy":
        result = run_copy(a.model, a.brief)
        path = copy_path(a.model, a.brief)
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        print({k: v for k, v in result.items() if k not in ("events", "plan")})
    elif a.cmd == "judge":
        judge_pass(a.n)
    elif a.cmd == "thai":
        thai_pass(a.n)
    elif a.cmd == "vision":
        vision_pass(a.model)
    elif a.cmd == "image":
        image_pass(a.runs)
    else:
        report()


if __name__ == "__main__":
    main()
