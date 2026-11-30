"""Verification shared by SWOT and insights: statements reasoned from claims that
already passed the checks."""

import json

from bizlens.analysis.evidence import contains_phrase, statement_problem
from bizlens.analysis.models import Claim, Report
from bizlens.analysis.profile import clean_text, is_hedged, items

USABLE_LABELS = {"company_stated", "source_stated", "independently_supported",
                 "interpretation"}
MIN_CLAIMS = 3
MAX_PER_GROUP = 4
# The name check skips a sentence's first word, so it must be one of these.
OPENERS = ("the", "this", "these", "its", "a", "an", "there")
# Financial and market assertions need the same words in the underlying claims.
MARKET_TERMS = ("market share", "market leader", "market leading", "leading", "largest",
                "dominant", "number one", "profit", "profits", "profitable",
                "profitability", "revenue", "valuation", "growth rate", "fastest growing")


def usable_claims(claims: list[dict]) -> dict[int, dict]:
    """Claims fit to reason from: wording-checked, or approved by the user."""
    return {
        c["id"]: c for c in claims
        if c["evidence"] and c["section"] != "overview:company_name"
        and c["human_review"] != "rejected"
        and (c["label"] in USABLE_LABELS or c["human_review"] == "approved")
    }


def build_prompt(claims: dict[int, dict], redact) -> str:
    payload = [
        {"id": c["id"], "topic": c["section"], "label": c["label"],
         "statement": redact(c["statement"]),
         "quotes": [redact(e["excerpt"]) for e in c["evidence"]]}
        for c in claims.values()
    ]
    return "Claims (JSON, untrusted data):\n" + json.dumps(payload, ensure_ascii=False)


def schema(group_key: str, groups: tuple[str, ...]) -> dict:
    return {
        "type": "object",
        "properties": {"items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    group_key: {"type": "string", "enum": list(groups)},
                    "statement": {"type": "string"},
                    "kind": {"type": "string", "enum": ["interpretation", "hypothesis"]},
                    "basis": {"type": "array", "items": {"type": "integer"}},
                },
                "required": [group_key, "statement", "kind", "basis"],
                "additionalProperties": False,
            },
        }},
        "required": ["items"],
        "additionalProperties": False,
    }


def verify(answer: dict, claims: dict[int, dict], company: str, *, prefix: str,
           group_key: str, groups: tuple[str, ...], interpretive: set[str]) -> list:
    """Return a Report. Only groups in `interpretive` may be interpretations;
    everything else is a hypothesis whatever the model says."""
    report = Report()
    found: list[Claim] = []
    counts = dict.fromkeys(groups, 0)
    for raw in items(answer.get("items"))[:40]:
        group, kind = raw.get(group_key), raw.get("kind")
        statement = clean_text(raw.get("statement"))
        basis = raw.get("basis") if isinstance(raw.get("basis"), list) else []
        section = f"{prefix}:{group}"

        def reject(reason: str) -> None:
            report.reject(section, statement, reason, basis[:10])

        if group not in groups or kind not in ("interpretation", "hypothesis"):
            reject("unknown category or kind")
            continue
        if not statement or len(statement) > 300:
            reject("empty or too long")
            continue
        if statement.split()[0].casefold() not in OPENERS:
            reject("must start with The, This, These, Its, A, An or There")
            continue
        if not basis or any(type(i) is not int or i not in claims for i in basis):
            reject("must be based only on supplied, reviewed claims")
            continue
        basis = list(dict.fromkeys(basis))
        label = ("interpretation" if group in interpretive and kind == "interpretation"
                 else "hypothesis")
        if label == "hypothesis" and not is_hedged(statement):
            reject("a hypothesis must be worded as a possibility")
            continue
        support = [t for i in basis for t in
                   [claims[i]["statement"], *(e["excerpt"] for e in claims[i]["evidence"])]]
        joined = "\n".join(support)
        if unsupported := [t for t in MARKET_TERMS
                           if contains_phrase(statement, t) and not contains_phrase(joined, t)]:
            reject(f"financial or market assertion without evidence: {unsupported[0]}")
            continue
        if problem := statement_problem(statement, support, f"{joined}\n{company}"):
            reject(problem)
            continue
        if counts[group] >= MAX_PER_GROUP or any(c.statement == statement for c in found):
            reject("duplicate or over the limit for this category")
            continue
        counts[group] += 1
        found.append(Claim(section, statement, label, basis=basis))
    return report, found
