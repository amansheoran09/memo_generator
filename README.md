# Investment Memo Generator

## What is this?

This project writes a short report about a company listed on the Indian stock
market. The report is called an **investment memo**. It tells you:

- how the company has done in the last few years,
- what the company's shares might really be worth,
- what could go wrong,
- and a final answer: **Buy**, **Hold** or **Avoid**.

The main idea is simple:

> **The computer program works out every number. The AI only writes the
> sentences around those numbers.**

AI tools sometimes make up numbers. This project stops that. Every number in
a memo is checked. If the AI writes a number that is wrong, or a number that
does not come from our data, the sentence is rejected.

This is a learning project. **It is not investment advice.**

---

## Which companies are done?

Memos are ready for 10 companies:

| Short name | Company |
|---|---|
| INFY | Infosys |
| TCS | Tata Consultancy Services |
| HINDUNILVR | Hindustan Unilever |
| NESTLEIND | Nestlé India |
| MARUTI | Maruti Suzuki |
| EICHERMOT | Eicher Motors |
| SUNPHARMA | Sun Pharma |
| CIPLA | Cipla |
| LT | Larsen & Toubro |
| BEL | Bharat Electronics |

You can read each memo in the [results/](results/) folder. Each one comes in
three forms: a text file (`memo.md`), a web page (`memo.html`) and a PDF
(`memo.pdf`).

---

## How does it work?

It works in steps, like a factory line:

1. **Get the data.** We download the company's yearly accounts from the
   website Screener.in as an Excel file.
2. **Check the data.** The program checks that the numbers make sense. For
   example: profit before tax, minus tax, must equal profit. No year may be
   missing. If a check fails, no memo is made.
3. **Work out the numbers.** The program calculates things like growth,
   profit margins and debt.
4. **Estimate the value.** The program estimates what one share is really
   worth. It also compares the company with similar companies.
5. **Give a score.** The company gets a score out of 10, and a list of
   warning signs ("red flags") is checked.
6. **Make the answer.** Buy, Hold or Avoid is decided by a fixed rule, not
   by the AI.
7. **Write the memo.** All the numbers go into one file called `facts.json`.
   The AI writes the memo using only these facts.
8. **Check the writing.** Every number the AI writes is checked against
   `facts.json`. If something is wrong, the AI gets two more tries. If it
   still fails, the program uses a simple ready-made sentence instead.
9. **Make the final files.** The memo is turned into a web page and a PDF,
   with charts.

---

## Why can you trust the numbers?

- **The AI never does the maths.** All calculations are done by the program.
- **Every number has a label.** When the AI writes a number, it must add a
  label that shows where the number came from, like
  `₹1,78,650 cr [revenue_fy26]`. The checker looks up the label and makes
  sure the number is the same.
- **The AI cannot change the answer.** The final answer (Buy, Hold or Avoid),
  the share price and the estimated value are written by the program. The AI
  is not allowed to use words like "buy" or "sell".
- **Everything is saved.** For every part of every memo, we keep what the AI
  was asked, what it answered, and what the checker said. You can find this
  in `results/<company>/log.jsonl`.

**Result:** across all 10 memos, 482 numbers were checked and **0 were
wrong or unproven**.

---

## The results

Prices are from 7 to 9 December 2026.

| Company | Answer | Score | Share price | Our value | Difference |
|---|---|---:|---:|---:|---:|
| INFY | Buy | 8.91 | ₹1,221.90 | ₹1,393.67 | +14% |
| TCS | Buy | 8.34 | ₹2,667.10 | ₹2,440.24 | -9% |
| HINDUNILVR | Hold | 7.6 | ₹2,253.30 | ₹815.77 | -64% |
| NESTLEIND | Hold | 7.9 | ₹1,306.00 | ₹321.78 | -75% |
| MARUTI | Hold | 6.6 | ₹13,625.00 | ₹5,809.05 | -57% |
| EICHERMOT | Hold | 7.2 | ₹8,246.00 | ₹2,161.54 | -74% |
| SUNPHARMA | Hold | 7.45 | ₹1,920.00 | ₹905.78 | -53% |
| CIPLA | Hold | 6.15 | ₹1,498.90 | ₹775.28 | -48% |
| LT | Hold | 7.7 | ₹4,155.10 | ₹1,194.00 | -49% |
| BEL | Hold | 6.9 | ₹409.25 | ₹95.78 | -77% |

**How to read this table:**

- **Score** is out of 10.
- **Our value** is what our model thinks one share is worth.
- **Difference** shows how far our value is from the share price. A minus
  sign means our model thinks the share costs more than it is worth.
- **Buy** needs a score of at least 7.5 *and* a good score for price
  (at least 6 out of 10).
- Our value model is careful on purpose, so it shows a lower value than the
  share price for most companies. That is why the answer does not depend on
  this model alone. It also looks at three other things: today's price
  compared with the company's own past, compared with similar companies, and
  the growth that today's price expects.
- **TCS** is a Buy even though our value is 9% below the price. This is
  because the other three signs look good.
- **LT** (Larsen & Toubro) owns parts of other listed companies, so its value
  is worked out by adding up its parts.

**Red flags found:**
- TCS and Cipla: growth is slowing.
- BEL: profit is not turning into cash, and customers are taking longer to pay.

---

## Comparing with a normal AI chatbot

We asked a general AI chatbot to write a memo for Infosys and checked its
numbers against ours:

- The chatbot said **Hold**. We said **Buy**.
- Sales and profit were exactly the same as ours.
- The share price was 2% different, because it used a different day.
- Its "free cash" number was 25% higher than ours. It seems to have used a
  different measure.
- Many of its numbers were about recent quarters or future guesses. We do not
  have those, so they could not be checked.

The full report is in [comparison/report_infy.md](comparison/report_infy.md).

---

## How to use it

### 1. Set up (one time)

You need Python installed. Then run:

```bash
python -m venv .venv
.venv\Scripts\activate          # on Windows
source .venv/bin/activate       # on Mac or Linux
pip install -r requirements.txt
```

To check that everything works:

```bash
python -m pytest -q
```

This runs 500 small tests. They need no internet.

### 2. Look at the finished memos

```bash
streamlit run app.py
```

This opens a web page in your browser. There you can:

- read each memo with its charts,
- see every number and where it came from,
- see the red-flag checklist,
- download the PDF,
- move three sliders to try different guesses and see how the answer changes.

The sliders only work if you have the company data on your own computer (see
below). The app never calls an AI.

### 3. Make a memo for a company yourself

1. Go to Screener.in, open the company and click **Export to Excel**.
2. Put that file in `data/<SHORT NAME>/raw/`, for example `data/INFY/raw/`.
3. Add the company to `config/companies.yaml`.
4. Run these commands one by one:

```bash
python -m src.cli load INFY        # read and check the data
python -m src.cli metrics INFY     # work out the numbers
python -m src.cli value INFY       # estimate the share value
python -m src.cli score INFY       # score, red flags and the answer
python -m src.cli facts INFY       # make the facts file
python -m src.cli narrate INFY     # let the AI write the memo
python -m src.summary              # copy the results and make a summary
python -m src.cli render INFY      # make the web page and the PDF
```

**About the AI key:** the `narrate` step needs an AI API key. Put it in a file
called `.env` in the project folder. This file is never uploaded to git, and
the key is never printed. If you have no key, you can use:

- `--answers answers/INFY` to read ready-written answers from files, or
- `--dry-run` to only save the questions the AI would be asked.

### 4. Compare with a chatbot

```bash
python -m src.compare prompt INFY                              # the question to paste into a chatbot
python -m src.compare check INFY comparison/chatbot_infy.md    # check the chatbot's answer
```

---

## What it cannot do (limits)

- **The memos were not written live by an AI.** The memos in `results/` were
  made from answers saved in files, not from live AI calls. The live AI path
  works and is tested, but it needs a paid API key. The saved answers were
  written knowing the checker's rules, so they passed more easily than a live
  AI might. Still, every number was checked the same way.
- **Our value model is very careful.** It shows a lower value than the share
  price for 9 of the 10 companies. So the final answer also uses three other
  signs.
- **Spending on buildings and machines may look too high.** Screener does not
  give this number, so we work it out from changes in the balance sheet.
  This can include leased offices and bought companies. For Infosys our
  figure is 21.8% of its cash from business, but Infosys itself reports
  7.6%. So our "free cash" number is too low.
- **Some spare cash is not counted.** For Infosys, about ₹13,000 crore kept in
  short-term investments is not counted as cash, so our value is a bit low.
- **The company descriptions were written by hand,** with AI help. They have
  no numbers in them, and the checker makes sure of that.
- **Some data problems cannot be found by a program.** For example, Hindustan
  Unilever split off its ice cream business, Nestlé India changed the month
  its year ends, and L&T owns other companies. These are noted in each memo.
- **The raw data is not in git.** So after a fresh download of this project,
  the app's sliders do not work. Everything else does.
- **The PDF maker** WeasyPrint does not work on Windows, so the PDFs were made
  with the Chrome browser instead. This happens on its own.
- **Not done yet:** the app is not online, and only one chatbot comparison
  (Infosys) has been made.

---

## What is in each folder

| Folder or file | What it holds |
|---|---|
| `config/` | All settings and rules: rates, limits, scores, AI rules |
| `src/` | The program code |
| `templates/` | The design of the memo web page |
| `answers/` | The saved AI answers |
| `results/` | The finished memos, facts and logs for each company |
| `comparison/` | The chatbot comparison |
| `tests/` | 500 tests that check the code |
| `app.py` | The web app |

---

## Important

This is a project for learning only. **It is not advice to buy or sell any
share.** The author is not a SEBI-registered research analyst.
