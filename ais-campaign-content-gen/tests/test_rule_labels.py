"""Every rule id the backend can put on an issue has a plain-language label in the UI (views/common.js RULES)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "app" / "campaign_core"
EMITTERS = ("validator.py", "pipeline.py", "judge.py", "creative_qa.py")


def emitted_rule_ids() -> set[str]:
    ids = set()
    for name in EMITTERS:
        src = (CORE / name).read_text(encoding="utf-8")
        ids |= set(re.findall(r'rule="([A-Za-z0-9_]+)"', src))
        ids |= set(re.findall(r'_issue\(\s*(?:"(?:error|warning|info)"|severity)\s*,\s*"([A-Za-z0-9_]+)"', src))
        ids |= set(re.findall(r'fact_issues\([^)]*?,\s*"([A-Za-z0-9_]+)"', src))
    return ids


def ui_rule_labels() -> set[str]:
    src = (ROOT / "app" / "static" / "views" / "common.js").read_text(encoding="utf-8")
    body = re.search(r"export const RULES = \{(.*?)\n\};", src, re.S).group(1)
    return set(re.findall(r"^\s*([A-Za-z0-9_]+):", body, re.M))


def test_every_emitted_rule_has_a_ui_label():
    emitted = emitted_rule_ids()
    assert {"R1", "R7", "R13", "F1", "F2", "P", "J", "SMS"} <= emitted, emitted
    assert emitted - ui_rule_labels() == set()
