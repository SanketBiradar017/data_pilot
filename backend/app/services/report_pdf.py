"""PDF renderer for the business report model (see business_report.py).

Layout: 1 Business overview, 2 Business performance, 3 Why it is happening, 4 Risks and data quality, 5 Priority actions,
then a technical appendix. Reports for a single question (no full business review possible) use a shorter focused layout.
"""
from __future__ import annotations

import io
import re
from datetime import UTC, datetime

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import (
    CondPageBreak,
    HRFlowable,
    Image,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from backend.app.services.business_report import Fmt, build_business_report, human

ACCENT, ACCENT_HEX = colors.HexColor("#966418"), "#966418"   # amber, as in the app
MUTED_HEX, BAD_HEX, GOOD_HEX, WARN_HEX = "#e6dcc6", "#b8403c", "#15803d", "#b45309"
INK, SOFT, LINE, TINT = colors.HexColor("#261f16"), colors.HexColor("#706658"), colors.HexColor("#ede5d5"), colors.HexColor("#faf4e8")
TONE = {"good": colors.HexColor(GOOD_HEX), "bad": colors.HexColor(BAD_HEX), "neutral": ACCENT}
PRIO = {"High": colors.HexColor("#b91c1c"), "Medium": colors.HexColor("#b45309"), "Low": colors.HexColor("#706658")}
PAGE_W = A4[0]
MARGIN = 1.8 * cm
W = PAGE_W - 2 * MARGIN
CHART_W, CHART_H = W, 6.4 * cm   # every chart is rendered and placed at exactly this size
MAX_CHARTS = 3


def esc(s) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ----------------------------------------------------------------------------- charts
def chart_png(spec: dict, fmt: Fmt | None = None, highlight: bool = True) -> bytes | None:
    """One consistent style: light grid, no box, value labels, leading bar / latest point highlighted, legend only when it helps."""
    fmt = fmt or Fmt()
    data = pd.DataFrame(spec.get("data", []))
    if data.empty or spec.get("type") == "heatmap" or spec["x"] not in data.columns:
        return None
    x, ys = spec["x"], [y for y in spec["y"] if y in data.columns]
    if not ys:
        return None
    fig, ax = plt.subplots(figsize=(CHART_W / cm / 2.54, CHART_H / cm / 2.54), dpi=170)
    tick = plt.FuncFormatter(lambda val, _: fmt.num(val, 0))
    try:
        t = spec["type"]
        if t == "hbar":
            d = data.head(14).iloc[::-1]
            v = pd.to_numeric(d[ys[0]], errors="coerce").fillna(0)
            bars = ax.barh([str(k)[:26] for k in d[x]], v, color=[BAD_HEX if val < 0 else ACCENT_HEX for val in v], height=0.62)
            ax.bar_label(bars, labels=[fmt.num(val) for val in v], fontsize=8, padding=3, color="#374151")
            ax.axvline(0, color="#9ca3af", lw=.8)
            ax.xaxis.set_major_formatter(tick)
            ax.grid(axis="x", color="#e5e9f0", lw=.8)
            ax.margins(x=0.14)
        elif t == "pie":
            vals = pd.to_numeric(data[ys[0]], errors="coerce").fillna(0)
            cols = [ACCENT_HEX, "#b88228", "#d4a046", "#e8c98a", MUTED_HEX, "#f3ecd9"] * 4
            wedges, _ = ax.pie(vals, startangle=90, counterclock=False, colors=cols[: len(vals)], wedgeprops={"width": 0.42, "edgecolor": "white"})
            tot = vals.sum() or 1
            ax.legend(wedges, [f"{str(k)[:22]}  {val / tot * 100:.0f}%" for k, val in zip(data[x], vals, strict=False)], loc="center left", bbox_to_anchor=(1.0, 0.5), fontsize=8, frameon=False)
        elif t == "line":
            xs = list(range(len(data)))
            for i, y in enumerate(ys):
                v = pd.to_numeric(data[y], errors="coerce")
                fc = y == "forecast"
                ax.plot(xs, v, ls="--" if fc else "-", lw=2, color=MUTED_HEX if fc else (ACCENT_HEX if i == 0 else "#d4a046"), label="Forecast" if fc else human(y))
            v0 = pd.to_numeric(data[ys[0]], errors="coerce")
            if highlight and v0.notna().any():
                pk, last = int(v0.idxmax()), int(v0.last_valid_index())
                ax.scatter([pk], [v0[pk]], color=GOOD_HEX, zorder=5, s=34, label=f"Highest {fmt.num(v0[pk])}")
                if last != pk:
                    ax.scatter([last], [v0[last]], color=WARN_HEX, zorder=5, s=34, label=f"Latest {fmt.num(v0[last])}")
            step = max(1, len(data) // 8)
            ax.set_xticks(xs[::step])
            ax.set_xticklabels([str(k)[:10] for k in data[x]][::step])
            ax.legend(fontsize=8, frameon=False, loc="best")
            ax.axhline(0, color="#9ca3af", lw=.6) if (v0 < 0).any() else None
        elif t == "scatter":
            ax.scatter(pd.to_numeric(data[x], errors="coerce"), pd.to_numeric(data[ys[0]], errors="coerce"), s=10, alpha=.55, color=ACCENT_HEX)
            ax.set_xlabel(human(x), fontsize=8)
        else:
            d = data.head(12)
            v = pd.to_numeric(d[ys[0]], errors="coerce").fillna(0)
            lead = int(v.abs().values.argmax())
            cols = [(ACCENT_HEX if i == lead else MUTED_HEX) if highlight and len(d) > 1 else ACCENT_HEX for i in range(len(d))]
            if len(ys) > 1:
                w = 0.8 / len(ys)
                pal = [ACCENT_HEX, "#d4a046", MUTED_HEX, "#d97706"]
                for j, y in enumerate(ys[:4]):
                    ax.bar([i + j * w for i in range(len(d))], pd.to_numeric(d[y], errors="coerce"), w, label=human(y), color=pal[j])
                ax.set_xticks([i + 0.4 - w / 2 for i in range(len(d))])
                ax.set_xticklabels([str(k)[:20] for k in d[x]])
                ax.legend(fontsize=8, frameon=False)
            else:
                bars = ax.bar(range(len(d)), v, color=cols, width=0.62)
                if "distribution" not in spec.get("title", "").lower():
                    ax.bar_label(bars, labels=[fmt.num(val) for val in v], fontsize=8, padding=2, color="#374151")
                ax.set_xticks(range(len(d)))
                ax.set_xticklabels([str(k)[:20] for k in d[x]])
            ax.set_ylabel(human(re.sub(r"^(sum|avg)_", "", ys[0])), fontsize=8, color="#6b7280")
        if t not in ("pie", "hbar"):
            ax.yaxis.set_major_formatter(tick)
            ax.grid(axis="y", color="#e5e9f0", lw=.8)
        if t != "pie":
            ax.set_axisbelow(True)
            for sp in ("top", "right", "left" if t != "hbar" else "top"):
                ax.spines[sp].set_visible(False)
            ax.spines["bottom"].set_color("#cbd5e1")
            ax.tick_params(labelsize=8, colors="#4b5563", length=0)
            if t not in ("hbar", "scatter", "line") and len(data) > 5:
                plt.setp(ax.get_xticklabels(), rotation=25, ha="right")
        ax.set_title(spec.get("title", ""), fontsize=10, loc="left", color="#111827", fontweight="bold", pad=8)
        fig.tight_layout()
        buf = io.BytesIO()
        fig.savefig(buf, format="png")
        return buf.getvalue()
    except Exception:
        return None
    finally:
        plt.close(fig)


# ----------------------------------------------------------------------------- styles & building blocks
def styles() -> dict:
    ss = getSampleStyleSheet()

    def P(name, **k):
        return ParagraphStyle(name, parent=ss["BodyText"], **k)

    return {
        "brand": P("brand", fontName="Helvetica-Bold", fontSize=7.5, leading=10, textColor=SOFT),
        "title": P("title", fontName="Helvetica-Bold", fontSize=22, leading=26, textColor=ACCENT, spaceAfter=2),
        "meta": P("meta", fontSize=8.5, leading=12, textColor=SOFT),
        "h1": P("h1", fontName="Helvetica-Bold", fontSize=15, leading=19, textColor=INK, spaceBefore=14, spaceAfter=5, keepWithNext=1),
        "h2": P("h2", fontName="Helvetica-Bold", fontSize=10.5, leading=14, textColor=ACCENT, spaceBefore=10, spaceAfter=4, keepWithNext=1),
        "body": P("body", fontSize=9.5, leading=14, textColor=INK),
        "small": P("small", fontSize=8, leading=11, textColor=SOFT),
        "cap": P("cap", fontSize=8.7, leading=12.2, textColor=colors.HexColor("#374151"), spaceBefore=3, spaceAfter=10),
        "cell": P("cell", fontSize=8.5, leading=11.5, textColor=INK),
        "cellb": P("cellb", fontSize=8.5, leading=11.5, textColor=INK, fontName="Helvetica-Bold"),
        "th": P("th", fontSize=8, leading=10, textColor=colors.white, fontName="Helvetica-Bold"),
        "mono": P("mono", fontName="Courier", fontSize=7.5, leading=10, textColor=INK, backColor=TINT, borderPadding=5),
        "bullet": P("bullet", fontSize=9.5, leading=14, textColor=INK, leftIndent=12, firstLineIndent=-12, spaceAfter=3),
    }


def section(n: int | str, title: str, st: dict) -> Paragraph:
    return Paragraph(f"<font color='{ACCENT_HEX}'>{n}</font>&nbsp;&nbsp;{esc(title)}" if n else esc(title), st["h1"])


def callout(text_html: str, label: str, st: dict, tone: colors.Color = ACCENT) -> Table:
    t = Table([[Paragraph(label, ParagraphStyle("cl", parent=st["small"], fontName="Helvetica-Bold", textColor=tone, fontSize=7.5))],
               [Paragraph(text_html, ParagraphStyle("cb", parent=st["body"], fontSize=11, leading=15.5))]], colWidths=[W])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), TINT), ("LINEBEFORE", (0, 0), (0, -1), 3, tone), ("LEFTPADDING", (0, 0), (-1, -1), 12), ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                           ("TOPPADDING", (0, 0), (-1, 0), 8), ("BOTTOMPADDING", (0, 0), (-1, 0), 1), ("TOPPADDING", (0, 1), (-1, 1), 2), ("BOTTOMPADDING", (0, 1), (-1, 1), 9)]))
    return t


def kpi_grid(cards: list[dict], st: dict, per: int = 3) -> Table:
    gap = 0.3 * cm
    cw = (W - gap * (per - 1)) / per
    rows = []
    for r0 in range(0, len(cards), per):
        row = []
        for c in cards[r0:r0 + per]:
            tone = TONE.get(c.get("tone", "neutral"), ACCENT)
            val_style = ParagraphStyle("kv", parent=st["body"], fontName="Helvetica-Bold", fontSize=18, leading=21, textColor=tone if c.get("tone") in ("good", "bad") else ACCENT)
            inner = Table([[Paragraph(esc(c["value"]), val_style)],
                           [Paragraph(esc(c["label"]), ParagraphStyle("kl", parent=st["cellb"], fontSize=8.5, leading=11))],
                           [Paragraph(esc(c.get("note") or "") or "&nbsp;", ParagraphStyle("kn", parent=st["small"], fontSize=7.8, leading=10))]], colWidths=[cw])
            inner.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), .6, LINE), ("LINEABOVE", (0, 0), (-1, 0), 2.4, tone), ("LEFTPADDING", (0, 0), (-1, -1), 9), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                                       ("TOPPADDING", (0, 0), (-1, -1), 1), ("BOTTOMPADDING", (0, 0), (-1, -1), 1), ("TOPPADDING", (0, 0), (-1, 0), 8), ("BOTTOMPADDING", (0, -1), (-1, -1), 8)]))
            row.append(inner)
        rows.append(row + [""] * (per - len(row)))
    outer = Table(rows, colWidths=[cw] * per, hAlign="LEFT")
    outer.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-2, -1), gap), ("RIGHTPADDING", (-1, 0), (-1, -1), 0),
                               ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), gap), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    return outer


def two_columns(left_title: str, left: list[dict], right_title: str, right: list[dict], st: dict) -> Table:
    half = (W - 0.5 * cm) / 2

    def col(title, items, tone):
        cells = [Paragraph(esc(title), ParagraphStyle("ct", parent=st["cellb"], textColor=tone, fontSize=8.5, spaceAfter=3))]
        if not items:
            cells.append(Paragraph("Nothing significant found.", st["small"]))
        for x in items:
            cells.append(Paragraph(esc(x["text"]) + (f"<br/><font size='7.8' color='#6b7280'>{esc(x['evidence'])}</font>" if x.get("evidence") else ""),
                                   ParagraphStyle("ci", parent=st["cell"], spaceAfter=6, leftIndent=0)))
        return cells

    t = Table([[col(left_title, left, TONE["good"]), col(right_title, right, TONE["bad"])]], colWidths=[half, half])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 9), ("RIGHTPADDING", (0, 0), (-1, -1), 9), ("TOPPADDING", (0, 0), (-1, -1), 8),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 4), ("BOX", (0, 0), (0, 0), .6, LINE), ("BOX", (1, 0), (1, 0), .6, LINE), ("LINEABOVE", (0, 0), (0, 0), 2.4, TONE["good"]),
                           ("LINEABOVE", (1, 0), (1, 0), 2.4, TONE["bad"]), ("LEFTPADDING", (1, 0), (1, 0), 9)]))
    gapped = Table([[t]], colWidths=[W])
    gapped.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    return t


def data_table(header: list[str], rows: list[list], widths: list[float], st: dict, right: set[int] | None = None, header_bg=ACCENT, zebra: bool = True, bold_first: bool = False) -> Table:
    right = right or set()
    hs = [ParagraphStyle(f"th{i}", parent=st["th"], alignment=2 if i in right else 0) for i in range(len(header))]
    data = [[Paragraph(esc(h), hs[i]) for i, h in enumerate(header)]]
    for r in rows:
        data.append([c if not isinstance(c, str) else Paragraph(esc(c), ParagraphStyle(f"c{i}", parent=st["cellb"] if (bold_first and i == 0) else st["cell"], alignment=2 if i in right else 0))
                     for i, c in enumerate(r)])
    tot = sum(widths)
    t = Table(data, colWidths=[w / tot * W for w in widths], repeatRows=1, hAlign="LEFT")
    style = [("BACKGROUND", (0, 0), (-1, 0), header_bg), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LINEBELOW", (0, 0), (-1, -1), .4, LINE), ("TOPPADDING", (0, 0), (-1, -1), 4.5),
             ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5), ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6)]
    if zebra:
        style.append(("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, TINT]))
    t.setStyle(TableStyle(style))
    return t


class NumberedCanvas(rl_canvas.Canvas):
    """Two-pass canvas so the footer can say 'Page x of N'."""

    footer_left = ""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._saved: list[dict] = []

    def showPage(self):
        self._saved.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        n = len(self._saved)
        for state in self._saved:
            self.__dict__.update(state)
            self.setFont("Helvetica", 7.5)
            self.setFillColor(SOFT)
            self.setStrokeColor(LINE)
            self.line(MARGIN, 1.4 * cm, PAGE_W - MARGIN, 1.4 * cm)
            self.drawString(MARGIN, 1.0 * cm, self.footer_left[:110])
            self.drawRightString(PAGE_W - MARGIN, 1.0 * cm, f"Page {self._pageNumber} of {n}")
            super().showPage()
        super().save()


def _doc(path, title: str, footer_left: str) -> tuple[SimpleDocTemplate, type]:
    canvas_cls = type("FooterCanvas", (NumberedCanvas,), {"footer_left": footer_left})
    return SimpleDocTemplate(str(path), pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN, topMargin=1.7 * cm, bottomMargin=1.9 * cm, title=title, author="DataPilot AI"), canvas_cls


def _footer_text(model: dict) -> str:
    src = ", ".join(x for x in model["sources"] if x and x not in model["title"])
    return model["title"][:70] + (f"  ·  {src[:40]}" if src else "")


def _header(model_title: str, sources: list[str], period: str | None, st: dict) -> list:
    meta = f"Source dataset: {esc(', '.join(sources) or 'n/a')}" + (f"  ·  Period: {esc(period)}" if period else "") + f"  ·  Generated {datetime.now(UTC):%d %b %Y, %H:%M} UTC"
    return [Paragraph("DATAPILOT AI  ·  BUSINESS REPORT", st["brand"]), Spacer(1, 2), Paragraph(esc(model_title), st["title"]), Paragraph(meta, st["meta"]), Spacer(1, 5),
            HRFlowable(width="100%", thickness=1.6, color=ACCENT, spaceAfter=2)]


# ----------------------------------------------------------------------------- full business report
def _chart_block(blk: dict, fmt: Fmt, st: dict) -> list:
    png = chart_png(blk["spec"], fmt)
    if not png:
        return []
    cap = Paragraph(f"<b>What it shows.</b> {esc(blk['what'])} <b>Why it matters.</b> {esc(blk['why'])}", st["cap"])
    return [KeepTogether([Image(io.BytesIO(png), width=CHART_W, height=CHART_H, hAlign="CENTER"), cap])]


def _rec_card(n: int, c: dict, st: dict) -> KeepTogether:
    col = PRIO.get(c["priority"], ACCENT)
    lab = ParagraphStyle("lab", parent=st["small"], fontName="Helvetica-Bold", textColor=SOFT, fontSize=7.5, leading=10.5)
    head = Table([[Paragraph(f"<b>{n}.&nbsp;&nbsp;{esc(c['problem'])}</b>", ParagraphStyle("rh", parent=st["body"], fontSize=10.2, leading=13.5)),
                   Paragraph(f"<font color='{col.hexval().replace('0x', '#')}'><b>{c['priority'].upper()} PRIORITY</b></font>", ParagraphStyle("rp", parent=st["small"], alignment=2, fontSize=7.5))]],
                 colWidths=[W - 0.9 * cm - 18 - 3.4 * cm, 3.4 * cm])
    head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    rows = [[head, ""], [Paragraph("EVIDENCE", lab), Paragraph(esc(c["evidence"]), st["cell"])], [Paragraph("WHY IT MATTERS", lab), Paragraph(esc(c["why"]), st["cell"])],
            [Paragraph("ACTION", lab), Paragraph(f"<b>{esc(c['action'])}</b>", st["cell"])]]
    if c.get("impact"):
        rows.append([Paragraph("POTENTIAL IMPACT", lab), Paragraph(esc(c["impact"]), st["cell"])])
    t = Table(rows, colWidths=[3.2 * cm, W - 3.2 * cm])
    t.setStyle(TableStyle([("SPAN", (0, 0), (1, 0)), ("BOX", (0, 0), (-1, -1), .6, LINE), ("LINEBEFORE", (0, 0), (0, -1), 3.2, col), ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                           ("TOPPADDING", (0, 0), (-1, -1), 3.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5), ("TOPPADDING", (0, 0), (-1, 0), 8), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("BACKGROUND", (0, 0), (-1, 0), TINT), ("BOTTOMPADDING", (0, -1), (-1, -1), 7)]))
    return KeepTogether([t, Spacer(1, 9)])


def _risks_flow(groups: list[dict], st: dict) -> list:
    out: list = []
    clean = []
    for g in groups:
        if not g["items"]:
            clean.append(g["title"].lower())
            continue
        rows = [[Paragraph(f"<b>{esc(i['text'])}</b>" + (f"<br/><font size='7.8' color='#6b7280'>{esc(i['evidence'])}</font>" if i.get("evidence") else ""), st["cell"]), i["why"], i["investigate"]]
                for i in g["items"]]
        out.append(KeepTogether([Paragraph(esc(g["title"]), st["h2"]), data_table(["Issue", "Why it matters", "Needs investigation?"], rows, [7.0, 5.6, 4.8], st, zebra=False)]))
        out.append(Spacer(1, 4))
    if clean:
        out.append(Paragraph(f"No issues found for: {esc(', '.join(clean))}.", st["small"]))
    return out


def _appendix_flow(model: dict, app: dict, st: dict) -> list:
    fmt: Fmt = model["fmt"]
    s: list = [PageBreak(), section("", "Technical appendix", st),
               Paragraph("Detailed statistics, anomaly records and calculation methods for technical readers. The business sections above do not depend on understanding these.", st["small"]), Spacer(1, 4)]
    if app["stats"]:
        s += [Paragraph("A. Statistical findings (original wording)", st["h2"]),
              data_table(["Type", "Finding", "Calculation verified"], [[x["kind"], x["text"], "Yes" if x["verified"] else "No"] for x in app["stats"]], [2.8, 12.0, 2.6], st, zebra=True)]
    if app["anomalies"]:
        s.append(Paragraph("B. Anomaly records (median / MAD robust z-score above 3.5)", st["h2"]))
        for a in app["anomalies"]:
            rows = [[f"row {r}", fmt.num(v, 2), f"{z:+.1f}"] for r, v, z in a["examples"]]
            s.append(KeepTogether([Paragraph(f"<b>{esc(human(a['column']))}</b>: {a['count']:,} values ({a['pct']:.1f}% of rows); typical (median) value {esc(fmt.num(a['median'], 2))}. Most extreme records:", st["cell"]),
                                   Spacer(1, 2), data_table(["Record", "Value", "Robust z"], rows, [3.0, 3.5, 2.5], st, right={1, 2}), Spacer(1, 6)]))
    if app["excluded"]:
        s += [Paragraph("C. Findings kept out of the business sections", st["h2"]),
              data_table(["Finding", "Why it was excluded"], [[x["text"], x["reason"]] for x in app["excluded"]], [10.0, 7.4], st)]
    s.append(Paragraph("D. Evidence verification", st["h2"]))
    s.append(Paragraph("Verification means each calculation was independently recomputed from the raw data. It confirms the arithmetic, not that a business conclusion is correct.", st["small"]))
    if app["fact_checks"]:
        fc = app["fact_checks"]
        s.append(Paragraph(f"Executive figures: {fc['passed']} of {fc['total']} calculations recomputed and matched.", st["body"]))
    if app["checks"]:
        s += [Spacer(1, 3), data_table(["Claim", "Result", "Detail"], [[x["claim"], "Passed" if x["passed"] else "Not confirmed", x["detail"]] for x in app["checks"]], [8.2, 2.4, 6.8], st)]
    if app["quality_issues"]:
        s += [Paragraph("E. Data-quality detail" + (f" (score {app['quality_score']}/100)" if app.get("quality_score") is not None else ""), st["h2"]),
              data_table(["Severity", "Column", "Type", "Message"], [[str(i.get("severity", "")), str(i.get("column") or "-"), str(i.get("type", "")), str(i.get("message", ""))] for i in app["quality_issues"]], [2.0, 3.4, 3.6, 8.4], st)]
    s.append(Paragraph("F. Calculation methodology", st["h2"]))
    s += [Paragraph(f"&bull;&nbsp;&nbsp;{esc(m)}", st["bullet"]) for m in app["methodology"]]
    if app.get("sql"):
        s += [Paragraph("G. Query used", st["h2"]), Paragraph(esc(app["sql"]).replace("\n", "<br/>"), st["mono"])]
    return s


def _open(heading, flow: list, n: int = 1) -> list:
    """A section heading is bundled with the first `n` flowables so it can never be left alone at the foot of a page."""
    if not flow:
        return [heading]
    head: list = [heading]
    for f in flow[:n]:  # flatten: ReportLab mis-measures a KeepTogether nested inside another one and pushes it to the next page
        head += list(f._content) if isinstance(f, KeepTogether) else [f]
    return [KeepTogether(head)] + flow[n:]


def render_full(path, model: dict) -> None:
    st = styles()
    fmt: Fmt = model["fmt"]
    f = model["facts"]
    period = f"{f['range'][0]:%b %Y} – {f['range'][1]:%b %Y}" if f.get("range") else None
    doc, canvas_cls = _doc(path, model["title"], _footer_text(model))
    ov = model["overview"]
    s = _header(model["title"], model["sources"], period, st)

    s += [section(1, "Business overview", st), callout(esc(ov["headline"]), "THE SITUATION AT A GLANCE", st)]
    if ov["situation"]:
        s += [Spacer(1, 6), Paragraph(esc(ov["situation"]), st["body"])]
    s += [Spacer(1, 10), kpi_grid(ov["kpis"], st), Spacer(1, 4),
          two_columns("What is going well", ov["positives"], "What needs attention", ov["concerns"], st)]
    for n in model["notes"]:
        s += [Spacer(1, 5), Paragraph(f"Note: {esc(n)}", st["small"])]

    perf = model["performance"]
    flow: list = []
    if not perf["blocks"]:
        flow.append(Paragraph("Not enough data to chart performance over time or by group (a date column and a category column are needed).", st["body"]))
    for blk in perf["blocks"]:
        flow += _chart_block(blk, fmt, st)
    for t in perf["tables"]:
        flow.append(KeepTogether([Paragraph(esc(t["title"]), st["h2"]), data_table(t["header"], t["rows"], [1.6, 5.2, 3.0, 2.2, 3.0][: len(t["header"])], st, right={2, 3, 4}, bold_first=True),
                                  Spacer(1, 2), Paragraph(esc(t["note"]), st["small"]), Spacer(1, 6)]))
    s += [CondPageBreak(5 * cm)] + _open(section(2, "Business performance", st), flow)

    flow = []
    if model["drivers"]:
        flow += [Paragraph("These are patterns found in the data. A pattern shows that two things move together; it does not prove that one causes the other.", st["small"]), Spacer(1, 4)]
        for d in model["drivers"]:
            body = f"<b>{esc(d['headline'])}.</b> {esc(d['body'])}" + (f"<br/><font size='8' color='#6b7280'><i>{esc(d['caveat'])}</i></font>" if d.get("caveat") else "")
            flow.append(KeepTogether([Paragraph(body, ParagraphStyle("dr", parent=st["bullet"], spaceAfter=6))]))
    else:
        flow.append(Paragraph("No relationship in the data was strong and meaningful enough to explain the results. This does not mean there are no drivers; more detail (for example a cost column or customer segments) would be needed to find them.", st["body"]))
    s += [CondPageBreak(4 * cm)] + _open(section(3, "Why it is happening", st), flow, 3 if model["drivers"] else 1)

    s += [CondPageBreak(5 * cm)] + _open(section(4, "Risks and data quality", st), _risks_flow(model["risks"], st))

    if model["recommendations"]:
        flow = [Paragraph(f"The {len(model['recommendations'])} most important actions, in priority order. Each is tied to the evidence behind it.", st["small"]), Spacer(1, 5),
                *[_rec_card(i, c, st) for i, c in enumerate(model["recommendations"], 1)]]
        n = 3
    else:
        flow, n = [Paragraph("The data does not show a problem that needs a specific action right now. Review the strengths in section 1 and re-run this report after the next period closes.", st["body"])], 1
    s += [CondPageBreak(5 * cm)] + _open(section(5, "Priority actions", st), flow, n)

    s += _appendix_flow(model, model["appendix"], st)
    doc.build(s, canvasmaker=canvas_cls)


# ----------------------------------------------------------------------------- focused report (one question answered)
def _additive(report: dict) -> bool:
    sql = (report.get("sql") or "").upper()
    return not sql or not any(k in sql for k in ("AVG(", "MAX(", "MIN(", "MEDIAN("))


def _measure(c: dict) -> str:
    ys = [y for y in c.get("y", []) if y != "forecast"]
    return human(re.sub(r"^(sum|avg)_", "", ys[0])) if ys else "value"


def _pick_charts(report: dict) -> list[dict]:
    """Primary chart plus views of *other* information; repeats and unrelated distributions are dropped."""
    out, seen = [], set()
    primary = _measure(report["charts"][0]).lower() if report.get("charts") else ""
    result_cols = set(report.get("result_columns") or [])
    for c in report.get("charts", []):
        df = pd.DataFrame(c.get("data", []))
        if df.empty or c.get("type") == "heatmap":
            continue
        # a question report only shows charts built from the columns of its own result; generic profile charts do not support the answer
        if report.get("sql") and result_cols and out and not (c.get("x") in result_cols and any(y in result_cols for y in c.get("y", []))):
            continue
        ycol = next((y for y in c.get("y", []) if y in df.columns), None)
        key = (c.get("x"), tuple(round(float(v), 2) if isinstance(v, (int, float)) else str(v) for v in (df[ycol].head(12) if ycol else [])))
        if key in seen:
            continue
        title = (c.get("title") or "").lower()
        if out and report.get("sql") and "distribution" in title and primary and primary not in title:
            continue
        if out and c.get("type") == "pie" and out[0].get("x") == c.get("x"):
            continue
        seen.add(key)
        out.append(c)
        if len(out) >= MAX_CHARTS:
            break
    return out


def _explain_chart(c: dict, additive: bool, fmt: Fmt, sql: str | None = None) -> tuple[str, str]:
    df = pd.DataFrame(c.get("data", []))
    ys = [y for y in c.get("y", []) if y in df.columns and y != "forecast"]
    m, x = _measure(c), human(c.get("x", ""))
    title = (c.get("title") or "").lower()
    if df.empty or not ys:
        return c.get("title", ""), ""
    v = pd.to_numeric(df[ys[0]], errors="coerce")
    if "distribution" in title and "count" in df.columns:
        cnt = pd.to_numeric(df["count"], errors="coerce")
        band = df.loc[int(cnt.idxmax()), "bin"] if "bin" in df.columns else "the tallest band"
        return (f"How many records fall into each {m.lower()} range.", f"Most records sit in {band}; a long tail on one side means a few unusually large or small values pull the average away from the typical record.")
    if c["type"] in ("bar", "pie") and len(df) > 1:
        order = v.sort_values(ascending=False)
        top, bot = df.loc[order.index[0], c["x"]], df.loc[order.index[-1], c["x"]]
        what = f"{m.capitalize()} for each {x.lower()}, largest first; the darker bar is the leader."
        if additive and order.sum() > 0:
            sh, k = order.iloc[0] / order.sum(), min(3, len(order))
            of = f"these {len(order)}" if re.search(r"\bLIMIT\b", sql or "", re.I) else "the total"
            why = f"{top} leads with {sh * 100:.0f}% of {of} and the top {k} hold {order.iloc[:k].sum() / order.sum() * 100:.0f}%" + (
                f"; {top} is {order.iloc[0] / order.iloc[-1]:.1f} times {bot}." if order.iloc[-1] > 0 and order.iloc[0] / order.iloc[-1] >= 2 else ".")
            why += " A heavy lean on one group means results depend on it." if sh >= .5 else ""
            return what, why
        return what, f"Highest: {top} ({fmt.num(order.iloc[0])}); lowest: {bot} ({fmt.num(order.iloc[-1])})."
    if c["type"] == "line" and v.notna().sum() > 1:
        first, last, pk = v.dropna().iloc[0], v.dropna().iloc[-1], int(v.idxmax())
        ch = f" ({(last - first) / abs(first) * 100:+.1f}%)" if first else ""
        return (f"{m.capitalize()} over time; green marks the highest point, orange the latest.", f"It moved from {fmt.num(first)} to {fmt.num(last)}{ch}, peaking at {fmt.num(v[pk])} ({str(df.loc[pk, c['x']])[:10]}).")
    return c.get("title", ""), ""


def _focused_kpis(report: dict, fmt: Fmt) -> list[dict]:
    cards: list[dict] = []
    ch = report.get("charts") or []
    if ch and report.get("sql"):
        c = ch[0]
        df = pd.DataFrame(c.get("data", []))
        ys = [y for y in c.get("y", []) if y in df.columns]
        if not df.empty and ys and c["type"] in ("bar", "pie") and c["x"] in df.columns and "distribution" not in (c.get("title") or "").lower():
            v = pd.to_numeric(df[ys[0]], errors="coerce")
            m = _measure(c)
            i = int(v.idxmax())
            limited = bool(re.search(r"\bLIMIT\b", report.get("sql") or "", re.I))
            if _additive(report) and v.sum():
                n = len(df)
                cards.append({"value": fmt.num(v.sum()), "label": (f"Combined {m.lower()} of these {n}" if limited else f"Total {m.lower()}"),
                              "note": ("not the company total" if limited else f"across {n} {human(c['x']).lower()} values"), "tone": "neutral"})
                cards.append({"value": str(df.loc[i, c["x"]])[:20], "label": f"Top {human(c['x']).lower()}",
                              "note": f"{v.max() / v.sum() * 100:.0f}% of {'these ' + str(n) if limited else 'the total'} ({fmt.num(v.max())})", "tone": "neutral"})
            else:
                cards.append({"value": fmt.num(v.max()), "label": f"Highest: {str(df.loc[i, c['x']])[:16]}", "note": m, "tone": "neutral"})
    return cards[:4]


def render_focused(path, report: dict, model: dict) -> None:
    st = styles()
    fmt: Fmt = model["fmt"]
    doc, canvas_cls = _doc(path, model["title"], _footer_text(model))
    s = _header(model["title"], model["sources"], None, st)
    s += [section(1, "Answer", st)]
    ans = [ln for ln in str(report.get("answer", "")).split("\n") if ln.strip()]
    if ans:
        s.append(callout("<br/>".join(esc(x) for x in ans[:4]), "KEY FINDING", st))
    k = _focused_kpis(report, fmt)
    if k:
        s += [Spacer(1, 10), kpi_grid(k, st, per=min(4, len(k)))]
    q = (report.get("quality") or {}).get("issues", []) or []
    charts = _pick_charts(report)
    blocks = []
    for c in charts:
        png = chart_png(c, fmt)
        if png:
            what, why = _explain_chart(c, _additive(report), fmt, report.get('sql'))
            blocks.append(KeepTogether([Image(io.BytesIO(png), width=CHART_W, height=CHART_H, hAlign="CENTER"),
                                        Paragraph(f"<b>What it shows.</b> {esc(what)}" + (f" <b>Why it matters.</b> {esc(why)}" if why else ""), st["cap"])]))
    if blocks:
        s += [CondPageBreak(5 * cm)] + _open(section(2, "What the data shows", st), blocks)
    cols, rws = report.get("result_columns") or [], report.get("result_rows") or []
    if cols and rws:
        shown = rws[:15]
        num = [all((isinstance(r.get(c), (int, float)) and not isinstance(r.get(c), bool)) or r.get(c) is None for r in shown) for c in cols]
        rows = []
        for r in shown:
            rows.append([(f"{r.get(c):,.2f}" if isinstance(r.get(c), float) else f"{r.get(c):,}" if isinstance(r.get(c), int) and not isinstance(r.get(c), bool) else ("" if r.get(c) is None else str(r.get(c))[:30])) for c in cols])
        s.append(KeepTogether([Paragraph("Results", st["h2"]), data_table([human(c) for c in cols], rows, [max(2.2, min(7.0, 1.2 + max(len(human(c)), *(len(x[i]) for x in rows)) * 0.2)) for i, c in enumerate(cols)],
                                                                      st, right={i for i, n in enumerate(num) if n})]))
        if len(rws) > len(shown):
            s.append(Paragraph(f"Showing {len(shown)} of {len(rws):,} rows. The full result is in the Excel export.", st["small"]))
    qi = [i for i in q if i.get("type") != "outliers"]
    if qi:
        s += [CondPageBreak(4 * cm)] + _open(section(3, "Data quality", st), [data_table(["Issue", "Column"], [[str(i.get("message", i.get("type", ""))), str(i.get("column") or "-")] for i in qi], [11.0, 6.4], st)])
    if report.get("recommendations") and report.get("insights"):
        pass  # question reports carry no evidence-backed prioritised actions; they are produced by the full business review
    cites = report.get("citations") or []
    if cites:
        s += [section(4, "Document citations", st)] + [Paragraph(f"[{esc(c['source'])} · chunk {c['chunk']}] {esc(c['snippet'][:300])}", st["small"]) for c in cites]
    # appendix
    s += [PageBreak(), section("", "Technical appendix", st)]
    v = report.get("validation") or {}
    if v.get("total"):
        s += [Paragraph("Evidence verification", st["h2"]), Paragraph(f"{v['passed']} of {v['total']} calculations were independently recomputed from the raw data and matched. This confirms the arithmetic, not that the business conclusion is correct.", st["body"])]
    ins = [i for i in report.get("insights", []) if i.get("kind") not in ("sql",)]
    if ins:
        s += [Paragraph("Findings", st["h2"]), data_table(["Finding", "Calculation verified"], [[i["text"], "Yes" if i.get("verified") else "No"] for i in ins], [14.0, 3.4], st)]
    if report.get("sql"):
        s += [Paragraph("Query used", st["h2"]), Paragraph(esc(report["sql"]).replace("\n", "<br/>"), st["mono"])]
    doc.build(s, canvasmaker=canvas_cls)


# ----------------------------------------------------------------------------- entry point
def render_pdf(path, report: dict, df: pd.DataFrame | None = None, dataset_name: str | None = None, mode: str | None = None) -> dict:
    """Render `report` to `path`. Returns the model (useful for tests). A dataframe enables the full business review."""
    model = build_business_report(report, df, dataset_name, mode)
    if model["mode"] == "full":
        render_full(path, model)
    else:
        render_focused(path, report, model)
    return model
