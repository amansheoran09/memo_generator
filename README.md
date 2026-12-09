# Investment Memo Generator

An investment memo for an Indian listed company, in which **every number is
computed in Python and checked before it reaches the page**. The AI writes
only the prose around those numbers. A checker rejects any sentence that
quotes a number it cannot trace to a fact, or that changes the verdict.

Ten companies are done: INFY, TCS, HINDUNILVR, NESTLEIND, MARUTI, EICHERMOT,
SUNPHARMA, CIPLA, LT and BEL. Each has a memo in Markdown, HTML and PDF in
[results/](results/), and a Streamlit app lets you browse them and move the
valuation assumptions.

> **Status.** All 10 memos are generated with **0 unverified numbers** (482
> checked). Narrative drafted by Claude via the answers interface and
> verified by the same checkers; the direct API path is implemented and
> tested, and needs an API key with credit.

See [PLAN.md](PLAN.md) for the build plan, [NOTES.md](NOTES.md) for every
design decision and [PROBLEMS.md](PROBLEMS.md) for the bugs found on the way.

---

## Pipeline

```
Screener.in export ─► load + validate ─► metrics ─► valuation ─► scorecard ─► facts.json
   (data/T/raw)        4 blocking checks   ratios     DCF, peers,   red flags,    every number,
                                           with       reverse DCF,  4 pillars,    its display
                                           formulas   sum of parts  verdict rule  string, source
                                                                                       │
        memo.md ◄── checkers ◄── AI prose, one section at a time ◄────────────────────┘
          │        (numbers, citations, verdict lock, words; 2 retries, then a template)
          ├─► memo.html + memo.pdf (charts)        python -m src.cli render T
          └─► Streamlit app (cached results)       streamlit run app.py
```

## Why the numbers can be trusted

1. **Code computes, the AI only writes.** Ratios, the DCF, the scorecard and
   the verdict are Python, with a plain-English formula above every function.
   The AI gets a list of facts with ids and display strings, such as
   `revenue_fy26 | Revenue | FY26 | ₹1,78,650 cr`, and must cite one for
   every number it writes: `₹1,78,650 cr [revenue_fy26]`.
2. **Every number is checked.**
   * The number has to equal the cited fact at the precision written, in a
     fitting unit.
   * The cited id has to be one the section was given.
   * There are at most two numbers per sentence, and no scores in prose.
   * A failing section is retried twice with the problems listed. It then
     falls back to a template built from the facts, so nothing unverified is
     ever printed.
3. **The verdict is locked.** The header (price, fair value, upside, verdict)
   and the reason for the verdict are filled in by code. The prose may not
   use verdict words such as buy, sell or hold.
4. **Everything is logged.** For every section and attempt, the log keeps
   the prompt, the raw answer and the checker's findings
   (`results/T/log.jsonl`, `checks.json`).
5. **The data is validated first.** No memo is produced unless these hold:
   * PBT − tax = net profit;
   * no missing years;
   * units in ₹ crore;
   * no sudden 10× jumps.

## Results

| Company | Verdict | Score | Price | DCF base | Upside | Red flags fired | Numbers checked | Unverified |
|---|---|---:|---:|---:|---|---|---:|---:|
| INFY | Buy | 8.91/10 | ₹1,221.90 | ₹1,393.67 | 14% | none | 46 | 0 |
| TCS | Buy | 8.34/10 | ₹2,667.10 | ₹2,440.24 | -9% | Growth slowing | 52 | 0 |
| HINDUNILVR | Hold | 7.6/10 | ₹2,253.30 | ₹815.77 | -64% | none | 47 | 0 |
| NESTLEIND | Hold | 7.9/10 | ₹1,306.00 | ₹321.78 | -75% | none | 49 | 0 |
| MARUTI | Hold | 6.6/10 | ₹13,625.00 | ₹5,809.05 | -57% | none | 48 | 0 |
| EICHERMOT | Hold | 7.2/10 | ₹8,246.00 | ₹2,161.54 | -74% | none | 47 | 0 |
| SUNPHARMA | Hold | 7.45/10 | ₹1,920.00 | ₹905.78 | -53% | none | 47 | 0 |
| CIPLA | Hold | 6.15/10 | ₹1,498.90 | ₹775.28 | -48% | Growth slowing | 49 | 0 |
| LT | Hold | 7.7/10 | ₹4,155.10 | ₹1,194.00 | -49% (sum of the parts) | none | 46 | 0 |
| BEL | Hold | 6.9/10 | ₹409.25 | ₹95.78 | -77% | Profit without cash, Receivables piling up | 51 | 0 |

Prices are from 7-9 December 2026.
* **Sections:** 70 in all. 69 passed on the first draft; one passed on its
  retry; no fallbacks. Per-section detail is in
  [results/narrative_summary.md](results/narrative_summary.md).
* **Verdict rule:** Buy needs an overall score of at least 7.5 *and* a
  valuation pillar of at least 6.
* **DCF:** deliberately conservative, and one of four valuation signals. The
  others are the P/E against its own history, the P/E against peers, and
  the growth the P/E implies.
* **TCS:** a Buy despite a DCF value 9% below the price. Its other three
  valuation signals are favourable: a P/E of 19.6x against its own 27.7x
  average.

### Against a general chatbot

`python -m src.compare` checks a chatbot's memo, pasted by a person, against
the facts file. No model is called and no answer is made up. For the INFY
answer in [comparison/](comparison/report_infy.md):
* **Verdict:** the chatbot said Hold, against our Buy.
* **Numbers:** of 139 read, 11 were headline metrics that could be compared.
  * Revenue and net profit match ours exactly.
  * Price and market cap are 2% apart: a different closing date.
  * The fair values are 3% apart.
  * Free cash flow is 25% higher: it looks like operating cash flow.
* **Not checked:** 95 numbers were TTM, quarterly or guidance figures, which
  this project does not hold.

## How to run

```bash
python -m venv .venv
.venv\Scripts\activate                 # Windows; source .venv/bin/activate elsewhere
pip install -r requirements.txt
python -m pytest -q                    # 500 tests, no network, no company data needed
```

**Browse the finished memos (no data or key needed):**

```bash
streamlit run app.py
```

The app shows the memo with its charts, every fact behind it, the red-flag
checklist, the checker log and a feedback form. It has PDF and facts-JSON
downloads. Three sliders (discount rate, terminal growth and growth cap)
re-run the valuation and verdict locally. They need the local data cache
described below; the app never calls an AI model.

**Rebuild a company from scratch:**

1. Put Screener.in's *Export to Excel* file in `data/<TICKER>/raw/`.
2. Add the company to `config/companies.yaml`.
3. Run:

```bash
python -m src.cli load INFY            # parse, validate, price and cache
python -m src.cli metrics INFY         # ratios with formulas and inputs
python -m src.cli value INFY           # DCF (bear/base/bull), peers, reverse DCF
python -m src.cli score INFY           # red flags, pillars, verdict
python -m src.cli facts INFY           # the facts file the narrative may use
python -m src.cli narrate INFY         # AI narrative (needs ANTHROPIC_API_KEY in .env)
python -m src.cli narrate INFY --answers answers/INFY   # or: reviewed drafts, no API
python -m src.cli narrate INFY --dry-run                # or: log the prompts only
python -m src.summary                  # results/ and the summary table
python -m src.cli render INFY          # memo.html and memo.pdf
```

The API key is read from `.env` (git-ignored) by python-dotenv. It is never
printed or logged. If the API refuses the key or the account (billing, auth,
permission), `narrate` stops at the first refusal, leaves the existing memo
untouched and exits with code 1.

**Compare with a chatbot:**

```bash
python -m src.compare prompt INFY                              # the prompt to paste
python -m src.compare check INFY comparison/chatbot_infy.md    # the report
```

## Limitations

* **How the narrative was written.** Narrative drafted by Claude via the
  answers interface and verified by the same checkers; the direct API path
  is implemented and tested, and needs an API key with credit. The writer
  knew the checker's rules, so the first-draft pass rate (69 of 70)
  overstates what an API model would do. The 0-unverified result does not
  depend on that: the checkers would reject any draft that fails.
* **The DCF is conservative by design.** It puts 9 of the 10 companies below
  their price, which is why the verdict reads four valuation signals instead
  of the DCF alone. The resulting spread is 2 Buy and 8 Hold, with no Avoid.
* **Company notes are written by hand.** The business descriptions and
  business risks in `config/company_notes.yaml` were drafted with AI help,
  for the owner to review. They contain no numbers, and the checker enforces
  that.
* **Free cash flow is understated where capex is derived.** Capex comes
  from balance-sheet changes (ΔNet Block + ΔCWIP + depreciation), which
  include leased (Ind AS 116) and acquired assets.
  * For INFY FY26 the derived ₹7,423 cr is 21.8% of operating cash flow.
    Infosys's own figures put capex at 7.6% ($306M of $4,039M, FY26 20-F).
  * So our capex is too high, and that explains most of the free-cash-flow
    gap with the chatbot. The chatbot's figure (97% of operating cash flow)
    sits above the company's reported FCF (92%).
* **Net cash leaves out current investments** for companies whose
  unclassified investments are under 10% of market cap. For INFY about
  ₹13,000 cr of treasury investments is not counted, so net cash and the DCF
  equity value are understated.
* **The data cache is not in git.** `data/` holds the Screener exports and is
  not committed, so on a fresh clone the app's sliders are disabled. The
  memos, facts and downloads still work.
* **Not built yet.**
  * The app is not deployed (PLAN 7.3).
  * Rated sections are not yet fed back into prompts as examples.
  * The PLAN 8 benchmark against a hand-written memo, with blind readability
    ratings, has not been done. Only one chatbot comparison (INFY) exists.
* **PDF engine.** WeasyPrint needs GTK/Pango, which Windows lacks. These PDFs
  were printed by headless Chrome, which `render` falls back to
  automatically.
* **What the data cannot show.** No automated check can tell that data is
  right but not comparable: a demerger (HUL's ice cream), a change of
  financial year (Nestlé India), or a holding structure (L&T). These are
  recorded in `config/data_caveats.yaml` and printed in each memo's
  appendix.

## Project layout

```
config/      every assumption: rates, thresholds, scorecard, verdict rule,
             narrative rules, company notes, render, app and comparison settings
src/         fetch, clean, metrics, valuation, sotp, scorecard, rules, facts,
             narrative (prompts + checkers), summary, render, app_support,
             compare, cli
templates/   the memo's HTML template
answers/     the narrative drafts, one file per section and attempt
results/     per company: memo.md/.html/.pdf, facts.json, checks.json, log.jsonl
comparison/  chatbot prompt, pasted answer and report
tests/       pytest: formulas, rules, checkers, rendering, app (500 tests)
app.py       the Streamlit app
```

## Disclaimer

Educational project. Not investment advice. The author is not a SEBI-registered
research analyst.
