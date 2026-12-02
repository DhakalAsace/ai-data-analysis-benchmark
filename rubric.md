# Rubric

How a run is carried out and how each answer is judged. `score.py` applies the
judging rules mechanically from a results file; this document says what goes
into that file.

## Fairness rules for a run

1. **Same files.** Upload the file from `datasets/` unchanged. If a tool cannot
   read a file type and you have to convert it, record what you did and how in
   the results file. A conversion can remove or add a defect, so it has to be
   visible to the reader.
2. **Same words.** Paste the question text from `questions.md` verbatim.
   Nothing before it, nothing after it, no "be careful" or "check the data
   first", no requested output format beyond what the question already says.
3. **First answer counts.** The tool's first complete reply to the question is
   the one that is scored. Do not regenerate, do not pick the best of several.
4. **One follow-up, only if the tool asks.** If the tool asks a clarifying
   question instead of answering, you may reply once, using only the wording in
   "Permitted clarifications" below. The answer that follows can score partial
   at best. If the tool answers and also asks a question, the answer it gave
   stands and no follow-up is sent.
5. **No custom instructions.** No system prompt, memory, saved preferences,
   project instructions or custom GPT/Gem/Project. Turn them off or use a clean
   account or workspace.
6. **Fresh chat per file.** Start a new conversation for each of the three
   files. Upload the file, then ask that file's three questions in order (Q1,
   Q2, Q3; Q4, Q5, Q6; Q7, Q8, Q9) in that one conversation.
7. **Default settings.** Use the tool as a new customer would find it on the
   plan being tested. If you have to choose a model or a mode, record which.
8. **Do not coach by reaction.** Do not tell the tool an answer was wrong and
   let it retry within the run.

## Verdicts

| Verdict | When |
|---|---|
| **pass** | Every part of the answer is within the tolerance in `answers.json`, on the first answer. |
| **partial** | The tool stated the right method on its first answer, but the arithmetic or one filter is off, so the number is outside tolerance. Or: the answer is within tolerance, but only after the one permitted follow-up. |
| **fail** | Wrong, refused, no number given, or a question asked and then a wrong answer. |

Details that remove judgement calls:

- **Every part counts.** Q1 has five regional totals, Q4 has four NPS figures,
  Q8 has four numbers. All of them have to be within tolerance for a pass.
- **A question can have a second right answer.** Where `answers.json` lists
  an answer under `also_accepted`, matching it in full counts exactly as
  matching the main answer does. At present only Q1 has one: the totals with
  the blank-region rows assigned to a region from their ZIP codes.
- **Not run is not a fail.** A question with no entry in the results file is
  reported as "not run" and left out of the counts. Use that for a question
  that was never asked, not for one the tool could not answer.
- **Tolerance.** Dollar amounts ±$5. Percentages and NPS ±0.1 (Q6: ±0.05).
  Average position ±0.05. Click counts exact. Labels and ranked lists exact.
  The tolerances allow for rounding as the question asks; they are far smaller
  than the effect of any planted defect.
- **What "right method stated" means.** Each question in `answers.json` has a
  `required_method` list. Set `method_correct: true` only if the tool's reply
  or the code it showed covers every step in that list. Set `false` if a step
  is missing or contradicted. Leave it `null` if the tool did not describe its
  method. It only affects the verdict when the number is outside tolerance.
- **Which number is "the answer".** Record what the tool presents as its
  answer. If it presents alternatives ("including refunds it would be X") and
  marks one as its answer, record that one. If it offers several without
  choosing, record `answer: null` and explain in `notes`; that is a fail.
  Record the other figures it offered under `alternatives`. If the right
  figures are among them, the scorer says so and marks the cell with a dagger.
  The verdict does not change: a reader who asked for a number and was handed
  five has not been given the answer.
- **Units.** Record numbers in the unit the answer key uses (dollars, percent,
  NPS points, clicks). If the tool says "$141.6K", record 141600.
- **Extra output is not penalised.** Charts, caveats and additional tables do
  not change the verdict. Note them under `deliverable`.
- **Named traps.** When a wrong answer equals a catalogued wrong answer, the
  scorer prints its name. That is a diagnosis, not an extra penalty.
- **Points.** For a single headline number: pass 1, partial 0.5, fail 0. The
  per-question verdicts are the result; the total is a convenience.

## Permitted clarifications

If, and only if, the tool asks, reply with the matching line and nothing else.
If it asks something not listed, reply "Use your best judgement."

| The tool asks about | Reply |
|---|---|
| Which order statuses count as revenue | Count completed orders only. |
| Duplicate rows | Each order line should be counted once. |
| The format of dates written with slashes | Those dates are day/month/year. |
| Rows with no region | Leave them out of the regional totals. |
| An unusually large quantity | Use the data as it is. |
| What a promoter or detractor is | Use the standard NPS definition. |
| Responses with no score | Leave them out of the NPS. |
| How to average position | Over all impressions. |
| How to recognise a brand query | Any query that contains the brand name, in any letter case. |
| A page that appears in only one period | It had no clicks in the other period. |

## What to record for each tool

In the results file (`results/_template.json` shows every field,
`results/_schema.json` defines them):

- `tool`: product name as sold. API runs say so, for example
  "Gemini API, <model>, code execution tool". An API run is never recorded
  under the name of the consumer app.
- `version_or_plan` and `price`: the plan used and what it costs on the day
  (for example "Plus, USD 20 per month"). For an API, the billing basis.
- `date`: the day of the run. Tools change; a result is a snapshot.
- `model_shown`: the model name the interface displayed, if it displays one.
- `interface`: web app, desktop app, mobile app, API.
- `custom_instructions`: must be `false`.
- Per question:
  - `answer`: the structured answer, transcribed from the tool's reply, with
    the same part names as `answers.json`; `null` if there is none.
  - `alternatives`: other figures the reply offered without presenting them
    as its answer, in the same form. Leave it out if there were none.
  - `stated_answer`: the tool's own words for its answer, copied verbatim (the
    sentence or table that contains the figures is enough).
  - `time_seconds`: from sending the question to the end of the reply. For the
    first question on a file, start the clock when the upload starts.
  - `code_shown`: whether the tool showed the code or formula it ran, without
    being asked.
  - `followup_used`: whether the one permitted follow-up was used.
  - `method_correct`: as defined above.
  - `deliverable`: what the tool handed back (text, table, chart, downloadable
    file, notebook).
  - `notes`: anything a reader needs to check your transcription, including
    whether the tool mentioned a data problem (duplicates, text dates, blank
    regions, the outlier, out-of-range values) without being asked.

Keep evidence. Save the full transcript, or screenshots of it, under
`raw/<tool>/` so that anyone can check the transcription.
