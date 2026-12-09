"""Step 7.1: the finished memo as HTML with charts, and as a PDF.

    python -m src.cli render INFY        (results/INFY/memo.html and memo.pdf)
    python -m src.cli render-all

Reads only results/<T>/memo.md and facts.json, so it needs no data/ folder
and no AI call. Every number on a chart is a fact from facts.json, and its
labels use the facts' display strings, so the charts and the text agree.
"""
import base64
import io
import json
import pathlib
import re
import shutil
import subprocess

import jinja2
import markdown as md
import matplotlib
import matplotlib.ticker

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402  (after the backend is set)

import yaml  # noqa: E402

from src import config  # noqa: E402

TEMPLATES = config.PROJECT_ROOT / "templates"
PILLARS = [("growth", "Growth"), ("quality", "Quality"),
           ("balance_sheet", "Balance sheet"), ("valuation", "Valuation"),
           ("red_flags", "Red flags")]


def load_settings():
    path = config.PROJECT_ROOT / "config" / "render.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


# The years a per-year fact exists for, oldest first: "revenue" ->
# ["FY22", ..., "FY26"] from the ids revenue_fy22 ... revenue_fy26.
def fact_years(facts, prefix):
    years = sorted(int(m.group(1)) for k in facts
                   if (m := re.fullmatch(rf"{prefix}_fy(\d\d)", k)))
    return [f"FY{y:02d}" for y in years]


def series(facts, prefix, years):
    return [facts.get(f"{prefix}_{y.lower()}", {}).get("value") for y in years]


def style_axes(ax, colors):
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(colors["grid"])
    ax.tick_params(colors=colors["text_secondary"], labelsize=8, length=0)
    ax.grid(axis="y", color=colors["grid"], linewidth=0.8)
    ax.set_axisbelow(True)


def new_figure(settings, height=None):
    c = settings["chart"]
    return plt.subplots(figsize=(c["width_in"], height or c["height_in"]),
                        dpi=c["dpi"])


def to_png(fig):
    buffer = io.BytesIO()
    fig.savefig(buffer, format="png", bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


# Chart 1: revenue and net profit by year, grouped bars on one ₹ crore axis
# (same unit, so one axis); the latest year carries its display strings.
def revenue_profit_chart(facts, settings):
    years = fact_years(facts, "revenue")
    if not years:
        return None
    colors = settings["chart"]["colors"]
    revenue, profit = series(facts, "revenue", years), series(facts, "net_profit", years)
    fig, ax = new_figure(settings)
    x = range(len(years))
    width = 0.38
    ax.bar([i - width / 2 - 0.01 for i in x], [v or 0 for v in revenue], width,
           color=colors["series_1"], label="Revenue")
    ax.bar([i + width / 2 + 0.01 for i in x], [v or 0 for v in profit], width,
           color=colors["series_2"], label="Net profit")
    ax.set_xticks(list(x), years)
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(
        lambda v, _: f"{v:,.0f}"))
    ax.set_ylabel("₹ crore", fontsize=8, color=colors["text_secondary"])
    style_axes(ax, colors)
    ax.set_ylim(top=max(v or 0 for v in revenue) * 1.2)
    ax.legend(frameon=False, fontsize=7.5, loc="upper left", ncol=2)
    last = years[-1].lower()
    caption = (f"Revenue and net profit, {years[0]}-{years[-1]}. "
               f"{years[-1]}: revenue {facts[f'revenue_{last}']['display']}, "
               f"net profit {facts[f'net_profit_{last}']['display']}.")
    return {"png": to_png(fig), "alt": "Revenue and net profit by year",
            "caption": caption}


# Chart 2: EBITDA margin and net margin by year, two lines on one % axis.
def margin_chart(facts, settings):
    years = fact_years(facts, "ebitda_margin")
    if not years:
        return None
    colors = settings["chart"]["colors"]
    fig, ax = new_figure(settings)
    for prefix, name, color in (("ebitda_margin", "EBITDA margin", "series_1"),
                                ("net_margin", "Net margin", "series_2")):
        ax.plot(years, series(facts, prefix, years), color=colors[color],
                linewidth=2, marker="o", markersize=4, label=name)
    ax.set_ylim(bottom=0)
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(
        lambda v, _: f"{v:.0f}%"))
    style_axes(ax, colors)
    ax.legend(frameon=False, fontsize=8, loc="lower left", ncol=2)
    last = years[-1].lower()
    caption = (f"Margins, {years[0]}-{years[-1]}. {years[-1]}: EBITDA margin "
               f"{facts[f'ebitda_margin_{last}']['display']}, net margin "
               f"{facts[f'net_margin_{last}']['display']}.")
    return {"png": to_png(fig), "alt": "EBITDA and net margin by year",
            "caption": caption}


# Chart 3: the DCF bear-to-bull range as a band, the base case as a marker,
# the share price as a vertical line, and the sum-of-the-parts value when
# the company has one (LT). Values sit in the legend, not on the band, so
# they cannot collide when the range is narrow.
def valuation_chart(facts_doc, settings):
    locked = facts_doc["locked"]
    shown = locked.get("display", {})
    bear, base, bull = (locked.get(k) for k in
                        ("fair_value_bear", "fair_value_base", "fair_value_bull"))
    price = locked.get("price")
    if None in (bear, base, bull, price):
        return None
    colors = settings["chart"]["colors"]
    sotp = facts_doc["facts"].get("sotp_value_base")
    fig, ax = new_figure(settings)
    ax.barh([0], [bull - bear], left=bear, height=0.45, color=colors["range"],
            label=f"DCF range {shown.get('fair_value_bear')} to "
                  f"{shown.get('fair_value_bull')}")
    ax.plot([base], [0], marker="D", markersize=8, color=colors["series_1"],
            markeredgecolor="white", markeredgewidth=2, linestyle="none",
            label=f"DCF base case {shown.get('fair_value_base')}")
    if sotp:
        ax.plot([sotp["value"]], [0], marker="o", markersize=8,
                color=colors["series_2"], markeredgecolor="white",
                markeredgewidth=2, linestyle="none",
                label=f"Sum of the parts {sotp['display']}")
    ax.axvline(price, ymax=0.62, color=colors["text_primary"], linewidth=1.5,
               label=f"Share price {shown.get('price')}")
    ax.set_yticks([])
    ax.set_ylim(-0.5, 1.5)
    ax.set_xlim(0, max(bull, price, sotp["value"] if sotp else 0) * 1.08)
    ax.xaxis.set_major_locator(matplotlib.ticker.MaxNLocator(5))
    ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(
        lambda v, _: f"₹{v:,.0f}"))
    style_axes(ax, colors)
    ax.grid(False)
    ax.legend(frameon=False, fontsize=7.5, loc="upper left", ncol=1)
    caption = ("DCF fair value range against the share price"
               + (", with the sum-of-the-parts value behind the headline "
                  "upside" if sotp else "")
               + ". The DCF is deliberately conservative and is one of four "
                 "valuation signals.")
    return {"png": to_png(fig), "alt": "DCF fair value range against the price",
            "caption": caption}


# Chart 4: the five pillar scores out of 10, one series of horizontal bars,
# each labelled with its display string.
def pillar_chart(facts, settings):
    rows = [(name, facts[f"score_{key}"]) for key, name in PILLARS
            if f"score_{key}" in facts]
    if not rows:
        return None
    colors = settings["chart"]["colors"]
    fig, ax = new_figure(settings)
    names = [name for name, _ in rows][::-1]
    values = [fact["value"] for _, fact in rows][::-1]
    labels = [fact["display"] for _, fact in rows][::-1]
    ax.barh(names, values, height=0.55, color=colors["series_1"])
    for i, (value, label) in enumerate(zip(values, labels)):
        ax.annotate(label, (value, i), xytext=(4, 0), textcoords="offset points",
                    va="center", fontsize=8, color=colors["text_primary"])
    ax.set_xlim(0, 11)
    ax.set_xticks([0, 2, 4, 6, 8, 10])
    style_axes(ax, colors)
    ax.grid(axis="y", visible=False)
    ax.grid(axis="x", color=colors["grid"], linewidth=0.8)
    overall = facts.get("score_overall", {}).get("display")
    caption = "Pillar scores out of 10" + (f"; overall {overall}." if overall
                                          else ".")
    return {"png": to_png(fig), "alt": "Pillar scores", "caption": caption}


def charts(facts_doc, settings):
    facts = facts_doc["facts"]
    made = [revenue_profit_chart(facts, settings), margin_chart(facts, settings),
            valuation_chart(facts_doc, settings), pillar_chart(facts, settings)]
    return [c for c in made if c]


# Splits the memo Markdown before the heading the charts go in front of;
# without that heading the charts go at the end.
def split_memo(memo_md, heading):
    marker = f"\n## {heading}"
    at = memo_md.find(marker)
    return (memo_md, "") if at < 0 else (memo_md[:at], memo_md[at:])


def to_html_fragment(text):
    return md.markdown(text, extensions=["tables"])


def render_html(memo_md, facts_doc, settings=None):
    settings = settings or load_settings()
    before, after = split_memo(memo_md, settings["charts_before_heading"])
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(TEMPLATES),
                             autoescape=jinja2.select_autoescape(["html"]))
    title = f"{facts_doc.get('company_name', '')} ({facts_doc.get('ticker', '')})"
    return env.get_template("memo.html.j2").render(
        title=title, before=to_html_fragment(before),
        after=to_html_fragment(after), charts=charts(facts_doc, settings),
        colors=settings["chart"]["colors"])


class PdfUnavailable(RuntimeError):
    pass


def pdf_with_weasyprint(html_path, pdf_path, settings):
    try:
        import weasyprint
    except (ImportError, OSError) as error:   # OSError: no GTK/Pango libraries
        raise PdfUnavailable(f"WeasyPrint unavailable: {str(error).splitlines()[0]}")
    weasyprint.HTML(filename=str(html_path)).write_pdf(str(pdf_path))


def find_browser(candidates):
    for name in candidates:
        if pathlib.Path(name).exists():
            return name
    for name in ("chromium", "chromium-browser", "google-chrome", "chrome",
                 "msedge"):
        if shutil.which(name):
            return shutil.which(name)
    return None


def pdf_with_browser(html_path, pdf_path, settings):
    browser = find_browser(settings["pdf"]["browser_candidates"])
    if not browser:
        raise PdfUnavailable("no Chrome, Edge or Chromium found")
    if pdf_path.exists():
        pdf_path.unlink()
    subprocess.run([browser, "--headless", "--disable-gpu",
                    "--no-pdf-header-footer", "--print-to-pdf-no-header",
                    f"--print-to-pdf={pdf_path.resolve()}",
                    pathlib.Path(html_path).resolve().as_uri()],
                   capture_output=True,
                   timeout=settings["pdf"]["browser_timeout_seconds"])
    if not pdf_path.exists() or pdf_path.stat().st_size == 0:
        raise PdfUnavailable(f"{pathlib.Path(browser).name} wrote no PDF")


ENGINES = {"weasyprint": pdf_with_weasyprint, "browser": pdf_with_browser}


# Tries each configured engine in order; returns the name of the one that
# worked, or raises PdfUnavailable listing why each failed.
def write_pdf(html_path, pdf_path, settings=None):
    settings = settings or load_settings()
    reasons = []
    for name in settings["pdf"]["engines"]:
        try:
            ENGINES[name](pathlib.Path(html_path), pathlib.Path(pdf_path), settings)
            return name
        except PdfUnavailable as error:
            reasons.append(str(error))
    raise PdfUnavailable("; ".join(reasons))


# Renders results/<T>/memo.html and memo.pdf; returns (html path, pdf path
# or None, the PDF engine or the reason there is no PDF).
def render_company(ticker, results_dir=None, pdf=True):
    folder = pathlib.Path(results_dir or config.PROJECT_ROOT / "results") / ticker
    memo_md = (folder / "memo.md").read_text(encoding="utf-8")
    facts_doc = json.loads((folder / "facts.json").read_text(encoding="utf-8"))
    settings = load_settings()
    html_path = folder / "memo.html"
    html_path.write_text(render_html(memo_md, facts_doc, settings),
                         encoding="utf-8")
    if not pdf:
        return html_path, None, "PDF not requested"
    pdf_path = folder / "memo.pdf"
    try:
        return html_path, pdf_path, write_pdf(html_path, pdf_path, settings)
    except PdfUnavailable as error:
        return html_path, None, str(error)
