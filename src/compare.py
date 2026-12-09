"""Chatbot comparison: how does a general chatbot's memo compare with ours?

    python -m src.compare prompt INFY              (the prompt to paste)
    python -m src.compare check INFY comparison/chatbot_infy.md

No model is called. A person pastes the prompt into a chatbot and saves its
answer as a file; `check` compares every number in that answer with the
facts file and writes comparison/report_<T>.md. Nothing in the report is
invented: an answer that is not on disk cannot be checked.
"""
import argparse
import json
import pathlib
import re
import sys

import yaml

from src import config, narrative

COMPARISON = config.PROJECT_ROOT / "comparison"
URL = re.compile(r"\]\([^)]*\)|https?://\S+")
VERDICT = re.compile(r"\b(BUY|HOLD|SELL|AVOID|ACCUMULATE|REDUCE)\b", re.I)
UNIT_OF = {"%": "%", "per cent": "%", "x": "x", "cr": "Rs cr", "days": "days",
           "pts": "pts", "percentage points": "pts"}


def load_settings():
    path = config.PROJECT_ROOT / "config" / "comparison.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def build_prompt(facts_doc, settings=None):
    settings = settings or load_settings()
    return settings["prompt"].format(
        company=facts_doc["company_name"], ticker=facts_doc["ticker"],
        date=facts_doc["locked"].get("price_as_of") or facts_doc["generated_on"])


# The fact unit a written number stands for: its own unit, ₹ alone for a
# per-share rupee figure, a crore scale word for ₹ crore. None = bare number.
def written_unit(number):
    if number["unit"]:
        return UNIT_OF.get(number["unit"])
    if number.get("scale"):
        return "Rs cr"
    return "Rs" if number["rupee"] else None


# Every number in the answer, using the narrative checker's reader (years, FY
# labels and dates are not numbers), with link targets masked and "lakh cr"
# turned into crore: value x scale, with the precision scaled with it.
def read_numbers(text, settings=None):
    settings = settings or load_settings()
    scan = narrative.mask(text, [m.span() for m in URL.finditer(text)])
    numbers = narrative.find_numbers(scan, config.load_narrative())
    for n in numbers:
        tail = scan[n["start"] + len(n["text"]):][:14].lower()
        n["scale"] = None
        for word, factor in sorted(settings["scales"].items(),
                                   key=lambda kv: -len(kv[0])):
            if tail.lstrip().startswith(word) and not n["unit"] and n["rupee"]:
                n["scale"] = factor
                break
        line_start = text.rfind("\n", 0, n["start"]) + 1
        line_end = text.find("\n", n["start"])
        n["context"] = text[line_start:line_end if line_end >= 0 else None].strip()
    return numbers


# A number matches a fact when the units agree and the fact, in the number's
# own units, is within half of the last digit written: "31.2%" matches 31.21
# and "₹5.06 lakh cr" matches anything from ₹5,05,500 cr to ₹5,06,500 cr.
# Signs are ignored ("net cash of ₹13,025 cr" is net debt of -13,025).
def matches(number, fact):
    unit = written_unit(number)
    if unit is None or fact.get("unit") != unit:
        return False
    scale = number.get("scale") or 1
    tolerance = 0.5 * 10 ** -number["decimals"] * scale
    return abs(abs(fact["value"]) - number["value"] * scale) <= tolerance + 1e-9


PHRASE_END = re.compile(r"\||·|;|\n\s*\n|[.!?](?=\s)|\n(?=\s*[-*|#])")


# The phrase a number sits in: between separators (table cell bars, middle
# dots, semicolons, sentence ends, blank lines, list items), and the label of
# its table row when it is in a table. Returns (phrase start, phrase, row).
def phrase_of(text, start):
    left = max((m.end() for m in PHRASE_END.finditer(text, 0, start)), default=0)
    right = next((m.start() for m in PHRASE_END.finditer(text, start)), len(text))
    line_start = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", start)
    line = text[line_start:line_end if line_end >= 0 else None]
    row = ""
    if line.lstrip().startswith("|"):
        cells = line.strip().strip("|").split("|")
        row = cells[0].strip() if cells else ""
    return left, text[left:right], row


def has_word(phrase, word):
    return re.search(rf"(?<![\w/]){re.escape(word)}(?![\w/])", phrase) is not None


# The id a headline name stands for: "_latest" becomes the year named in the
# phrase (FY24) when the facts file has it, else the latest year on file.
def resolve(name, phrase, facts):
    if not name.endswith("_latest"):
        return name if name in facts else None
    stem = name[:-len("_latest")]
    for year in re.findall(r"FY(\d\d)", phrase, re.I):
        if f"{stem}_fy{year}" in facts:
            return f"{stem}_fy{year}"
    years = sorted(k for k in facts if re.fullmatch(rf"{stem}_fy\d\d", k))
    return years[-1] if years else None


# The headline fact a number is about: a headline word in the `window_chars`
# before it in the same phrase (closest first), or in its table row label;
# only facts whose unit fits the number. None when no headline word applies.
def headline_fact(number, text, facts, settings):
    left, phrase, row = phrase_of(text, number["start"])
    before = text[max(left, number["start"] - settings["window_chars"]):
                  number["start"]].lower()
    found = []
    for name, words in settings["headline"].items():
        for word in words:
            at = before.rfind(word)
            if at >= 0 and has_word(before, word):
                found.append((len(before) - at, name))
            elif has_word(row.lower(), word):
                found.append((10_000, name))
    for _, name in sorted(found):
        fact_id = resolve(name, phrase, facts)
        if fact_id and facts[fact_id].get("unit") == written_unit(number):
            return fact_id
    return None


# Whether a phrase is about another period, a forecast or a condition.
def skipped(phrase, row, settings):
    text = f"{row} {phrase}".lower()
    return any(has_word(text, w) for w in settings["skip_words"])


# Classifies every number: "matched" or "differs" (compared with the headline
# fact it is about), "not compared" (no headline word, or a phrase about
# another period or a condition), or "bare" (no unit, so not checkable).
def classify(text, facts_doc, settings=None):
    settings = settings or load_settings()
    facts = facts_doc["facts"]
    rows = []
    for n in read_numbers(text, settings):
        shown = n["text"] + (" lakh cr" if (n.get("scale") or 1) > 1 else "")
        row = {"number": shown, "context": n["context"]}
        left, phrase, table_row = phrase_of(text, n["start"])
        if written_unit(n) is None:
            row["status"] = "bare"
        elif skipped(phrase, table_row, settings):
            row["status"] = "not compared"
        elif fact_id := headline_fact(n, text, facts, settings):
            fact = facts[fact_id]
            ours = abs(fact["value"])
            gap = (n["value"] * (n.get("scale") or 1) - ours) / ours if ours else 0.0
            row.update(status="matched" if matches(n, fact) else "differs",
                       fact=fact_id, ours=fact["display"], gap=gap)
        else:
            row["status"] = "not compared"
        rows.append(row)
    return rows


# The answer's recommendation: the word after "Recommendation", or else the
# first verdict word in the text.
def chatbot_verdict(text):
    m = re.search(r"recommendation\W+(\w+)", text, re.I)
    if m and VERDICT.fullmatch(m.group(1)):
        return m.group(1).capitalize()
    m = VERDICT.search(text)
    return m.group(1).capitalize() if m else None


def short(text, width=110):
    text = re.sub(r"\s+", " ", text)
    return text if len(text) <= width else text[:width - 1] + "…"


def report(ticker, answer_path, facts_doc, rows, verdict):
    locked = facts_doc["locked"]
    counts = {s: sum(1 for r in rows if r["status"] == s)
              for s in ("matched", "differs", "not compared", "bare")}
    compared = counts["matched"] + counts["differs"]
    lines = [f"# Chatbot comparison: {facts_doc['company_name']} ({ticker})", "",
             f"Answer checked: `{pathlib.Path(answer_path).name}`, pasted from a "
             "chatbot by a person. No model was called to make this report.", "",
             "| | This project | Chatbot |", "|---|---|---|",
             f"| Verdict | {locked['verdict']} | {verdict or 'not found'} |",
             f"| Price | {locked['display']['price']} ({locked['price_as_of']}) | in the table below |",
             f"| Base-case fair value | {locked['display']['fair_value_base']} (DCF) | in the table below |",
             "", "## Numbers in the answer", "",
             f"{len(rows)} numbers read. {compared} were compared with this "
             "project's figure for the same headline metric (price, market cap, "
             "fair value, revenue, profit, EPS, margins, ROE, ROCE, debt, cash "
             "flow, P/E, dividend yield, growth rates).", "",
             f"* **Same as ours** at the precision written: {counts['matched']}",
             f"* **Different from ours:** {counts['differs']}",
             f"* **Not compared:** {counts['not compared']} (no headline metric "
             "named, or about another period, a forecast or a condition: TTM, "
             "quarters, guidance, targets)",
             f"* **Bare numbers** (no unit): {counts['bare']}", "",
             "A difference is not automatically an error. Price dates, periods "
             "and definitions differ (basic against our EPS, ROE on average or "
             "closing equity), and a fair value depends on the model. Each is a "
             "line to check by hand.", "",
             "| Chatbot | This project | Fact | Gap | Line |",
             "|---|---|---|---:|---|"]
    for r in rows:
        if r["status"] in ("matched", "differs"):
            gap = "same" if r["status"] == "matched" else f"{r['gap']:+.1%}"
            lines.append(f"| {r['number']} | {r['ours']} | `{r['fact']}` | {gap} | "
                         f"{short(r['context']).replace('|', '/')} |")
    return "\n".join(lines) + "\n", counts


def facts_for(ticker):
    path = config.PROJECT_ROOT / "results" / ticker / "facts.json"
    return json.loads(path.read_text(encoding="utf-8"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prompt")
    p.add_argument("ticker")
    c = sub.add_parser("check")
    c.add_argument("ticker")
    c.add_argument("answer")
    args = parser.parse_args(argv)
    ticker = args.ticker.upper()
    facts_doc = facts_for(ticker)
    COMPARISON.mkdir(exist_ok=True)
    if args.command == "prompt":
        text = build_prompt(facts_doc)
        (COMPARISON / f"prompt_{ticker.lower()}.txt").write_text(text + "\n",
                                                                 encoding="utf-8")
        print(text)
        print(f"\nSaved to comparison/prompt_{ticker.lower()}.txt. Paste it into a "
              f"chatbot and save the answer as comparison/chatbot_{ticker.lower()}.md.")
        return 0
    answer = pathlib.Path(args.answer)
    if not answer.exists():
        print(f"No answer at {answer}: paste the chatbot's answer there first.")
        return 1
    text = answer.read_text(encoding="utf-8")
    rows = classify(text, facts_doc)
    body, counts = report(ticker, answer, facts_doc, rows, chatbot_verdict(text))
    out = COMPARISON / f"report_{ticker.lower()}.md"
    out.write_text(body, encoding="utf-8")
    print(f"{ticker}: {sum(counts.values())} numbers - {counts['matched']} same as "
          f"ours, {counts['differs']} different, {counts['not compared']} not "
          f"compared, {counts['bare']} bare. Report: "
          f"{out.relative_to(config.PROJECT_ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
