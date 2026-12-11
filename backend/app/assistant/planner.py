"""Decide what the Pilot should do with a message.

Order (cheapest and safest first; the first layer that understands the message wins):
  1. yes / no to a pending confirmation            regex, no model
  2. instant commands: "open X", "dark mode"        regex, no model
  3. direct read-only questions: lists, describe, quality, reports, product help
  4. autonomous investigation / executive summary   regex
  5. everything else about the data -> ask_data     (the multi-agent workflow answers it)
An optional language model may refine step 5, but only by naming an allowlisted tool; its output is validated like any other request."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from backend.app.analytics.llm import llm_complete
from backend.app.assistant import knowledge
from backend.app.assistant.tools import TOOLS, is_page_name, resolve_page

YES = re.compile(r"^\s*(?:yes|yep|yeah|yup|confirm(?:ed)?|do it|go ahead|sure|ok(?:ay)?|proceed|please do|delete it)\b[\s.!]*$", re.I)
NO = re.compile(r"^\s*(?:no|nope|nah|cancel|stop|don'?t|do not|never ?mind|abort|leave it)\b[\s.!]*$", re.I)


@dataclass
class Call:
    tool: str
    args: dict = field(default_factory=dict)


@dataclass
class Plan:
    kind: str                          # confirm | cancel | instant | direct | route | reply
    calls: list[Call] = field(default_factory=list)
    reply: str | None = None


_NAV = re.compile(r"^\s*(?:please\s+)?(?:can you\s+|could you\s+)?(open|go to|go back to|show me|show|take me to|navigate to|switch to|launch|bring up)\s+(?:the\s+|my\s+)?(.+?)(?:\s+(?:page|screen|tab|section|view))?\s*[.!?]*$", re.I)
_THEME = re.compile(r"\b(dark|light)\s*(?:mode|theme)\b|\b(?:use|switch to|set|turn on|change to|go)\s+(?:the\s+)?(dark|light|system)(?:\s+(?:mode|theme))?\b|\bsystem\s+theme\b", re.I)
_LIST = re.compile(r"\b(?:list|show|what|which|see)\b.*\b(?:data\s?sets?|data sources?|files|tables|data do i have)\b|\bwhat data (?:do )?i have\b|\bmy data\s?sets?\b", re.I)
_DESCRIBE = re.compile(r"^\s*(?:please\s+)?(?:describe|tell me about|profile|summari[sz]e|what(?:'s| is) in)\s+(?:the\s+|my\s+)?(?:data\s?set|data source|file|table)?\s*(.*?)\s*[.!?]*$", re.I)
_QUALITY = re.compile(r"\b(?:data quality|quality score|quality of|how clean|missing values?|data issues?)\b", re.I)
_REPORTS = re.compile(r"\b(?:list|show|what|which|see|my)\b.*\breports?\b|\bmy reports\b", re.I)
_MAKE_REPORT = re.compile(r"\b(?:make|create|generate|export|build|give me)\b.*\b(?:a\s+|the\s+)?(pdf|excel|xlsx)?\s*report\b|\b(?:export|download)\b.*\b(pdf|excel|xlsx)\b", re.I)
_DELETE = re.compile(r"^\s*(?:please\s+)?(?:delete|remove|drop)\s+(?:the\s+|my\s+)?(?:data\s?set|data source|file|table)\s+(.+?)\s*[.!?]*$", re.I)
_WRITE = re.compile(r"^\s*(?:please\s+)?(?:drop|truncate|insert|update|alter|create|remove|delete)\s+(?:the\s+|all\s+)?(?:table|database|rows?|records?|column|from|into)\b", re.I)
_RCA = re.compile(r"autonomous (?:root|investigation)|root[- ]cause (?:analysis|investigation)|investigate (?:what|which|my|the (?:drop|decline|fall|change|increase|rise|data))|what (?:has )?changed|which kpis? (?:changed|moved)|"
                  r"detect (?:any |the )?(?:changes?|anomal\w+)|find (?:the )?(?:cause|reason|driver)s?|diagnos\w+|what(?:'s| is) going on|anything (?:unusual|wrong|odd)", re.I)
_EXEC = re.compile(r"executive summary|management summary|board summary|summari[sz]e (?:the )?(?:business|performance)|how is (?:the )?business", re.I)
_APP_WORDS = re.compile(r"\b(?:upload|import|file formats?|supported formats?|theme|pilot|billing|plan|pricing|export|download|sql editor|security|privacy|limits?|quota|voice|microphone|capabilit\w+|what can you do|help|commands)\b", re.I)
_DATASET_Q = re.compile(r"\b(?:total|sum|average|avg|top|bottom|highest|lowest|by|per|trend|revenue|sales|profit|cost|orders?|customers?|region|forecast|compare)\b", re.I)


def _ref(text: str) -> str | None:
    t = (text or "").strip()
    return t or None


def plan(message: str, *, has_pending: bool = False, dataset_names: list[str] | None = None) -> Plan:
    text = message.strip()
    if has_pending and YES.match(text):
        return Plan("confirm")
    if has_pending and NO.match(text):
        return Plan("cancel")

    if _WRITE.match(text):   # I only read data; deleting a whole data source is a separate, confirmed action
        return Plan("reply", reply="I only read your data and can't change or delete rows. Ask a question about it instead, for example “total sales by region”. "
                                   "To remove a whole data source, say “delete data source <name>” and I'll ask you to confirm.")

    # 2. instant
    if (m := _THEME.search(text)):
        word = (m.group(1) or m.group(2) or "system").lower()
        return Plan("instant", [Call("set_theme", {"theme": word})])
    if m := _NAV.match(text):
        verb, target = m.group(1).lower(), m.group(2)
        strong = verb in ("open", "go to", "go back to", "take me to", "navigate to", "launch", "bring up")   # clearly about screens, so an unknown page gets a helpful answer
        if (resolve_page(target) and (is_page_name(target) or not _DATASET_Q.search(target))) or (strong and not _DATASET_Q.search(target)):
            return Plan("instant", [Call("navigate", {"page": target})])

    # 3. direct read-only
    if _LIST.search(text):
        return Plan("direct", [Call("list_datasets")])
    if (m := _DELETE.match(text)):
        return Plan("direct", [Call("delete_dataset", {"dataset": _ref(m.group(1))})])
    if (m := _DESCRIBE.match(text)) and _ref(m.group(1)):
        names = [n.lower() for n in (dataset_names or [])]
        ref = m.group(1).strip().strip("“”\"'")
        if not names or any(ref.lower() in n or n in ref.lower() for n in names):
            return Plan("direct", [Call("describe_dataset", {"dataset": ref})])
    if _QUALITY.search(text):
        return Plan("direct", [Call("data_quality", {"dataset": _dataset_in(text, dataset_names)})])
    if _MAKE_REPORT.search(text):
        fmt = "xlsx" if re.search(r"excel|xlsx", text, re.I) else "pdf"
        return Plan("direct", [Call("make_report", {"format": fmt})])
    if _REPORTS.search(text):
        return Plan("direct", [Call("list_reports")])

    # 4. analysis shortcuts
    if _RCA.search(text):
        return Plan("route", [Call("investigate", {"dataset": _dataset_in(text, dataset_names)})])
    if _EXEC.search(text):
        return Plan("route", [Call("executive_summary", {"dataset": _dataset_in(text, dataset_names)})])
    if _APP_WORDS.search(text) and not _DATASET_Q.search(text) and (hit := knowledge.find(text)):
        return Plan("direct", [Call("app_help", {"topic": hit[0]})])

    # 5. a question about the data
    return Plan("route", [Call("ask_data", {"question": text, "dataset": _dataset_in(text, dataset_names)})])


def _dataset_in(text: str, names: list[str] | None) -> str | None:
    """A data source named in the message ("quality of sales demo"), else None (the chat's current one is used)."""
    low = text.lower()
    for n in sorted(names or [], key=len, reverse=True):
        if len(n) >= 3 and n.lower() in low:
            return n
    return None


def llm_refine(message: str, names: list[str]) -> Call | None:
    """Optional: let the configured model pick ONE allowlisted read tool. Anything unrecognised returns None and the default route is used."""
    allowed = {k: t for k, t in TOOLS.items() if t.risk == "read" and k in ("list_datasets", "describe_dataset", "data_quality", "ask_data", "investigate", "executive_summary", "list_reports", "app_help", "navigate")}
    catalogue = "\n".join(f"- {k}: {t.description} args={list(t.params.model_fields)}" for k, t in allowed.items())
    out = llm_complete("You route a user's message in a data-analysis app to ONE tool. Reply with JSON only: {\"tool\": name, \"args\": {...}}. "
                       "Use ask_data for any question about numbers in the data. Never invent tools.", f"Tools:\n{catalogue}\nData sources: {names}\nMessage: {message}", max_tokens=150)
    if not out:
        return None
    try:
        j = json.loads(out[out.index("{"): out.rindex("}") + 1])
    except (ValueError, TypeError):
        return None
    if not isinstance(j, dict) or j.get("tool") not in allowed or not isinstance(j.get("args", {}), dict):
        return None
    return Call(j["tool"], {k: v for k, v in j.get("args", {}).items() if k in allowed[j["tool"]].params.model_fields})
