from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel

from .llm import JUDGE_MODEL, UsageTally, chat_json
from .models import CampaignBrief, Issue, MessageCopy, ValidationReport
from .prompts import JUDGE_SYSTEM, judge_prompt

PASS_SCORE = 6.0


class Verdict(BaseModel):
    message_id: str
    score: float
    notes: str


class Verdicts(BaseModel):
    verdicts: list[Verdict]


def judge_messages(brief: CampaignBrief, messages: Sequence[MessageCopy], *, model: str = JUDGE_MODEL,
                   tally: UsageTally | None = None) -> dict[str, tuple[float, str]]:
    """One call scores every message; ids the judge skipped are absent from the result."""
    wanted = {m.message_id for m in messages}
    out = chat_json(model, JUDGE_SYSTEM, judge_prompt(brief, messages), Verdicts, tally=tally)
    return {v.message_id: (max(0.0, min(10.0, v.score)), v.notes.strip()) for v in out.verdicts if v.message_id in wanted}


def judge_message(brief: CampaignBrief, msg: MessageCopy, *, model: str = JUDGE_MODEL) -> tuple[float, str]:
    verdicts = judge_messages(brief, [msg], model=model)
    if msg.message_id not in verdicts:
        raise RuntimeError(f"judge returned no verdict for {msg.message_id}")
    return verdicts[msg.message_id]


def with_judgement(report: ValidationReport, score: float, notes: str) -> ValidationReport:
    """Attach a judge verdict. It can add a warning but never changes `passed`."""
    issues = list(report.issues)
    if score < PASS_SCORE:
        issues.append(Issue(severity="warning", rule="J", message=f"Judge score {score:.1f}/10: {notes}"))
    return report.model_copy(update={"issues": issues, "judge_score": score, "judge_notes": notes})
