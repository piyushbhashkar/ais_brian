"""The domain model: version and run state machines, the inheritance rule, and who may approve or release."""
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from campaign_core import domain  # noqa: E402
from campaign_core.domain import (  # noqa: E402
    Approval, CreativeQAState, FactSnapshot, Human, IllegalTransition, NotPermitted, Run, Schedule, SegmentBinding,
    Service, TemplateVersion, decide_release, human_release, move_run, move_version)
from campaign_core.models import CreativeQA, QALanguage  # noqa: E402
from campaign_core.slots import body_from_plan, evidence_from_plan, slot_text  # noqa: E402
from test_export import make_plan  # noqa: E402

AT = datetime(2026, 11, 20, tzinfo=timezone.utc)
PERSON, AGENT = Human("reviewer@ais.co.th"), Service("mcp-agent")


def test_version_state_machine():
    assert move_version("draft", "in_review", AGENT) == "in_review", "an author, person or agent, submits"
    assert move_version("in_review", "approved", PERSON) == "approved"
    assert move_version("in_review", "draft", PERSON) == "draft"
    assert move_version("approved", "retired", Service("release-rule")) == "retired"
    with pytest.raises(NotPermitted):
        move_version("in_review", "approved", AGENT)
    with pytest.raises(NotPermitted):
        move_version("in_review", "draft", AGENT)
    for current, target in (("draft", "approved"), ("approved", "draft"), ("retired", "approved"), ("approved", "in_review")):
        with pytest.raises(IllegalTransition):
            move_version(current, target, PERSON)


def test_run_state_machine():
    rule = Service("release-rule")
    state = "queued"
    for target in ("generating", "rendering", "checking", "held"):
        state = move_run(state, target, rule)
    assert move_run("held", "released", PERSON) == "released"
    with pytest.raises(NotPermitted):
        move_run("held", "released", rule)
    assert move_run("checking", "released", rule) == "released"
    assert move_run("generating", "failed", rule) == "failed"
    assert move_run("failed", "queued", PERSON) == "queued", "failed re-queues with the same run_key"
    with pytest.raises(NotPermitted):
        move_run("queued", "generating", PERSON)
    for current, target in (("released", "held"), ("queued", "released"), ("held", "checking"), ("released", "failed")):
        with pytest.raises(IllegalTransition):
            move_run(current, target, rule)


def test_run_key_is_stable_and_changes_with_each_input():
    base = ("bind-1", 1, "f" * 64, "2026-12-01")
    assert domain.run_key(*base) == domain.run_key(*base)
    variants = {domain.run_key(*base[:i], x, *base[i + 1:]) for i, x in enumerate(("bind-2", 2, "e" * 64, "2026-12-08"))}
    assert len(variants) == 4 and domain.run_key(*base) not in variants


def test_slots_replace_offer_values_only(briefs):
    facts = FactSnapshot.from_offer(briefs["postpaid-seg3-399"].offer)
    text = "5G at THB 399/month (excl. VAT), was THB 299. Just THB 100 more, 20GB. Dial *788*1061# by 9 Oct 2026."
    assert slot_text(text, facts) == ("5G at THB {price}/month (excl. VAT), was THB {current_price}. Just THB "
                                      "{price_delta} more, 20GB. Dial {ussd} by {end_date}.")
    assert slot_text("เพียง 399 บ./เดือน สิ้นสุด 9 ต.ค. 2569", facts) == "เพียง {price} บ./เดือน สิ้นสุด {end_date}"


# ---- the inheritance rule ------------------------------------------------------------------------------------------

BRIEF = "postpaid-seg3-399"


def checked(languages=("th",)):
    return CreativeQA(verdict="checked", checked_at=AT, errors=0, warnings=0,
                      languages={lang: QALanguage(verdict="checked", errors=0, warnings=0) for lang in languages})


@pytest.fixture()
def case(briefs):
    """An approved v1 frozen from a plan whose creatives all passed Brand QA, a binding with members, and a run
    whose plan is that same copy with a new price. Each test changes one thing."""
    brief = briefs[BRIEF]
    facts = FactSnapshot.from_offer(brief.offer)
    plan = make_plan(brief)
    plan = plan.model_copy(update={"creatives": [c.model_copy(update={"qa": checked()}) for c in plan.creatives]})
    version = TemplateVersion(template_id="tpl", version=1, state="approved", body=body_from_plan(plan, facts),
                              languages=["th", "en", "both"], reference_facts=facts, created_by="author", created_at=AT)
    approval = Approval(template_id="tpl", version=1, actor=PERSON.email, approved_languages=["th", "en", "both"],
                        created_at=AT)
    binding = SegmentBinding(binding_id="b", template_id="tpl", segment_code="PO-SEG003", language_mode="th",
                             schedule=Schedule(kind="weekly", start_date=date(2026, 12, 1), weekday=0),
                             created_by="author", created_at=AT)

    class Case:
        pass

    c = Case()
    c.brief, c.plan, c.facts, c.version, c.approval, c.binding = brief, plan, facts, version, approval, binding
    c.run_facts = facts.model_copy(update={"price": 389.0})
    c.members = 300
    c.errors, c.plan_errors = {}, []
    c.ever = True

    def decide(auto_release=True, **kw):
        evidence = evidence_from_plan(kw.get("plan", c.plan), kw.get("facts", c.run_facts), check_errors=c.errors,
                                      plan_errors=c.plan_errors, segment_members=c.members)
        return decide_release(version=kw.get("version", c.version), approval=kw.get("approval", c.approval),
                              template_ever_approved=c.ever, binding=kw.get("binding", c.binding), evidence=evidence,
                              auto_release=auto_release)

    c.decide = decide
    return c


def codes(decision):
    return sorted({r.code for r in decision.reasons})


def priced(plan, price: float):
    """The plan's copy with its price written out, so two prices give the same copy apart from the slot value."""
    return plan.model_copy(update={"messages": [m.model_copy(update={"body_en": f"{m.body_en} THB {price:g}"})
                                                for m in plan.messages]})


def test_a_new_price_rerun_of_an_approved_version_releases(case):
    case.version = case.version.model_copy(update={"body": body_from_plan(priced(case.plan, 399), case.facts)})
    decision = case.decide(plan=priced(case.plan, 389))
    assert (decision.outcome, decision.reasons) == ("release", [])
    assert decision.label == f"inherits approval from v1 by {PERSON.email} at {AT.isoformat()}"


def test_with_auto_release_off_a_passing_run_waits_for_a_click_with_the_approval_prefilled(case):
    decision = case.decide(auto_release=False)
    assert decision.outcome == "hold" and codes(decision) == ["auto_release_off"]
    assert decision.inherits.version == 1 and decision.inherits.approved_by == PERSON.email
    assert not decision.needs_override_reason, "confirming the inherited approval needs no reason"


def test_first_version_of_a_template_needs_a_person(case):
    case.ever = False
    decision = case.decide(version=case.version.model_copy(update={"state": "in_review"}), approval=None)
    assert decision.outcome == "hold" and "first_version" in codes(decision) and decision.inherits is None


def test_an_unapproved_later_version_needs_a_person(case):
    decision = case.decide(version=case.version.model_copy(update={"state": "draft", "version": 2}), approval=None)
    assert "version_not_approved" in codes(decision)


@pytest.mark.parametrize("change", ["text", "layout", "image", "tone"])
def test_any_non_slot_change_needs_a_person(case, change):
    plan = case.plan
    if change == "text":
        plan = plan.model_copy(update={"messages": [plan.messages[0].model_copy(update={"body_en": "New headline copy"}),
                                                    *plan.messages[1:]]})
    elif change == "tone":
        plan = plan.model_copy(update={"messages": [plan.messages[0].model_copy(update={"tone": "urgent"}),
                                                    *plan.messages[1:]]})
    else:
        update = {"theme": "neon"} if change == "layout" else {"background_path": "/Volumes/x/new-scene.png"}
        plan = plan.model_copy(update={"creatives": [plan.creatives[0].model_copy(update=update), *plan.creatives[1:]]})
    decision = case.decide(plan=plan)
    assert decision.outcome == "hold" and codes(decision) == ["body_changed"]


def test_an_edited_headline_is_held(case):
    creative = case.plan.creatives[0]
    edited = creative.model_copy(update={"copy_th": creative.copy_th.model_copy(update={"headline": "หัวข้อใหม่"})})
    decision = case.decide(plan=case.plan.model_copy(update={"creatives": [edited, *case.plan.creatives[1:]]}))
    assert codes(decision) == ["body_changed"] and decision.reasons[0].item.startswith("creative:")


def test_a_dropped_or_added_message_needs_a_person(case):
    assert codes(case.decide(plan=case.plan.model_copy(update={"messages": case.plan.messages[1:]}))) == ["body_changed"]


def test_a_new_language_mode_needs_a_person(case):
    case.approval = case.approval.model_copy(update={"approved_languages": ["th"]})
    decision = case.decide(binding=case.binding.model_copy(update={"language_mode": "en"}))
    assert codes(decision) == ["new_language_mode"]


def test_a_new_slot_needs_a_person(case):
    plan = case.plan.model_copy(update={"messages": [
        case.plan.messages[0].model_copy(update={"body_en": case.plan.messages[0].body_en + " Dial *788*1061#"}),
        *case.plan.messages[1:]]})
    decision = case.decide(plan=plan)
    assert codes(decision) == ["new_slot"] and "ussd" in decision.reasons[0].message


def test_a_price_that_flips_from_increase_to_discount_needs_a_person(case):
    assert case.facts.price_direction == "increase"
    decision = case.decide(facts=case.facts.model_copy(update={"price": 249.0}))
    assert codes(decision) == ["price_flip"]


@pytest.mark.parametrize("failure,expected", [
    ("check", "check_failed"), ("plan_check", "check_failed"), ("qa_missing", "brand_qa_missing"),
    ("qa_issues", "brand_qa_failed"), ("empty_segment", "segment_empty"), ("unknown_segment", "segment_empty"),
])
def test_any_failed_check_needs_a_person_and_releasing_it_is_an_override_with_a_reason(case, failure, expected):
    plan = case.plan
    if failure == "check":
        case.errors = {plan.messages[0].message_id: ["R5"]}
    elif failure == "plan_check":
        case.plan_errors = ["R4"]
    elif failure in ("qa_missing", "qa_issues"):
        qa = None if failure == "qa_missing" else CreativeQA(
            verdict="issues", checked_at=AT, errors=1, warnings=0,
            languages={"th": QALanguage(verdict="issues", errors=1, warnings=0)})
        plan = plan.model_copy(update={"creatives": [plan.creatives[0].model_copy(update={"qa": qa}), *plan.creatives[1:]]})
    else:
        case.members = 0 if failure == "empty_segment" else None
    decision = case.decide(plan=plan)
    assert decision.outcome == "hold" and codes(decision) == [expected] and decision.inherits is None
    run = Run(run_key="k", binding_id="b", template_id="tpl", version=1, fact_hash="f", facts=case.run_facts,
              scheduled_for="2026-12-01", state="held", decision=decision, created_at=AT)
    with pytest.raises(ValueError, match="override"):
        human_release(run, PERSON, None, AT)
    released = human_release(run, PERSON, "Legal checked the VAT line by hand", AT)
    assert (released.state, released.released_by, released.release_reason) == (
        "released", PERSON.email, "Legal checked the VAT line by hand")


def test_every_failed_condition_is_listed_not_only_the_first(case):
    case.members, case.plan_errors = 0, ["R4"]
    decision = case.decide(facts=case.facts.model_copy(update={"price": 249.0}),
                           binding=case.binding.model_copy(update={"language_mode": "both"}),
                           approval=case.approval.model_copy(update={"approved_languages": ["th"]}))
    assert codes(decision) == ["check_failed", "new_language_mode", "price_flip", "segment_empty"]


def test_brand_qa_is_required_for_every_language_the_binding_sends(case):
    plan = case.plan
    both = plan.creatives[0].model_copy(update={"copy_en": plan.creatives[0].copy_th.model_copy(update={"language": "en"})})
    version = case.version.model_copy(update={"body": body_from_plan(
        plan.model_copy(update={"creatives": [both, *plan.creatives[1:]]}), case.facts)})
    decision = case.decide(plan=plan.model_copy(update={"creatives": [both, *plan.creatives[1:]]}), version=version,
                           binding=case.binding.model_copy(update={"language_mode": "both"}))
    assert codes(decision) == ["brand_qa_missing"] and "for en" in decision.reasons[0].message


def test_no_agent_may_approve_or_release(case):
    in_review = case.version.model_copy(update={"state": "in_review"})
    with pytest.raises(NotPermitted):
        domain.approve(in_review, AGENT, ["th"], None, AT)
    run = Run(run_key="k", binding_id="b", template_id="tpl", version=1, fact_hash="f", facts=case.run_facts,
              scheduled_for="2026-12-01", state="held", decision=case.decide(auto_release=False), created_at=AT)
    with pytest.raises(NotPermitted):
        human_release(run, AGENT, None, AT)
    approved, approval = domain.approve(in_review, PERSON, ["th"], "ok", AT)
    assert (approved.state, approval.actor, approval.approved_languages) == ("approved", PERSON.email, ["th"])
    with pytest.raises(ValueError):
        domain.approve(in_review.model_copy(update={"languages": ["th"]}), PERSON, ["en"], None, AT)
