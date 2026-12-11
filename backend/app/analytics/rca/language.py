"""Causal-language policy. The engine measures contribution and association; it never proves cause.

* `check(text)` finds phrases that assert causation. A sentence that explicitly *denies* causation ("does not prove it caused") is allowed.
* `phrase(level, ...)` builds the wording for each kind of evidence, so every sentence stays inside what the evidence supports."""
from __future__ import annotations

import re

CAUSAL = re.compile(r"\b(caus(?:e|es|ed|ing|al)\b|because(?: of)?|due to|driven by|drove|driving|led to|leads to|lead to|result(?:s|ed|ing)? (?:in|from)|"
                    r"responsible for|the reason (?:for|is|was)|proves?\b|proved\b|proof that|root cause (?:is|was)|triggered|brought about|owing to|thanks to)", re.I)
NEGATION = re.compile(r"\b(not|no|never|cannot|can't|isn't|aren't|doesn't|does not|without|neither|nor|rather than|instead of|unless|whether|if|need|would|could|might|test|confirm|prove)\b", re.I)

EVIDENCE_LEVELS = {
    "accounting": "Accounting fact: exact arithmetic on your data. It says how much of the change sits in this part of the business, not why it moved.",
    "data_check": "Data check: a direct test on the rows. It shows what the data contains, not why.",
    "statistical": "Statistical evidence: unusual compared with normal variation. A pattern, not an explanation.",
    "association": "Association: two measures move together. Shared trends, seasonality or a third factor can create this; it is not evidence of cause.",
}
CAUSAL_NOTE = ("These are contributing factors found in your data: where the change sits, what looks unusual, and what moves together with it. "
               "None of them is proven to be the cause. Confirm a suspected cause with a controlled comparison, an experiment, or knowledge of what changed in the business.")


def check(text: str) -> list[str]:
    """Causal assertions in `text` (empty list = safe). Sentences that deny, question or conditionally discuss causation are not flagged."""
    bad = []
    for sent in re.split(r"(?<=[.!?;])\s+|\n", text or ""):
        for m in CAUSAL.finditer(sent):
            if not NEGATION.search(sent):
                bad.append(m.group(0))
    return bad


def assert_safe(texts: list[str]) -> None:
    for t in texts:
        bad = check(t)
        if bad:
            raise AssertionError(f"causal wording {bad} in: {t!r}")


def phrase(level: str, subject: str, *, amount: str = "", share: str = "", other: str = "", strength: str = "") -> str:
    """One sentence about `subject`, worded for the strength of evidence behind it."""
    if level == "accounting":
        return f"{subject} accounts for {share} of the change ({amount})." if share else f"{subject} contributed {amount} to the change."
    if level == "association":
        return f"{subject} moves together with {other} ({strength} statistical association); this does not show that one influences the other."
    if level == "statistical":
        return f"{subject} is unusual compared with its normal variation."
    return f"{subject}."


def scrub(text: str) -> str:
    """Last line of defence for text assembled from user data (e.g. column names): never let it assert causation."""
    return CAUSAL.sub("[…]", text) if check(text) else text
