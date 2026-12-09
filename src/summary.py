"""Summary of the narrative checks for every company, and the published results.

    python -m src.summary            (prints the table, writes results/)

Reads data/<T>/narrative/checks.json (written by `narrate`) and copies each
company's memo.md, checks.json, log.jsonl and facts.json into results/<T>/, which is
committed so the Streamlit app and readers need no API call and no data/.
"""
import json
import pathlib
import shutil

from src import config

COMPANIES = ["INFY", "TCS", "HINDUNILVR", "NESTLEIND", "MARUTI", "EICHERMOT",
             "SUNPHARMA", "CIPLA", "LT", "BEL"]
SECTIONS = ["thesis", "business", "growth", "quality", "balance_sheet",
            "valuation", "risks"]


# One row per section from a checks.json list:
#   attempts   = drafts the checker read (1 = the first draft passed)
#   numbers    = numbers checked against the facts file
#   unverified = numbers that matched no cited fact (target 0)
#   fallback   = 1 when every attempt failed and the template text was used
def section_rows(checks):
    by_key = {c["section"]: c for c in checks}
    rows = []
    for key in SECTIONS:
        c = by_key.get(key)
        if c is None:
            continue
        rows.append({"section": key, "source": c["source"],
                     "attempts": c["attempts"],
                     "numbers": c["numbers_checked"],
                     "unverified": c["unverified_numbers"],
                     "fallback": int(c["source"] == "fallback")})
    return rows


# Totals over every company and section: sums of numbers, unverified and
# fallbacks; first_pass = sections whose first draft passed (attempts == 1
# and not a fallback).
def totals(table):
    rows = [r for company_rows in table.values() for r in company_rows]
    return {"sections": len(rows),
            "numbers": sum(r["numbers"] for r in rows),
            "unverified": sum(r["unverified"] for r in rows),
            "fallbacks": sum(r["fallback"] for r in rows),
            "first_pass": sum(1 for r in rows
                              if r["attempts"] == 1 and not r["fallback"])}


# The table as Markdown: one line per company and section.
def to_markdown(table):
    lines = ["| Company | Section | Attempts | Numbers checked | Unverified | Fallback |",
             "|---|---|---:|---:|---:|---:|"]
    for ticker, rows in table.items():
        for r in rows:
            lines.append(f"| {ticker} | {r['section']} | {r['attempts']} | "
                         f"{r['numbers']} | {r['unverified']} | "
                         f"{'yes' if r['fallback'] else 'no'} |")
    t = totals(table)
    lines += ["", f"Total: {t['sections']} sections, {t['numbers']} numbers "
                  f"checked, {t['unverified']} unverified, {t['fallbacks']} "
                  f"fallbacks; {t['first_pass']} sections passed on the "
                  f"first draft."]
    return "\n".join(lines) + "\n"


def build(data_dir=None, out_dir=None, companies=COMPANIES):
    data_dir = pathlib.Path(data_dir or config.PROJECT_ROOT / "data")
    out_dir = pathlib.Path(out_dir or config.PROJECT_ROOT / "results")
    table = {}
    for ticker in companies:
        narrative = data_dir / ticker / "narrative"
        checks_file = narrative / "checks.json"
        if not checks_file.exists():
            continue
        table[ticker] = section_rows(
            json.loads(checks_file.read_text(encoding="utf-8")))
        target = out_dir / ticker
        target.mkdir(parents=True, exist_ok=True)
        for source in (narrative / "memo.md", checks_file, narrative / "log.jsonl",
                       data_dir / ticker / "clean" / "facts.json"):
            if source.exists():
                shutil.copyfile(source, target / source.name)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "narrative_summary.md").write_text(to_markdown(table),
                                                  encoding="utf-8")
    return table


if __name__ == "__main__":
    print(to_markdown(build()))
