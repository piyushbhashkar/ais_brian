from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, Field, PrivateAttr

Language = Literal["th", "en"]
CreativeLanguage = Literal["th", "en", "bilingual"]
Channel = Literal["SMS", "MMS", "PNS"]
VatMode = Literal["incl", "excl"]
ProductLine = Literal["prepaid", "postpaid"]
CtaStrength = Literal["soft", "medium", "urgent", "final"]
Template = Literal["hero_stat", "lifestyle", "gift_card", "phone_hero"]
Theme = Literal["sky", "urban", "lush", "neon", "cyber", "pastel", "studio"]
Severity = Literal["error", "warning", "info"]

CampaignStatus = Literal["imported", "needs_facts", "ready", "in_review", "approved", "exported"]
STATUS_LABELS: dict[str, str] = {
    "imported": "Imported", "needs_facts": "Needs facts", "ready": "Ready to compose",
    "in_review": "In review", "approved": "Approved", "exported": "Exported",
}
LEGACY_STATUS: dict[str, str] = {"draft": "needs_facts", "ready": "ready", "generated": "in_review"}
# Allowed moves, enforced by POST /api/campaigns/{brief_id}/status. Who makes each move: docs/LIFECYCLE.md.
LIFECYCLE_TRANSITIONS: dict[str, frozenset[str]] = {
    "imported": frozenset({"needs_facts", "ready"}),
    "needs_facts": frozenset({"ready"}),
    "ready": frozenset({"needs_facts", "in_review"}),
    "in_review": frozenset({"approved", "needs_facts", "ready"}),
    "approved": frozenset({"exported", "in_review"}),
    "exported": frozenset({"in_review"}),
}


def can_transition(current: str, target: str) -> bool:
    return target in LIFECYCLE_TRANSITIONS.get(normalize_status(current), frozenset())


def normalize_status(value: object) -> object:
    """Briefs stored before v2 carry draft/ready/generated; read them as the v2 state they mean."""
    return LEGACY_STATUS.get(value, value) if isinstance(value, str) else value


class DataTier(BaseModel):
    amount_gb: float | None = Field(description="None means unlimited")
    speed: str


class Voice(BaseModel):
    all_networks_min: int | None = None
    per_call_cap_min: int | None = None
    onnet_free_24h: bool = False
    onnet_per_call_cap_min: int | None = None
    excess_rate_thb_per_min: float | None = None


class Freebie(BaseModel):
    kind: Literal["data", "content"]
    name_en: str
    name_th: str
    data_gb: float | None = None
    validity_days: int | None = None
    validity_hours: int | None = None
    free_months: int | None = None
    price_after_thb: float | None = None


class Offer(BaseModel):
    offer_id: str
    plan_code: str
    plan_name_en: str
    plan_name_th: str
    product_line: ProductLine
    current_price_thb: float | None
    target_price_thb: float
    vat_mode: VatMode
    data_tiers: list[DataTier]
    voice: Voice
    freebies: list[Freebie]
    activation_next_billing_cycle: bool
    ussd: str | None
    action_link: str | None
    offer_end_date: date
    no_sim_change: bool = True

    @property
    def price_delta_thb(self) -> float | None:
        if self.current_price_thb is None:
            return None
        return self.target_price_thb - self.current_price_thb


class Stage(BaseModel):
    key: str
    send_offset: str
    tone: str
    objective: str
    cta_strength: CtaStrength
    channels: list[Channel]


class CatalogSource(BaseModel):
    """Where an imported brief came from: one offer x segment row of the product catalog."""
    offer_code: str
    segment_code: str
    granularity: Literal["micro", "broad"] | None = None
    segment_size: int | None = None
    priority: int | None = None
    source_file: str | None = None
    missing_facts: list[str] = Field(default_factory=list, description="Fact keys the row left blank; filled with a placeholder")


class CampaignBrief(BaseModel):
    brief_id: str
    campaign_name: str
    segment_name: str
    segment_description: str
    launch_date: date
    offer: Offer
    stages: list[Stage]
    creative_languages: list[CreativeLanguage] = ["th", "en"]
    brand_notes: str = ""
    status: Annotated[CampaignStatus, BeforeValidator(normalize_status)] = "ready"
    catalog: CatalogSource | None = None
    # Set by a versioned store (LakebaseStore) on read and after each save; never serialized. A save that carries it
    # is rejected when the row changed since, instead of overwriting the other writer.
    _row_version: int | None = PrivateAttr(default=None)


class MessageCopy(BaseModel):
    message_id: str
    channel: Channel
    stage_key: str
    send_offset: str
    tone: str
    header_th: str | None
    body_th: str
    header_en: str | None
    body_en: str


class CreativeCopy(BaseModel):
    language: Language
    headline: str
    subheadline: str
    hero_value: str
    hero_unit: str
    badge: str
    price_main: str
    price_sub: str
    benefit_main: str
    benefit_sub: str
    footer: str
    cta: str


class Creative(BaseModel):
    creative_id: str
    brief_id: str
    message_id: str
    channel: Literal["MMS", "PNS"]
    variant: int
    template: Template
    theme: Theme
    copy_th: CreativeCopy | None
    copy_en: CreativeCopy | None
    background_path: str | None
    scene_prompt: str
    file_stem: str
    concept: str = ""
    audience_variant: str = "core"
    # Brand QA verdict saved after a read-back finishes (PUT /api/creatives/{id}/qa). Server state: a save from the
    # browser cannot set it, and an edit to the copy or the scene clears it. None until a check has run.
    qa: "CreativeQA | None" = None
    _row_version: int | None = PrivateAttr(default=None)


class Issue(BaseModel):
    severity: Severity
    rule: str
    message: str
    field: str | None = None
    language: Language | None = None


class Judgement(BaseModel):
    """A judge verdict and the exact copy it scored (headers and bodies, TH then EN)."""
    text: str
    score: float
    notes: str | None = None


class ValidationReport(BaseModel):
    passed: bool
    issues: list[Issue]
    judge_score: float | None = None
    judge_notes: str | None = None
    judged: Judgement | None = None  # last verdict, kept across hand edits; judge_score is set only when it matches


class CreativeQAFinding(BaseModel):
    file_name: str
    language: Language | None
    extracted_text: str
    report: ValidationReport


class StoredQAFinding(CreativeQAFinding):
    """A read-back as the Creatives page keeps it: the finding plus one repair kind per report issue (creative_qa.classify)."""
    repair: list[dict] = Field(default_factory=list)


class QALanguage(BaseModel):
    verdict: Literal["checked", "issues"]
    errors: int
    warnings: int


class CreativeQA(BaseModel):
    """Brand QA verdict for one creative: checked when every read-back passed with no error, issues otherwise.

    findings keep the read-back so Review can still show each failed check after a reload."""
    verdict: Literal["checked", "issues"]
    checked_at: datetime
    errors: int
    warnings: int
    languages: dict[str, QALanguage] = Field(default_factory=dict, description="One entry per read-back language")
    findings: list[StoredQAFinding] = Field(default_factory=list)

    @classmethod
    def from_findings(cls, findings: list[StoredQAFinding], checked_at: datetime) -> "CreativeQA":
        languages: dict[str, QALanguage] = {}
        for f in findings:
            errors = sum(1 for i in f.report.issues if i.severity == "error")
            warnings = sum(1 for i in f.report.issues if i.severity == "warning")
            key = f.language or "unknown"
            prev = languages.get(key)
            failed = errors > 0 or not f.report.passed or (prev is not None and prev.verdict == "issues")
            languages[key] = QALanguage(verdict="issues" if failed else "checked",
                                        errors=(prev.errors if prev else 0) + errors,
                                        warnings=(prev.warnings if prev else 0) + warnings)
        verdict = "issues" if any(v.verdict == "issues" for v in languages.values()) else "checked"
        return cls(verdict=verdict, checked_at=checked_at, errors=sum(v.errors for v in languages.values()),
                   warnings=sum(v.warnings for v in languages.values()), languages=languages, findings=findings)


class Usage(BaseModel):
    calls: int
    prompt_tokens: int
    completion_tokens: int


class CommPlan(BaseModel):
    brief_id: str
    messages: list[MessageCopy]
    reports: dict[str, ValidationReport]
    creatives: list[Creative]
    model: str
    generated_at: datetime
    usage: Usage | None = None
    # Row key -> (row_version, content hash) as a versioned store last read or wrote them. A save writes only rows
    # whose content changed since, each checked against its version, so edits to different messages never conflict.
    # Empty for a freshly generated plan, which replaces the stored one.
    _row_versions: dict[str, tuple[int, str]] = PrivateAttr(default_factory=dict)


Creative.model_rebuild()
