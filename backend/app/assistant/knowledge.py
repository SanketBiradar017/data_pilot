"""What the Pilot knows about DataPilot AI itself, so help answers come from the product, not from a model's memory."""
from __future__ import annotations

import re

TOPICS: dict[str, tuple[tuple[str, ...], str]] = {
    "capabilities": (("what can you do", "help", "capabilities", "what can i ask", "commands", "what do you do"),
                     "I'm your AI Pilot. I can open any page (“open the SQL editor”), switch the theme (“dark mode”), list and describe your data sources, "
                     "answer questions about your data with verified numbers (“total sales by region”), run an autonomous investigation of what changed (“what changed in my data?”), "
                     "give an executive summary, check data quality, list your reports and delete a data source after you confirm. I only read your data; anything that changes it asks first."),
    "upload": (("upload", "import", "add data", "add a file", "connect a database", "load data", "new dataset", "supported formats", "file types", "file format"),
               "Go to Data sources and upload a file (CSV, TSV, Excel, JSON/JSONL, Parquet, SQLite, PDF, DOCX, TXT or Markdown) or connect an SQL database. "
               "You can also load the demo dataset there. Each upload is profiled and given a data-quality score."),
    "ask": (("ask your data", "chat", "ask a question", "natural language", "how do i ask"),
            "Use Ask your data (or just ask me): type a question in plain English, such as “total revenue by region” or “top 5 customers by sales”. "
            "Every answer shows how the question was understood, the SQL, and checks that re-compute the numbers."),
    "investigate": (("root cause", "investigate", "what changed", "why did", "anomal", "drop in"),
                    "For “why did revenue fall?” use AI intelligence → Root cause. For an automatic scan of every KPI, ask me “what changed in my data?”: it finds changes that are unusual for that KPI, "
                    "tests explanations, and reports confidence. It shows contribution and association, never proof of cause."),
    "reports": (("report", "export", "pdf", "excel", "download"),
                "Reports are PDF or Excel. Open an analysis or the executive summary and choose PDF/Excel, then find it under Reports. The PDF has an overview, performance, risks, up to five prioritised actions and a technical appendix."),
    "sql": (("sql editor", "run sql", "write sql", "query"), "The SQL editor runs read-only SELECT queries across your data sources. Anything that writes or reads files is blocked."),
    "theme": (("theme", "dark mode", "light mode", "appearance", "colours", "colors", "dark"),
              "DataPilot has two themes: Light (warm cream with white cards) and Dark (warm charcoal), both with an amber accent. Say “dark mode” or “light mode”, use the sun/moon button in the sidebar, or choose it in Settings."),
    "security": (("security", "privacy", "private", "safe", "who can see", "isolation", "secure"),
                 "Your data is private to your account. SQL is read-only and sandboxed, uploads are validated, and my own actions are limited to your data. Changes (like deleting a data source) always need your confirmation."),
    "limits": (("limit", "quota", "plan", "billing", "pricing", "upgrade"), "Plans set limits for data sources, file size, storage, AI analyses, reports and chat messages per month. See Plan & billing for your usage."),
    "numbers": (("number format", "indian", "lakh", "crore", "currency", "rupee"), "Choose a number style (1,234,567 / 12,34,567 / ₹12,34,567) with the selector on pages that show figures."),
    "voice": (("voice", "microphone", "speak", "talk to you", "hands-free"), "Voice is not available yet; the Pilot works by typing for now."),
}


def find(text: str) -> tuple[str, str] | None:
    """Best matching help topic for `text`: (topic, answer), or None when the question is not about the product."""
    t = text.lower()
    best, hits = None, 0
    for name, (keys, _) in TOPICS.items():
        n = sum(1 for k in keys if re.search(r"\b" + re.escape(k), t))
        if n > hits:
            best, hits = name, n
    return (best, TOPICS[best][1]) if best else None


def pages() -> dict[str, str]:
    return {"overview": "/", "datasets": "/datasets", "workspace": "/workspace", "advanced": "/advanced", "intelligence": "/intelligence", "geo": "/geo-revenue",
            "chat": "/chat", "sql": "/sql", "reports": "/reports", "history": "/history", "billing": "/billing", "settings": "/settings"}
