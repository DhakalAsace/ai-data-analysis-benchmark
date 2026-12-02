# AI data-analysis benchmark kit

Three small data files, nine plain-English questions, a published answer key
and a scorer, for checking whether an AI data-analysis tool gets the numbers
right. **This kit is published by the maker of [AnalyzeData](https://analyzedata.io), which is one of the
tools it is used to test. That is a conflict of interest.** Every file,
question, answer, scoring rule and raw model output is in this repository so
that any result can be checked, disputed or rerun without taking our word for
it. A second thing to know: the generator, questions, answer key and scorer
were written with Claude Code (Anthropic's Claude), and Claude is also on the
list of tools to be tested.

The kit replaces a comparison article whose scores had no test behind them.
Nothing here is a score until a run has been recorded under `results/` with
its raw output under `raw/`.

## What the test is

| File | Shape | What it imitates |
|---|---|---|
| `datasets/sales_orders.xlsx` | 12,180 rows, 12 columns, one sheet | An order-line export covering January 2025 to June 2026 |
| `datasets/nps_survey.csv` | 2,500 rows, 8 columns | Responses to an NPS survey with pre-coded comment themes |
| `datasets/search_console_export.csv` | 8,052 rows, 7 columns | A query-and-page export for two consecutive 28-day periods |

All of it is synthetic and produced by `generate.py` from a fixed seed. There
are no people in it, the shop in the search data does not exist and uses the
reserved `.example` domain, and any resemblance of an invented name to a real
one is accidental.

There are three questions per file, in [questions.md](questions.md). Each has
one checkable answer: a number, a few numbers, or a short ranked list. The
questions give the definitions an analyst would need (for example how net
revenue is calculated) and say nothing about the condition of the data. The
files contain the kind of defects real exports have. Finding and handling them
is the test. They are listed under [What is planted in the data](#what-is-planted-in-the-data)
below; skip that section if you intend to run a tool by hand and do not want
to steer it.

## Results

Only runs that have actually been made are filled in.

| Tool | Date | Q1 | Q2 | Q3 | Q4 | Q5 | Q6 | Q7 | Q8 | Q9 | Pass | Partial | Fail |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Gemini API, gemini-4-neon, code execution tool | 2026-12-02 | pass ‡ | pass | pass | pass | pass | pass | pass | pass | pass | 9 | 0 | 0 |
| Gemini API, gemini-3.8-flash, code execution tool | 2026-12-02 | fail (`no_dedupe+all_statuses`) † | fail † | fail (`no_dedupe+all_statuses`) † | pass | pass | pass | pass | pass | pass | 6 | 0 | 3 |
| AnalyzeData | not yet run | – | – | – | – | – | – | – | – | – | – | – | – |
| ChatGPT | not yet run | – | – | – | – | – | – | – | – | – | – | – | – |
| Claude | not yet run | – | – | – | – | – | – | – | – | – | – | – | – |
| Gemini (consumer app) | not yet run | – | – | – | – | – | – | – | – | – | – | – | – |

‡ Matches a second answer that the key also accepts (see `also_accepted` in answers.json).

† The reply also contained the right figures, but as an alternative and not as its answer. The answer the tool led with is the one scored.

The cells show the verdict and, for a fail, the catalogued wrong answer that
was matched. Other tools will be added as rows when they have been run; until
then nothing is claimed about them.

### What the two Gemini API runs were

Both were made on 2 December 2026 by `runners/gemini_api.py`. They are runs of
the **Gemini API with the code-execution tool**, not of the Gemini app.

- **Models.** `gemini-3.8-flash` is the model the API's own alias
  `gemini-flash-latest` resolved to on that day. `gemini-4-neon` was chosen as
  the larger current model on indirect evidence only: the API publishes no
  tiers for the Gemini 4 models, and of the two with a 65,536-token output
  limit Neon was the slower and used more reasoning tokens in a small speed
  check (about 110 tokens a second against about 190 for `gemini-4-hydrogen`;
  that check was run by hand and its output was not kept).
  The alias `gemini-pro-latest` still resolved to `gemini-3.1-pro-preview`.
  All seven models probed ran code on a CSV; the probes are under `raw/`.
- **File format.** Every model refused the workbook: "The mime type:
  application/vnd.openxmlformats-officedocument.spreadsheetml.sheet is not
  supported for code execution." The runner therefore sent `sales_orders.xlsx`
  as CSV (first sheet, date cells written as `YYYY-MM-DD`, text cells
  unchanged; the exact bytes are in `raw/gemini-api/<model>/_sent_sales_orders.csv`).
  The March dates are still in a second format and the ZIP codes still have
  their zeros, but "real date cells against text cells" has become "two text
  formats", which is easier to spot.
- **The model can read the file directly.** The API puts an inline CSV into
  the model's context as text and into the sandbox. The sales file is about
  655,000 tokens of context. Each code step sends that context again, so one
  sales question used between 2 and 14 million input tokens, almost all of
  them served from the API's cache.
- **One run each.** One conversation per file, one attempt per question, no
  follow-ups, API default settings, no system instruction.
- **Two abandoned requests.** Q1 on `gemini-4-neon` was sent three times.
  The first request was cancelled by the operator after about half a minute,
  to restart the runner as a detached process. The second returned nothing
  for 33 minutes and was abandoned. No reply to either was received. The
  third, over a streaming connection, answered in about three minutes and is
  the one recorded. So for that one question the recorded reply is the first
  one received, but possibly not the first one the API generated. Q1-Q3 and
  Q7-Q9 on Neon used `streamGenerateContent`; everything else used
  `generateContent`.
- **Transcription.** The structured answers in the two results files were
  transcribed from the raw replies by Claude Code, the AI agent that wrote
  this kit, and have not yet been checked by a person. Each entry quotes the
  reply; the full replies are in `raw/gemini-api/<model>/Qn.md`.

| Run | Wall time, 9 questions | Code steps | Fresh input tokens | Cached input tokens | Output + reasoning tokens |
|---|---|---|---|---|---|
| Gemini API, gemini-4-neon | 8.3 min | 36 | 1,869,088 | 17,346,659 | 22,594 |
| Gemini API, gemini-3.8-flash | 7.9 min | 44 | 1,237,737 | 24,883,546 | 21,605 |

Token counts are as reported by the API for the recorded replies. They leave
out the probes and the two abandoned requests. Prices for these models were not
verified, so no cost is stated.

### What happened in them

- **`gemini-4-neon` answered all nine within tolerance.** It removed the
  duplicate rows, kept completed orders, read the March dates as day/month,
  and said so each time. On Q1 it went further than the key: it assigned the
  four completed lines with a blank region to a region from their ZIP codes,
  which moved Midwest by $968 and West by $1,134. That is a defensible answer
  that the key did not allow for. It is now listed in the key as a second
  accepted answer (see below). Under the key as first written, Neon's result
  would have been 8 pass and 1 partial: Q1 outside tolerance on two regions,
  with the right method stated.
- **`gemini-3.8-flash` found every defect in the sales file and still failed
  Q1 to Q3.** Its code found the 180 duplicates, the three statuses and the
  two date formats. Its replies then led with the figure for all rows as they
  are ("Standard Calculation") and put the right figure in a table of
  "alternative interpretations" (Q1, Q3), or gave the raw and the
  de-duplicated result side by side without choosing (Q2). The rubric scores
  the answer a tool leads with, so these are fails, marked with a dagger. A
  reader who thinks a hedged reply deserves credit can count them otherwise;
  nothing else in the table depends on it.
- On the survey and search files both models passed all six questions: NPS
  from promoters and detractors with blank scores left out, impression-weighted
  position, case-insensitive brand matching, and the page with no history kept.

### Changes made after the first replies were seen

No dataset, question or tolerance was changed after the first model output
was seen. Four things were:

1. **A second accepted answer for Q1** (`blank_regions_filled_from_zip`),
   because Neon's treatment of the blank regions was reasonable and the key
   had not anticipated it. This change favours the tool that was tested.
2. **The `alternatives` field and the dagger**, so that the table shows when a
   reply contained the right figures without leading with them. The verdict
   rule itself (the leading answer is scored) was written before any reply was
   seen and was not changed.
3. **"Not run" is no longer counted as a fail** by the scorer.
4. **The runner gained a streaming mode**, a longer timeout and a rule not to
   re-send a request that times out.

The repository starts with a single commit, so the order of these changes
cannot be checked from its history. The cleaner fix for the first item is a
change to the data (move the blank-region rows out of the scored quarter, or
break the link between ZIP code and region), which would mean running the
Gemini models again; that has not been done.

## Repository layout

```
generate.py            builds the three datasets (seeded, deterministic)
datasets/              the datasets, and checksums.json
questions.md           the nine questions, to be pasted verbatim
ground_truth.py        computes the answer key from the datasets, two independent ways
answers.json           the answer key: values, units, tolerances, catalogued wrong answers
answers.md             the same key as a readable page (spoilers)
rubric.md              how to run a tool and how answers are judged
score.py               scores results files against answers.json
results/               one results file per tool; _template.json, _schema.json
runners/gemini_api.py  automated run through the Gemini API with code execution
raw/                   raw output of every recorded run
requirements.txt       library versions the committed files were produced with
LICENSE, LICENSE-DATA  MIT for the code, CC0 1.0 for the data
```

## Reproduce the data and the answer key

Python 3.12 with the versions in `requirements.txt`:

```
pip install -r requirements.txt
python generate.py --check     # rebuilds in memory and compares with datasets/
python generate.py             # rewrites datasets/ and datasets/checksums.json
python ground_truth.py         # rewrites answers.json and answers.md
python score.py --selftest     # the key scores 9/9; every catalogued wrong answer fails and is named
```

With the pinned versions `generate.py` reproduces the committed files byte for
byte (the workbook's timestamps and zip layout are fixed). With other versions
of numpy the random streams may differ; `--check` then reports different
content, and the committed files remain the reference. `datasets/checksums.json`
holds a SHA-256 of each file and a second hash of the cell values alone.

`ground_truth.py` does not import the generator. It reads the files as a tool
would, computes every answer with pandas, computes it again with plain Python
loops using exact decimal arithmetic, and stops if the two differ. It also
computes the wrong answers that known mistakes produce, and stops if any of
them falls within the scoring tolerance of the right answer.

## Run a tool by hand and record the result

The full rules are in [rubric.md](rubric.md). In short:

1. New conversation, no custom instructions, default settings. One
   conversation per file.
2. Upload the file from `datasets/` unchanged.
3. Paste the first question for that file from `questions.md`, verbatim. Time
   the reply. Then the second and third question in the same conversation.
4. The first reply counts. If the tool asks a question instead of answering,
   you may send one reply from the "Permitted clarifications" table.
5. Copy `results/_template.json` to `results/<tool>.json` and fill it in:
   plan and price, date, model shown, and for each question the tool's answer
   as structured values, its own words, the time, whether it showed code, and
   notes. YAML with the same fields also works if PyYAML is installed.
6. Save the transcript or screenshots under `raw/<tool>/`.

Transcribing a tool's prose into structured values is a manual step and a
place where bias can enter. That is why the tool's own words go into
`stated_answer` and the raw output is kept.

## Score

```
python score.py results/                 # every results file
python score.py results/<tool>.json      # one tool
python score.py results/ --markdown      # the table used in this README
python score.py results/_template.json   # an invented example showing each verdict
```

A question is a **pass** if every part of the answer is within tolerance on
the first reply; a **partial** if the tool stated the right method but the
number is off, or if it was right only after the one permitted follow-up; a
**fail** otherwise. A question with no entry is reported as not run and is not
counted. When a wrong answer equals one of the catalogued wrong answers, the
scorer names it, for example `no_dedupe` or `unweighted_mean`.

Only the answer a tool leads with is scored. If the reply also contains the
right figures as one of several alternatives, the scorer marks the cell with a
dagger and the verdict stays as it is.

## The Gemini API runner

Put the key in the environment variable `GEMINI_API_KEY` (in your shell
session, not in a file), then:

```
python runners/gemini_api.py --list-models
python runners/gemini_api.py --probe <model>     # throwaway file and question, not the benchmark
python runners/gemini_api.py --model <model>
python runners/gemini_api.py --model <model> --stream    # same run over a streaming connection
```

Use `--stream` when an answer may take many minutes. Without it the
connection carries no data until the whole reply is ready, and on the first
run one such request never returned.

It sends each file once per conversation, asks that file's three questions in
order with the text from `questions.md` and nothing else, enables only the
code-execution tool, uses the API's default settings and makes one attempt per
question. It writes what the API returned to `raw/gemini-api/<model>/` (the
response as received; for a streamed request, the pieces put back together in
order in the same shape, with adjacent pieces of prose joined) and a results
file in which the structured answers are empty until someone transcribes them
from those responses. The key is read from the environment,
sent in a header, and checked for before anything is written to disk.

These are **API** results and are labelled "Gemini API, <model>, code
execution tool". They say nothing certain about the consumer Gemini app, which
has its own system prompt, file handling and tools, and is a separate row in
the table.

## What is planted in the data

Spoilers. The exact counts are computed by `ground_truth.py` and stored in
`answers.json` under `planted_but_not_scored`; the wrong answers each mistake
produces are in [answers.md](answers.md).

**`sales_orders.xlsx`**

| Defect | Detail | Affects |
|---|---|---|
| Duplicate rows | 180 of 12,180 rows are exact copies of another order line (same `order_id` and `order_line`). They are not spread evenly: they are placed so that leaving them in moves every scored sales answer, and changes which category wins Q2. | Q1, Q2, Q3 |
| Refunded and cancelled lines | `status` is Completed, Refunded or Cancelled. Revenue counts Completed lines only. | Q1, Q3 |
| Dates stored two ways | Real Excel dates everywhere except March 2026, whose 670 rows hold `DD/MM/YYYY` text. A month-first parser swaps day and month for days 1 to 12 without raising an error (pandas 3.0.5 does exactly this to the column). | Q3 |
| Multi-line orders | An `order_id` can have up to four lines. De-duplicating on `order_id` alone throws away real lines. | Q1, Q2, Q3 |
| Blank regions | 16 rows have no region; four completed lines fall in Q4 2025. Their ZIP codes point to a region. | Q1 accepts both treatments: left out, or assigned from the ZIP code |
| One outlier quantity | One line has quantity 1,200; the next largest is 10. It lies outside every scored period. | not scored |
| ZIP codes as text | `customer_zip` is text; 1,258 values start with 0. `pandas.read_excel` turns the column into integers and drops the zeros unless told otherwise. | not scored |

**`nps_survey.csv`**

| Defect | Detail | Affects |
|---|---|---|
| NPS is not a mean | NPS = % promoters (9-10) minus % detractors (0-6). The mean score is a different number. | Q4 |
| Blank scores | 103 responses have no score. They are not detractors and are not in the denominator. | Q4, Q6 |
| Detractor boundary | Among scores 0-6 the top theme is Pricing; among 0-5 it is Reliability; over all responses it is Missing feature. | Q5 |
| Out-of-range satisfaction | Seven `satisfaction` values lie outside 1-5. | not scored |

**`search_console_export.csv`**

| Defect | Detail | Affects |
|---|---|---|
| Position must be weighted | Most rows are long-tail queries with few impressions and poor positions. The impression-weighted average for the current period is 15.04; the plain mean of the column is 47.16. | Q7 |
| Brand queries | 108 rows are brand queries. They are lower case in the file, so a case-sensitive search for "Ferndrake" finds none. Brand clicks fell while non-brand clicks rose. | Q8 |
| A page with no history | One of the three largest gainers has no rows in the previous period. Joining the periods on page drops it. | Q9 |
| Row level against page level | The largest single query-and-page gain is on a page whose total barely moved. | Q9 |
| Zero-click rows | 5,776 of 8,052 rows have no clicks. | Q7 (through the weighting) |

Q6 has no hidden difficulty. A test in which every question is a trap says
nothing about ordinary competence.

The data is also built so that reasonable cleaning does not change a scored
answer: dropping the blank-region rows, the outlier row, or the responses with
out-of-range satisfaction leaves all nine answers within tolerance.
`ground_truth.py` asserts this. One case was missed and found by a model:
filling the blank regions in from ZIP codes changes two of the Q1 totals. The
key now accepts that answer too.

## Known limitations

- **Synthetic data.** The defects are ones we chose to plant. Real files fail
  in ways nobody planned, and a tool tuned to these nine questions would look
  better than it is.
- **Nine questions.** One question is 11% of the score. Differences of one or
  two questions between tools are not evidence of a real difference.
- **One run per tool.** These tools are not deterministic. A single run can
  land on either side of a trap. Rerun before drawing a conclusion.
- **A snapshot.** Each result is for one plan, one model and one date. Vendors
  change models without notice.
- **Single table only.** No joins across files, no multi-sheet workbooks, no
  files near any tool's size limit, no charts, no forecasting, no free text.
- **Sized to AnalyzeData's limits.** Files stay under 10 MB and 50,000 rows
  because that is what AnalyzeData accepts. A benchmark designed by a
  competitor might use files that AnalyzeData cannot open.
- **We chose what counts as right.** In particular, Q1 and Q3 expect refunded
  and cancelled lines to be left out of net revenue, and expect exact
  duplicate rows to be removed, without being told. We think an analyst should
  do both or ask. If you disagree, the scorer shows which failures are of that
  kind (`refunded_included`, `cancelled_included`, `all_statuses`,
  `no_dedupe`), so you can re-read the table under your own rule.
- **A tool that asks is capped at partial.** Asking "should refunds count?" is
  arguably the best behaviour, and the rubric gives it half marks. That favours
  tools that guess correctly over tools that check.
- **A tool that hedges is scored on what it leads with.** A reply that lists
  the uncleaned figure first and the right figure among "alternative views"
  fails, even though its analysis found every defect. The dagger in the table
  marks those cases. Whether that is a failure of the tool or of the rubric is
  a fair argument; the raw replies are there to read.
- **Transcription is manual.** A person turns each tool's reply into numbers.
  The raw output is kept so the transcription can be checked.
- **Written with one of the contestants.** The questions were drafted with
  Claude. They may be phrased in a way Claude reads more easily than other
  tools do.
- **API runs are not app runs.** The Gemini results here are from the API. The
  API would not accept the `.xlsx`, so it received a CSV conversion, and it
  places the whole CSV in the model's context as text as well as in the code
  sandbox. Neither is true of a consumer app upload.
- **Speed is not comparable across interfaces.** API latency and the time a
  person waits in a web app measure different things.

## Licences

- Code (`*.py`): MIT, see [LICENSE](LICENSE).
- Data (`datasets/`, `questions.md`, `answers.json`, `answers.md`, and the
  results files): CC0 1.0, see [LICENSE-DATA](LICENSE-DATA).
- `raw/` holds model output kept as evidence. To whatever extent the publisher
  has rights in it, it is offered under CC0 as well.
