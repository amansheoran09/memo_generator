"""Everything the Streamlit app does that is not drawing: reading the cached
results, re-running valuation and verdict, and storing section feedback.

Kept out of app.py so it can be tested without Streamlit.
"""
import datetime as dt
import json
import pathlib
import re

import yaml

from src import config

RESULTS = config.PROJECT_ROOT / "results"
DATA = config.PROJECT_ROOT / "data"
AI_SECTIONS = ["Thesis", "Business", "Growth", "Quality and returns",
               "Balance sheet and cash", "Valuation", "Risks"]


def load_settings():
    path = config.PROJECT_ROOT / "config" / "app.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


# Companies with a finished memo in results/, in companies.yaml order.
def companies(results_dir=RESULTS):
    results_dir = pathlib.Path(results_dir)
    ordered = list(config.load_companies().keys())
    found = {p.name for p in results_dir.iterdir()
             if (p / "memo.md").exists()} if results_dir.exists() else set()
    return [t for t in ordered if t in found] + sorted(found - set(ordered))


def read_json(path, default=None):
    path = pathlib.Path(path)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


# Everything cached for one company: memo text and HTML, facts, checks, the
# narrative log and the PDF path (None where a file is missing).
def load_result(ticker, results_dir=RESULTS):
    folder = pathlib.Path(results_dir) / ticker
    html = folder / "memo.html"
    pdf = folder / "memo.pdf"
    log = folder / "log.jsonl"
    return {
        "memo_md": (folder / "memo.md").read_text(encoding="utf-8"),
        "memo_html": html.read_text(encoding="utf-8") if html.exists() else None,
        "facts": read_json(folder / "facts.json", {}),
        "checks": read_json(folder / "checks.json", []),
        "log": ([json.loads(line) for line in
                 log.read_text(encoding="utf-8").splitlines() if line.strip()]
                if log.exists() else []),
        "pdf": pdf if pdf.exists() else None,
        "facts_path": folder / "facts.json",
    }


# The facts file as table rows, for the Workings tab.
def facts_rows(facts_doc):
    return [{"id": key, "label": f.get("label"), "period": f.get("period", ""),
             "shown as": f.get("display"), "formula": f.get("formula", ""),
             "source": f.get("source", ""), "note": f.get("note", "")}
            for key, f in facts_doc.get("facts", {}).items()]


def flag_rows(facts_doc):
    return [{"test": f["name"], "result": f["status"], "severity": f["severity"],
             "reason": f["reason"]} for f in facts_doc.get("flags", [])]


# The text of each AI-written section of a memo, by its title, without its
# heading (what the Feedback tab rates and edits).
def memo_sections(memo_md):
    parts = re.split(r"^## (.+)$", memo_md, flags=re.M)
    found = dict(zip(parts[1::2], (p.strip() for p in parts[2::2])))
    return {title: found[title] for title in AI_SECTIONS if title in found}


# Whether the git-ignored data cache needed to re-run the valuation exists.
def has_local_data(ticker, data_dir=DATA):
    return (pathlib.Path(data_dir) / ticker / "clean" / "financials.json").exists()


# The slider starting points: the company's own base-case discount rate (from
# the facts file) and the configured terminal growth and growth cap.
def slider_defaults(facts_doc):
    valuation = config.load_assumptions()["valuation"]
    rate = facts_doc.get("facts", {}).get("discount_rate", {}).get("value")
    return {"discount_rate": rate / 100 if rate is not None else 0.12,
            "terminal_growth": valuation["terminal_growth"],
            "growth_cap": valuation["growth_cap"]}


# Re-runs Steps 2 to 5 from the local cache with the slider values and
# returns what the header would say. No AI call is involved.
def rerun(ticker, discount_rate, terminal_growth, growth_cap):
    from src.cli import analyse

    bundle = analyse(ticker, overrides={"discount_rate": discount_rate,
                                        "terminal_growth": terminal_growth,
                                        "growth_cap": growth_cap})
    card, valued = bundle["scorecard"], bundle["valuation"]
    bear, base, bull = valued.fair_value_range()
    base_case = valued.base()
    return {"verdict": card.verdict, "overall": card.overall,
            "upside": card.upside, "upside_source": card.upside_source,
            "verdict_reason": card.verdict_reason,
            "fair_value_bear": bear, "fair_value_base": base,
            "fair_value_bull": bull, "price": valued.current_price,
            "discount_rate": base_case.discount_rate if base_case else None,
            "terminal_growth": base_case.terminal_growth if base_case else None,
            "pillars": {p.name: p.score for p in card.pillars}}


# The rows of checks.json, for the Logs tab.
def check_rows(checks):
    return [{"section": c["section"], "source": c["source"],
             "attempts": c["attempts"], "numbers checked": c["numbers_checked"],
             "unverified": c["unverified_numbers"],
             "problems": "; ".join(p for attempt in c["problems_by_attempt"]
                                   for p in attempt)} for c in checks]


def feedback_file(ticker, folder=None):
    folder = pathlib.Path(folder or config.PROJECT_ROOT / load_settings()["feedback_dir"])
    return folder / f"{ticker}.jsonl"


# Appends one rating (1-5) and, if the text was changed, both versions.
def save_feedback(ticker, section, rating, original, edited, folder=None,
                  now=None):
    if not 1 <= int(rating) <= 5:
        raise ValueError("rating must be 1 to 5")
    path = feedback_file(ticker, folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {"time": (now or dt.datetime.now()).isoformat(timespec="seconds"),
             "ticker": ticker, "section": section, "rating": int(rating),
             "original": original,
             "edited": edited if edited.strip() != original.strip() else None}
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def load_feedback(ticker, folder=None):
    path = feedback_file(ticker, folder)
    if not path.exists():
        return []
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]


# Average rating per day: mean of every rating given that day.
def rating_trend(entries):
    days = {}
    for entry in entries:
        days.setdefault(entry["time"][:10], []).append(entry["rating"])
    return {day: sum(r) / len(r) for day, r in sorted(days.items())}
