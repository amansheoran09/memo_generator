"""
Step 6.2-6.6: the AI narrative, and the checks that keep it honest.

The AI writes one memo section per call from a subset of the facts file. Every
answer goes through four checks before it is used:

  numbers    (6.3) every number carries a [fact_id] citation and matches the
             cited fact at the precision written; FY labels, years, dates and
             period lengths are the only numbers that need no citation
  citations  (6.4) every cited id exists and was given to this section
  lock       (6.5) no verdict words; the header, verdict and fair value are
             printed by code from the facts file's `locked` block
  style      (6.2) word limit, no hype words, every high-severity flag named

A failed answer is sent back with the problems listed, at most `max_retries`
times; after that the section is replaced by template sentences built from
the facts (which pass the same checks by construction). Every prompt, raw
answer and check result is logged (6.6). Citations become numbered footnotes.

Settings: config/narrative.yaml. The API key is never in code: the Anthropic
SDK reads it from the environment.
"""

import datetime as dt
import json
import pathlib
import re

from src import config
from src.facts import round_half_up

# ---------------------------------------------------------------------------
# Fact subsets (6.2)
# ---------------------------------------------------------------------------


# The facts one section may use: numeric facts and text facts whose ids fully
# match one of the section's patterns.
def select_facts(facts_doc, section):
    def matches(id_, patterns):
        return any(re.fullmatch(p, id_) for p in patterns)

    numeric = {k: v for k, v in facts_doc["facts"].items()
               if matches(k, section.get("facts", []))}
    text = {k: v for k, v in facts_doc["text"].items()
            if matches(k, section.get("text", []))}
    return numeric, text


# The names of the high-severity flags every memo must name ("Name: reason").
def must_mention_names(facts_doc):
    return [m.split(":")[0].strip() for m in facts_doc.get("must_mention", [])]


# ---------------------------------------------------------------------------
# The prompt (6.2)
# ---------------------------------------------------------------------------


SYSTEM_PROMPT = """\
You write one section of an equity research memo on an Indian listed company.
The reader is an investor who wants facts, not opinions. Follow every rule:

1. Use only numbers from the FACTS table. Copy each number exactly as its
   display string (for example ₹4,95,554 cr, 14%, 16.8x, 0.10x, 72 days).
2. Put the fact id in square brackets directly after every number, for
   example "ROE was 31.2% [roe_fy26] in FY26". Every number needs its own
   citation, except fiscal-year labels (FY26), calendar years, dates and
   period lengths (5-year, 3 years).
3. Do not calculate new numbers: no differences, ratios, sums, averages or
   unit conversions. If a comparison needs a number that is not in the
   table, make it in words, without a number.
4. Do not state or hint at a verdict or rating. Never use these words: {verdict_words}.
   The verdict and fair value are printed separately by code.
5. Neutral, plain language. Never use these words: {hype_words}.
6. Prose only: no headings, no bullet points, no bold. At most {words} words,
   not counting the citations.
7. If MUST MENTION lists any high-severity red flag, name each one.
8. TEXT facts are background. They may contain numbers; do not copy those.
   Only numbers from the FACTS table, with their ids, may appear.
"""


def fact_line(id_, fact):
    period = fact.get("period") or ""
    return f"{id_} | {fact['label']} | {period} | {fact['display']}"


# Returns (system, user) for one section. `feedback` is the list of problems
# with the previous draft, and `previous` that draft, on a retry.
def build_prompt(facts_doc, section, settings, feedback=None, previous=None):
    numeric, text = select_facts(facts_doc, section)
    system = SYSTEM_PROMPT.format(
        verdict_words=", ".join(settings["verdict_words"]),
        hype_words=", ".join(settings["hype_words"]),
        words=section["words"])
    lines = [f"COMPANY: {facts_doc['company_name']} ({facts_doc['ticker']})",
             f"SECTION: {section['title']}",
             f"WHAT TO COVER: {section['brief'].strip()}",
             f"WORD LIMIT: {section['words']}",
             "",
             "FACTS (id | label | period | display string to copy):"]
    lines += [fact_line(k, v) for k, v in numeric.items()]
    lines += ["", "TEXT (background only):"]
    lines += [f"{k}: {v}" for k, v in text.items()] or ["(none)"]
    names = must_mention_names(facts_doc) if section["key"] == "risks" else []
    lines += ["", "MUST MENTION: " + ("; ".join(names) if names else "(none)")]
    if feedback:
        lines += ["", "Your previous draft failed these checks:"]
        lines += [f"- {p}" for p in feedback]
        lines += ["", "Previous draft:", previous or "", "",
                  "Rewrite the whole section so that every check passes."]
    else:
        lines += ["", f"Write the {section['title']} section now."]
    return system, "\n".join(lines)


# ---------------------------------------------------------------------------
# The checks (6.3, 6.4, 6.5)
# ---------------------------------------------------------------------------


CITATION = re.compile(r"\[\s*([a-z0-9_]+(?:\s*,\s*[a-z0-9_]+)*)\s*\]")

# A written number with its optional rupee sign and unit. The unit is part of
# the token, so the "10" of "8.91/10" and the "cr" of "₹4,95,554 cr" are not
# separate numbers.
NUMBER = re.compile(
    r"(?<![\w.])(?P<sign>[-−–+])?(?P<rupee>₹\s?)?"
    r"(?P<num>(?:\d+(?:,\d{2,3})+|\d+)(?:\.\d+)?)"
    r"(?P<unit>%|x\b|/10\b|\s?cr\b|\s?pts\b|\s?points\b|\s?days\b"
    r"|\s?per\s?cent\b|\s?percentage points\b)?")

# Fact units each written unit may stand for. A bare number may cite any.
UNIT_FITS = {"%": {"%"}, "per cent": {"%"}, "x": {"x"}, "/10": {"score /10"},
             "cr": {"Rs cr"}, "pts": {"pts"}, "percentage points": {"pts"},
             "points": {"points", "pts"}, "days": {"days"}}

SENTENCE_END = re.compile(r"[.!?](?=\s|$)|\n\s*\n")


# Blanks out spans (keeping every other character's position) so later
# regexes do not see them.
def mask(text, spans):
    chars = list(text)
    for start, end in spans:
        chars[start:end] = " " * (end - start)
    return "".join(chars)


# The structural tokens: numbers that are not financial data.
def structural_spans(text, settings):
    spans = []
    for pattern in settings["structural_tokens"]:
        # a token never starts inside a bigger number ("1.4 years" is a fact)
        guarded = r"(?<![\d.,₹])" + pattern if not pattern.startswith("FY") else pattern
        spans += [m.span() for m in re.finditer(guarded, text)]
    return spans


# Every number in the text that needs a citation, with the citation that
# carries it: the first [..] after the number in the same sentence.
# Returns [{text, value, decimals, unit, rupee, start, ids}].
def find_numbers(text, settings):
    citations = [(m.start(), m.end(), [i.strip() for i in m.group(1).split(",")])
                 for m in CITATION.finditer(text)]
    scan = mask(text, [(s, e) for s, e, _ in citations])
    scan = mask(scan, structural_spans(scan, settings))
    ends = [m.start() for m in SENTENCE_END.finditer(scan)]
    found = []
    for m in NUMBER.finditer(scan):
        # a decimal point that ends a sentence is not part of the number
        digits = m.group("num").replace(",", "")
        decimals = len(digits.split(".")[1]) if "." in digits else 0
        unit = (m.group("unit") or "").strip()
        sentence_end = next((e for e in ends if e >= m.end()), len(text))
        ids = next((ids for s, _, ids in citations
                    if s >= m.end() and s <= sentence_end), None)
        found.append({"text": text[m.start():m.end()].strip(),
                      "value": float(digits), "decimals": decimals,
                      "unit": unit, "rupee": bool(m.group("rupee")),
                      "start": m.start(), "ids": ids})
    return found


# Does a written number match one fact? Compares absolute values, the fact
# rounded half-up to the decimals written ("31%" matches 31.21, "32%" does
# not), and checks the unit written fits the fact's unit.
def number_matches(number, fact):
    unit = fact["unit"]
    if number["unit"]:
        fits = UNIT_FITS.get(number["unit"], set())
        if unit not in fits:
            return False
    if number["rupee"] and unit not in ("Rs", "Rs cr"):
        return False
    if number["unit"] == "cr" and not number["rupee"] and unit != "Rs cr":
        return False
    rounded = round_half_up(abs(fact["value"]), number["decimals"])
    return rounded == round_half_up(number["value"], number["decimals"])


# 6.3 + 6.4: every number cited and matching; every cited id real and given
# to this section. Returns (problems, records), one record per number.
def check_numbers_and_citations(text, numeric, text_facts, all_ids, settings):
    problems, records = [], []
    for number in find_numbers(text, settings):
        record = {"number": number["text"], "cited": number["ids"]}
        if not number["ids"]:
            record["result"] = "uncited"
            problems.append(f"'{number['text']}' has no [fact_id] citation")
        else:
            facts = [numeric[i] for i in number["ids"] if i in numeric]
            if any(number_matches(number, f) for f in facts):
                record["result"] = "ok"
            else:
                record["result"] = "mismatch"
                shown = ", ".join(f"{i} = {numeric[i]['display']}"
                                  for i in number["ids"] if i in numeric)
                problems.append(f"'{number['text']}' does not match its "
                                f"citation [{', '.join(number['ids'])}]"
                                + (f" ({shown})" if shown else ""))
        records.append(record)
    for m in CITATION.finditer(text):
        for id_ in (i.strip() for i in m.group(1).split(",")):
            if id_ not in all_ids:
                problems.append(f"[{id_}] is not a fact id")
            elif id_ not in numeric and id_ not in text_facts:
                problems.append(f"[{id_}] was not among this section's facts")
    return problems, records


# 6.5: the narrative never states a verdict.
def check_lock(text, settings):
    found = []
    for word in settings["verdict_words"]:
        if re.search(rf"\b{re.escape(word)}\b", text, re.IGNORECASE):
            found.append(word)
    return [f"uses the verdict word '{w}' (the verdict is printed by code)"
            for w in found]


def without_citations(text):
    return CITATION.sub("", text)


def word_count(text):
    return len(without_citations(text).split())


# 6.2: word limit, no hype, every high-severity flag named, prose only.
def check_style(text, section, settings, must_mention=()):
    problems = []
    words = word_count(text)
    if words > section["words"]:
        problems.append(f"{words} words, over the limit of {section['words']}")
    for word in settings["hype_words"]:
        if re.search(rf"\b{re.escape(word)}\b", text, re.IGNORECASE):
            problems.append(f"uses the hype word '{word}'")
    for name in must_mention:
        if name.lower() not in text.lower():
            problems.append(f"does not name the high-severity flag '{name}'")
    if re.search(r"^\s*(#|[-*•]\s|\d+\.\s)", text, re.MULTILINE):
        problems.append("uses a heading or a list; prose only")
    if not text.strip():
        problems.append("is empty")
    return problems


# All the checks on one draft. Returns {passed, problems, numbers}.
def check_section(text, facts_doc, section, settings):
    numeric, text_facts = select_facts(facts_doc, section)
    all_ids = set(facts_doc["facts"]) | set(facts_doc["text"])
    problems, records = check_numbers_and_citations(
        text, numeric, text_facts, all_ids, settings)
    problems += check_lock(text, settings)
    names = must_mention_names(facts_doc) if section["key"] == "risks" else []
    problems += check_style(text, section, settings, names)
    return {"passed": not problems, "problems": problems, "numbers": records}


# ---------------------------------------------------------------------------
# The fallback (6.3): template sentences built from the facts
# ---------------------------------------------------------------------------


# The section's template sentences, each {id} replaced by "display [id]". A
# sentence whose facts are missing is dropped. The risks section also lists
# the flags by status, from the text facts.
def fallback_text(facts_doc, section):
    facts = facts_doc["facts"]
    sentences = []
    for template in section.get("fallback", []):
        ids = re.findall(r"\{(\w+)\}", template)
        if all(i in facts for i in ids):
            sentences.append(re.sub(
                r"\{(\w+)\}",
                lambda m: f"{facts[m.group(1)]['display']} [{m.group(1)}]",
                template))
    if section["key"] == "risks":
        triggered, clear = [], []
        for id_, words in facts_doc["text"].items():
            if id_.startswith("flag_"):
                status = re.search(r"\[(\w+), (\w+)\]", words)
                name = words.split(" [")[0]
                if status and status.group(1) == "triggered":
                    triggered.append(f"{name} ({status.group(2)} severity)")
                elif status and status.group(1) == "clear":
                    clear.append(name.lower())
        if triggered:
            sentences.insert(0, "Red-flag tests triggered: "
                             + ", ".join(triggered) + ".")
        else:
            sentences.insert(0, "No red-flag test was triggered.")
        if clear:
            sentences.append("Tests that were clear: " + ", ".join(clear) + ".")
    return " ".join(sentences)


# ---------------------------------------------------------------------------
# The AI model
# ---------------------------------------------------------------------------


class AnthropicWriter:
    """Calls Claude through the official SDK. The key comes from the
    environment (ANTHROPIC_API_KEY, or an `ant auth login` profile)."""

    def __init__(self, model_settings):
        import anthropic
        self.settings = model_settings
        self.client = anthropic.Anthropic()
        self.name = f"anthropic:{model_settings['name']}"

    # One call: returns the text of the answer, or "" if the model declined.
    def write(self, system, user):
        s = self.settings
        kwargs = dict(model=s["name"], max_tokens=s["max_tokens"],
                      system=system,
                      messages=[{"role": "user", "content": user}],
                      output_config={"effort": s["effort"]})
        if s.get("server_side_fallback"):
            response = self.client.beta.messages.create(
                betas=["server-side-fallback-2026-07-01"], fallbacks="default",
                **kwargs)
        else:
            response = self.client.messages.create(**kwargs)
        if response.stop_reason == "refusal":
            return ""
        return "".join(b.text for b in response.content if b.type == "text")


class FileWriter:
    """Reads answers from files instead of calling an API: for a model used
    through a chat window, pasted by hand. The answer to attempt n of a
    section is <folder>/<section key>.<n>.txt; a missing file is an empty answer,
    which fails the checks."""

    def __init__(self, folder):
        self.folder = pathlib.Path(folder)
        self.name = f"file:{self.folder.name}"
        self.calls = {}

    def write(self, system, user):
        key = self.section
        n = self.calls[key] = self.calls.get(key, 0) + 1
        path = self.folder / f"{key}.{n}.txt"
        return path.read_text(encoding="utf-8").strip() if path.exists() else ""


class ScriptedWriter:
    """Returns prepared answers in order (tests)."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.name = "scripted"

    def write(self, system, user):
        return self.answers.pop(0) if self.answers else ""


# The writer config/narrative.yaml asks for.
def make_writer(settings, answers_dir=None):
    if answers_dir:
        return FileWriter(answers_dir)
    provider = settings["model"]["provider"]
    if provider == "anthropic":
        return AnthropicWriter(settings["model"])
    raise ValueError(f"unknown narrative provider: {provider}")


# ---------------------------------------------------------------------------
# One section, with retries and the fallback (6.3, 6.6)
# ---------------------------------------------------------------------------


# Writes one section. Returns {key, title, text, source, attempts, log}, where
# source is "ai" (passed on attempt n) or "fallback".
def write_section(writer, facts_doc, section, settings):
    log, feedback, previous = [], None, None
    writer.section = section["key"]
    for attempt in range(1, settings["max_retries"] + 2):
        system, user = build_prompt(facts_doc, section, settings,
                                    feedback, previous)
        try:
            answer = writer.write(system, user).strip()
            error = None
        except Exception as exc:              # logged, then treated as empty
            answer, error = "", f"{type(exc).__name__}: {exc}"
        result = check_section(answer, facts_doc, section, settings)
        if error:
            result["problems"].insert(0, f"model call failed: {error}")
            result["passed"] = False
        log.append({"attempt": attempt, "writer": writer.name,
                    "time": dt.datetime.now().isoformat(timespec="seconds"),
                    "system": system, "prompt": user, "answer": answer,
                    "check": result})
        if result["passed"]:
            return {"key": section["key"], "title": section["title"],
                    "text": answer, "source": "ai", "attempts": attempt,
                    "log": log}
        feedback, previous = result["problems"], answer
    text = fallback_text(facts_doc, section)
    result = check_section(text, facts_doc, section, settings)
    log.append({"attempt": "fallback", "answer": text, "check": result})
    return {"key": section["key"], "title": section["title"], "text": text,
            "source": "fallback", "attempts": settings["max_retries"] + 1,
            "fallback_check": result, "log": log}


# ---------------------------------------------------------------------------
# The memo: locked header (6.5), sections, footnotes (6.4)
# ---------------------------------------------------------------------------


# The header, verdict and fair value, filled in by code from `locked`.
def locked_header(facts_doc):
    lock = facts_doc["locked"]
    shown = lock.get("display", {})
    lines = [f"# {lock['company_name']} ({lock['ticker']})", "",
             f"**Price:** {shown.get('price', 'n/m')} (as of {lock['price_as_of']})  ",
             f"**Verdict:** {lock['verdict']} (overall score "
             f"{shown.get('overall_score', 'n/m')})  ",
             f"**Fair value (DCF):** bear {shown.get('fair_value_bear', 'n/m')}"
             f" | base {shown.get('fair_value_base', 'n/m')}"
             f" | bull {shown.get('fair_value_bull', 'n/m')}  ",
             f"**Upside:** {lock['upside_label']}  ",
             f"**Why:** {lock['verdict_reason']}"]
    return "\n".join(lines)


# Replaces each [id, id] with footnote numbers [1, 2], numbering ids in order
# of first use across the whole memo. Returns (text, notes) where notes is
# {id: number}.
def to_footnotes(text, notes):
    def swap(match):
        ids = [i.strip() for i in match.group(1).split(",")]
        for id_ in ids:
            notes.setdefault(id_, len(notes) + 1)
        return "[" + ", ".join(str(notes[i]) for i in ids) + "]"
    return CITATION.sub(swap, text)


def footnote_line(n, id_, facts_doc):
    fact = facts_doc["facts"].get(id_)
    if fact is None:
        return f"{n}. {id_}: {facts_doc['text'].get(id_, '')}"
    bits = [fact["label"]]
    if fact.get("period"):
        bits.append(fact["period"])
    line = f"{n}. {', '.join(bits)}: {fact['display']}"
    if fact.get("formula"):
        line += f"; {fact['formula']}"
    if fact.get("source"):
        line += f" (source: {fact['source']})"
    return line + f" `[{id_}]`"


def render_memo(facts_doc, sections):
    notes = {}
    parts = [locked_header(facts_doc)]
    for s in sections:
        mark = "" if s["source"] == "ai" else " *(template text: the AI draft failed its checks)*"
        parts += ["", f"## {s['title']}{mark}", "", to_footnotes(s["text"], notes)]
    parts += ["", "## Sources", ""]
    parts += [footnote_line(n, id_, facts_doc) for id_, n in notes.items()]
    return "\n".join(parts) + "\n"


# ---------------------------------------------------------------------------
# The whole run
# ---------------------------------------------------------------------------


# Writes every section for one company and saves memo.md, checks.json and
# the full log (prompt, raw answer, check result per attempt) under
# data/<TICKER>/narrative/.
def run(facts_doc, writer, out_dir, settings=None):
    settings = settings or config.load_narrative()
    sections = [write_section(writer, facts_doc, s, settings)
                for s in settings["sections"]]
    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "memo.md").write_text(render_memo(facts_doc, sections),
                                 encoding="utf-8")
    summary = [{"section": s["key"], "source": s["source"],
                "attempts": s["attempts"],
                "problems_by_attempt": [e["check"]["problems"] for e in s["log"]],
                "numbers_checked": len(s["log"][-1]["check"]["numbers"]),
                "unverified_numbers": sum(
                    1 for r in s["log"][-1]["check"]["numbers"]
                    if r["result"] != "ok")}
               for s in sections]
    (out / "checks.json").write_text(json.dumps(summary, indent=2,
                                                ensure_ascii=False),
                                     encoding="utf-8")
    with (out / "log.jsonl").open("a", encoding="utf-8") as f:
        for s in sections:
            for entry in s["log"]:
                f.write(json.dumps({"ticker": facts_doc["ticker"],
                                    "section": s["key"], **entry},
                                   ensure_ascii=False) + "\n")
    return sections, summary
