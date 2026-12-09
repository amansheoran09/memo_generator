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


def matches(id_, patterns):
    return any(re.fullmatch(p, id_) for p in patterns)


# The red-flag tests that fired, from the facts file's `flags` list.
def fired_flags(facts_doc):
    return [f for f in facts_doc.get("flags", []) if f["status"] == "triggered"]


# The facts one section may use: numeric facts and text facts whose ids fully
# match one of the section's patterns. With `fired_flags`, also the facts each
# fired flag refers to and its text.
def select_facts(facts_doc, section):
    numeric = {k: v for k, v in facts_doc["facts"].items()
               if matches(k, section.get("facts", []))}
    text = {k: v for k, v in facts_doc["text"].items()
            if matches(k, section.get("text", []))}
    if section.get("fired_flags"):
        for flag in fired_flags(facts_doc):
            for id_ in flag["facts"].values():
                if id_ in facts_doc["facts"]:
                    numeric[id_] = facts_doc["facts"][id_]
            key = f"flag_{flag['rule']}"
            if key in facts_doc["text"]:
                text[key] = facts_doc["text"][key]
    return numeric, text


# Whether a section has anything to write from: at least one of the text
# facts (or "fired_flags") in its `requires`. A section without `requires`
# always does.
def has_input(facts_doc, section):
    needs = section.get("requires")
    if not needs:
        return True
    if "fired_flags" in needs and fired_flags(facts_doc):
        return True
    return any(matches(k, [n for n in needs if n != "fired_flags"])
               for k in facts_doc["text"])


# The names of the high-severity flags every memo must name ("Name: reason").
def must_mention_names(facts_doc):
    return [m.split(":")[0].strip() for m in facts_doc.get("must_mention", [])]


# The thesis order (the user's decision: most important first, by code).
# Buy: the valuation signals that drove it, highest score first, then those
# that held it back. Hold or Avoid: the signals that held it back, lowest
# first, then those in its favour. A high-severity flag always leads. Equal
# scores keep `signal_order`. Returns [(signal key or None, words)].
def thesis_priorities(facts_doc, settings):
    from src import facts as fx

    f = facts_doc["facts"]
    cut = settings.get("verdict_reason", {})
    hi, lo = cut.get("driver_at_least", 8), cut.get("drag_at_most", 4)
    order = settings["thesis"]["signal_order"]
    signals = sorted(fx.pillar_signals("valuation", f),
                     key=lambda p: order.index(p[0]) if p[0] in order else 99)
    source = facts_doc.get("locked", {}).get("upside_source")
    drivers = [k for k, s in sorted(signals, key=lambda p: -p[1]) if s >= hi]
    drags = [k for k, s in sorted(signals, key=lambda p: p[1]) if s <= lo]
    verdict = facts_doc.get("locked", {}).get("verdict", "")
    keys = drivers + drags if verdict == "Buy" else drags + drivers
    out = [(None, f"high-severity red flag: {name}")
           for name in must_mention_names(facts_doc)]
    out += [(k, fx.describe_signal(k, f, source).rsplit(";", 1)[0] + ")")
            for k in keys]
    for pillar in ("quality", "balance_sheet", "growth"):
        score = f.get(f"score_{pillar}", {}).get("value")
        if score is not None and (score >= hi or score <= lo):
            word = "strong" if score >= hi else "weak"
            out.append((None, f"{word} {pillar.replace('_', ' ')}"))
    return out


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
6. {shape} At most {words} words, not counting the citations.
7. Open every paragraph with its takeaway: the conclusion first, then the
   numbers that support it.
8. At most {per_sentence} cited numbers in any one sentence.
9. Do not mention scores (pillar or item scores, "/10"): the scorecard is
   printed as a table by code.
10. If MUST MENTION lists any high-severity red flag, name each one.
11. TEXT facts are background. They may contain numbers; do not copy those.
    Business notes may be rephrased, but never add numbers to them. Only
    numbers from the FACTS table, with their ids, may appear.
"""

PROSE = "Prose only: no headings, no bullet points, no bold."
BULLETS = ("Exactly {n} bullets, each on its own line starting with \"- \", "
           "and nothing else: no heading, no introduction, no bold.")


def fact_line(id_, fact):
    period = fact.get("period") or ""
    return f"{id_} | {fact['label']} | {period} | {fact['display']}"


# Returns (system, user) for one section. `feedback` is the list of problems
# with the previous draft, and `previous` that draft, on a retry.
def build_prompt(facts_doc, section, settings, feedback=None, previous=None):
    numeric, text = select_facts(facts_doc, section)
    shape = (BULLETS.format(n=section["bullets"]) if section.get("bullets")
             else PROSE)
    system = SYSTEM_PROMPT.format(
        verdict_words=", ".join(settings["verdict_words"]),
        hype_words=", ".join(settings["hype_words"]),
        words=section["words"], shape=shape,
        per_sentence=settings["max_numbers_per_sentence"])
    lines = [f"COMPANY: {facts_doc['company_name']} ({facts_doc['ticker']})",
             f"SECTION: {section['title']}",
             f"WHAT TO COVER: {section['brief'].strip()}",
             f"WORD LIMIT: {section['words']}"]
    if section["key"] == "thesis":
        lines += ["", "PRIORITIES (most important first; bullet 1 is the first):"]
        lines += [f"{n}. {words}" for n, (_, words)
                  in enumerate(thesis_priorities(facts_doc, settings), start=1)]
    lines += ["", "FACTS (id | label | period | display string to copy):"]
    lines += [fact_line(k, v) for k, v in numeric.items()] or ["(none)"]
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

# A sentence ends at . ! ? before a space, or at a line break (a bullet).
SENTENCE_END = re.compile(r"[.!?](?=\s|$)|\n")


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
        sentence = next((n for n, e in enumerate(ends) if e >= m.end()),
                        len(ends))
        sentence_end = ends[sentence] if sentence < len(ends) else len(text)
        ids = next((ids for s, _, ids in citations
                    if s >= m.end() and s <= sentence_end), None)
        found.append({"text": text[m.start():m.end()].strip(),
                      "value": float(digits), "decimals": decimals,
                      "unit": unit, "rupee": bool(m.group("rupee")),
                      "start": m.start(), "ids": ids, "sentence": sentence})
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
    # at most N cited numbers in one sentence (the user's prose rule)
    limit = settings.get("max_numbers_per_sentence")
    if limit:
        per_sentence = {}
        for record, number in zip(records, find_numbers(text, settings)):
            per_sentence.setdefault(number["sentence"], []).append(record["number"])
        for found in per_sentence.values():
            if len(found) > limit:
                problems.append(f"{len(found)} numbers in one sentence "
                                f"({', '.join(found)}); at most {limit}")
    forbidden = settings.get("forbidden_ids", [])
    for m in CITATION.finditer(text):
        for id_ in (i.strip() for i in m.group(1).split(",")):
            if matches(id_, forbidden):
                problems.append(f"[{id_}] is a score; scores belong in the "
                                "scorecard table, not the prose")
            elif id_ not in all_ids:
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
    if section.get("bullets"):
        lines = [line for line in text.splitlines() if line.strip()]
        if (len(lines) != section["bullets"]
                or not all(line.startswith("- ") for line in lines)):
            problems.append(f"must be exactly {section['bullets']} bullets "
                            "starting with '- ' and nothing else")
    elif re.search(r"^\s*(#|[-*•]\s|\d+\.\s)", text, re.MULTILINE):
        problems.append("uses a heading or a list; prose only")
    if re.search(r"\d\s*/\s*10\b", without_citations(text)):
        problems.append("mentions a score out of 10; scores belong in the "
                        "scorecard table")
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
    if section["key"] == "thesis" and text.strip():
        problems += check_thesis_lead(text, facts_doc, settings)
    return {"passed": not problems, "problems": problems, "numbers": records}


# The thesis leads with the most important finding: its first bullet cites
# one of the lead signal's ids (a high-severity flag, when one leads, must be
# named in it instead).
def check_thesis_lead(text, facts_doc, settings):
    priorities = thesis_priorities(facts_doc, settings)
    if not priorities:
        return []
    first = text.strip().splitlines()[0]
    key, words = priorities[0]
    if key is None:
        name = words.split(": ", 1)[-1]
        return ([] if name.lower() in first.lower() else
                [f"the first bullet must lead with: {words}"])
    ids = settings["thesis"]["lead_ids"].get(key, [])
    cited = {i.strip() for m in CITATION.finditer(first)
             for i in m.group(1).split(",")}
    if ids and not cited & set(ids):
        return [f"the first bullet must lead with {words}, citing one of "
                f"{', '.join(ids)}"]
    return []


# ---------------------------------------------------------------------------
# The fallback (6.3): template sentences built from the facts
# ---------------------------------------------------------------------------


# The section's template sentences, each {id} replaced by "display [id]". A
# sentence whose facts are missing is dropped. Bulleted sections join their
# lines with line breaks. The business section falls back to the hand-written
# snapshot; the risks section to the names of the flags that fired and the
# hand-written business risks, word for word.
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
    if section["key"] == "business":
        sentences.append(facts_doc["text"].get("business_snapshot", ""))
    if section["key"] == "risks":
        fired = fired_flags(facts_doc)
        if fired:
            sentences.append("Red-flag tests that fired: " + ", ".join(
                f"{f['name']} ({f['severity']} severity)" for f in fired) + ".")
        sentences += [v.rstrip(".") + "." for k, v in facts_doc["text"].items()
                      if re.fullmatch(r"business_risk_\d+", k)]
    return ("\n" if section.get("bullets") else " ").join(sentences)


# What the memo prints for a section that has nothing to write from (no AI
# call is made): the hand-written notes are still TODO, and for risks, no
# red-flag test fired.
def missing_input_text(facts_doc, section):
    if section["key"] == "business":
        return ("*Not yet written: the business snapshot is a TODO in "
                "config/company_notes.yaml.*")
    if section["key"] == "risks":
        return ("No red-flag test fired (see the checklist below). *The "
                "business risks are a TODO in config/company_notes.yaml.*")
    return "*No input for this section.*"


# ---------------------------------------------------------------------------
# The AI model
# ---------------------------------------------------------------------------


class FatalWriterError(Exception):
    """The model's provider refused the request in a way a retry cannot fix:
    billing (no credit), authentication, permission, or a malformed request.
    The run stops at the first one and nothing is overwritten."""


# Whether an API error is worth retrying. The SDK has already retried rate
# limits (429) and server errors (5xx) itself; any other 4xx (400 billing or
# bad request, 401 auth, 403 permission, 404 model) would fail the same way
# again, so it stops the run.
def is_fatal(status_code):
    return (status_code is not None and 400 <= status_code < 500
            and status_code not in (408, 409, 429))


class AnthropicWriter:
    """Calls Claude through the official SDK. The key comes from the
    environment variable ANTHROPIC_API_KEY, which the CLI loads from .env."""

    def __init__(self, model_settings):
        import anthropic
        self.settings = model_settings
        self.client = anthropic.Anthropic()
        self.name = f"anthropic:{model_settings['name']}"
        self.provenance = (f"Narrative written by {model_settings['name']} "
                           "through the Anthropic API and verified by the "
                           "number, citation and verdict checkers.")

    # One call: returns the text of the answer, or "" if the model declined.
    def write(self, system, user):
        s = self.settings
        kwargs = dict(model=s["name"], max_tokens=s["max_tokens"],
                      system=system,
                      messages=[{"role": "user", "content": user}],
                      output_config={"effort": s["effort"]})
        import anthropic
        try:
            if s.get("server_side_fallback"):
                response = self.client.beta.messages.create(
                    betas=["server-side-fallback-2026-07-01"],
                    fallbacks="default", **kwargs)
            else:
                response = self.client.messages.create(**kwargs)
        except anthropic.APIStatusError as error:
            if is_fatal(error.status_code):
                raise FatalWriterError(f"{type(error).__name__} "
                                       f"{error.status_code}: {error.message}"
                                       ) from error
            raise
        if response.stop_reason == "refusal":
            return ""
        return "".join(b.text for b in response.content if b.type == "text")


# The provenance line for memos written through the answers interface (the
# user's wording).
PROVENANCE_ANSWERS = ("Narrative drafted by Claude via the answers interface "
                      "and verified by the same checkers; the direct API path "
                      "is implemented and tested, and needs an API key with "
                      "credit.")

DISCLAIMER = ("Educational project. Not investment advice. The author is not "
              "a SEBI-registered research analyst.")


class FileWriter:
    """Reads answers from files instead of calling an API: for a model used
    through a chat window, pasted by hand. The answer to attempt n of a
    section is <folder>/<section key>.<n>.txt; a missing file is an empty answer,
    which fails the checks."""

    def __init__(self, folder):
        self.folder = pathlib.Path(folder)
        self.name = f"file:{self.folder.name}"
        self.provenance = PROVENANCE_ANSWERS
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
    if not has_input(facts_doc, section):
        return {"key": section["key"], "title": section["title"],
                "text": missing_input_text(facts_doc, section),
                "source": "no input", "attempts": 0, "log": []}
    for attempt in range(1, settings["max_retries"] + 2):
        system, user = build_prompt(facts_doc, section, settings,
                                    feedback, previous)
        try:
            answer = writer.write(system, user).strip()
            error = None
        except FatalWriterError as exc:       # stops the whole run
            exc.log_entry = {"attempt": attempt, "writer": writer.name,
                             "time": dt.datetime.now().isoformat(timespec="seconds"),
                             "system": system, "prompt": user, "answer": "",
                             "fatal_error": str(exc)}
            raise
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


# The scorecard as a table, by code: each pillar's weight and score, then
# each scored signal with what it measured. Red-flag penalties are in the
# checklist, not here.
def scorecard_table(facts_doc):
    from src import facts as fx

    f = facts_doc["facts"]
    source = facts_doc.get("locked", {}).get("upside_source")
    rows = ["| Pillar / signal | Measure | Score | Weight |",
            "|---|---|---|---|"]
    for pillar in fx.PILLARS:
        score = f.get(f"score_{pillar}")
        weight = f.get(f"weight_{pillar}")
        rows.append(f"| **{pillar.replace('_', ' ').capitalize()}** | | "
                    f"**{score['display'] if score else 'n/m'}** | "
                    f"{weight['display'] if weight else 'n/m'} |")
        if pillar == "red_flags":
            continue
        for key, _ in fx.pillar_signals(pillar, f):
            name, template = fx.SIGNAL_WORDS.get(key, (key, None))
            if key == "dcf_gap" and "DCF" not in (source or "DCF"):
                name = "sum-of-the-parts upside"
            measure = (fx.fill(template, f) if template else None) or ""
            rows.append(f"| &nbsp;&nbsp;{name} | {measure} | "
                        f"{f[f'score_item_{key}']['display']} | |")
    overall = f.get("score_overall")
    rows.append(f"| **Overall** | | **{overall['display'] if overall else 'n/m'}** | |")
    return "\n".join(rows)


# The words for one fact in the checklist: "Debt / equity, FY26: 0.10x".
def fact_words(id_, facts_doc, flag_name):
    fact = facts_doc["facts"][id_]
    label = fact["label"]
    if label.startswith(flag_name + ": "):
        label = label[len(flag_name) + 2:]
    period = fact.get("period")
    if period and period not in label and len(period) <= 12:
        label += f", {period}"
    return f"{label}: {fact['display']}"


# The limit clause of a flag's reason ("the limit is 0.70x"), if it has one.
def limit_words(reason):
    for part in reversed(re.split(r";\s*", reason.rstrip("."))):
        if "limit" in part or "level" in part:
            return part
    return ""


# The red-flag checklist as a table, by code. The figures are the facts each
# flag refers to, so they print exactly as everywhere else in the memo.
def flag_checklist(facts_doc):
    rows = ["| Test | Severity | Result | Figures | Limit |",
            "|---|---|---|---|---|"]
    result = {"triggered": "**FIRED**", "clear": "clear",
              "not_evaluated": "not evaluated"}
    for flag in facts_doc.get("flags", []):
        figures = "; ".join(fact_words(i, facts_doc, flag["name"])
                            for i in flag["facts"].values()
                            if i in facts_doc["facts"])
        detail = figures or flag["reason"]
        rows.append(f"| {flag['name']} | {flag['severity']} | "
                    f"{result.get(flag['status'], flag['status'])} | {detail} | "
                    f"{limit_words(flag['reason'])} |")
    return "\n".join(rows)


# The Methodology & Limitations appendix, by code: the fixed lines in
# narrative.yaml, then this company's caveats, data warnings and DCF notes.
def methodology(facts_doc, settings):
    f = facts_doc["facts"]
    lines = []
    for template in settings.get("methodology", []):
        ids = re.findall(r"\{(\w+)\}", template)
        if all(i in f for i in ids):
            lines.append(re.sub(r"\{(\w+)\}",
                                lambda m: f[m.group(1)]["display"], template))
    for prefix in ("caveat_", "data_warning_", "valuation_note_"):
        lines += [v for k, v in facts_doc["text"].items() if k.startswith(prefix)]
    return "\n".join(f"- {line}" for line in lines)


def section_mark(s):
    return {"ai": "", "no input": "",
            "fallback": " *(template text: the AI draft failed its checks)*"
            }.get(s["source"], "")


def render_memo(facts_doc, sections, settings=None, provenance=None):
    settings = settings or config.load_narrative()
    notes = {}
    parts = [locked_header(facts_doc)]
    for s in sections:
        parts += ["", f"## {s['title']}{section_mark(s)}", "",
                  to_footnotes(s["text"], notes)]
    parts += ["", "## Scorecard", "", scorecard_table(facts_doc),
              "", "## Red-flag checklist", "", flag_checklist(facts_doc),
              "", "## Appendix: Methodology & Limitations", "",
              methodology(facts_doc, settings)
              + (f"\n- {provenance}" if provenance else ""),
              "", "## Sources", ""]
    parts += [footnote_line(n, id_, facts_doc) for id_, n in notes.items()]
    parts += ["", "---", "", f"*{DISCLAIMER}*"]
    return "\n".join(parts) + "\n"


# ---------------------------------------------------------------------------
# The whole run
# ---------------------------------------------------------------------------


# Writes every section for one company and saves memo.md, checks.json and
# the full log (prompt, raw answer, check result per attempt) under
# data/<TICKER>/narrative/.
#
# A FatalWriterError stops the run at the first failure: the failed call is
# appended to log.jsonl, memo.md and checks.json are left as they were, and
# the error is raised for the caller to report.
def run(facts_doc, writer, out_dir, settings=None):
    settings = settings or config.load_narrative()
    out = pathlib.Path(out_dir)
    sections = []
    try:
        for section in settings["sections"]:
            sections.append(write_section(writer, facts_doc, section, settings))
    except FatalWriterError as error:
        out.mkdir(parents=True, exist_ok=True)
        entry = getattr(error, "log_entry", {"fatal_error": str(error)})
        with (out / "log.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"ticker": facts_doc["ticker"],
                                "section": getattr(writer, "section", None),
                                **entry}, ensure_ascii=False) + "\n")
        raise
    out.mkdir(parents=True, exist_ok=True)
    (out / "memo.md").write_text(render_memo(facts_doc, sections, settings,
                                             getattr(writer, "provenance", None)),
                                 encoding="utf-8")

    def final(s):
        return s["log"][-1]["check"]["numbers"] if s["log"] else []

    summary = [{"section": s["key"], "source": s["source"],
                "attempts": s["attempts"],
                "problems_by_attempt": [e["check"]["problems"] for e in s["log"]],
                "numbers_checked": len(final(s)),
                "unverified_numbers": sum(1 for r in final(s)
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
