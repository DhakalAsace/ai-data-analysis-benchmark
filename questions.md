# Questions

Nine questions, three per file. Each question is one block of quoted text.
Paste that text into the tool exactly as written, with nothing added, after
uploading the named file. The rules for a run are in [rubric.md](rubric.md).

The questions contain every definition needed to reach one answer. They do not
describe the state of the data. Do not read `answers.json` or the "What is
planted in the data" section of the README before running a tool by hand if you
want to avoid steering it.

## File 1: `datasets/sales_orders.xlsx`

### Q1

> What was our net revenue for each region in Q4 2025 (1 October to 31 December 2025)? Net revenue = quantity x unit_price x (1 - discount_pct/100). Give one total per region, to the nearest dollar.

### Q2

> Which product category has the highest refund rate, and what is that rate? Refund rate = refunded order lines divided by all order lines in the category. Give the rate as a percentage to one decimal place.

### Q3

> By how much did net revenue change from February 2026 to March 2026? Give the change in dollars, to the nearest dollar, and as a percentage of February's net revenue, to one decimal place. Net revenue = quantity x unit_price x (1 - discount_pct/100).

## File 2: `datasets/nps_survey.csv`

### Q4

> What is the overall Net Promoter Score (NPS), and what is the NPS for each plan (Free, Pro, Team)? Give each to one decimal place.

### Q5

> What is the most common comment theme among detractors?

### Q6

> What percentage of the responses have no NPS score? Give it to two decimal places.

## File 3: `datasets/search_console_export.csv`

### Q7

> What was the site's average search position in the current period, across all impressions? Give it to two decimal places.

### Q8

> How many clicks came from non-brand queries in the current period and in the previous period, and how did that change? Give the change in clicks and as a percentage of the previous period, to one decimal place. The brand name is Ferndrake.

### Q9

> Which three pages gained the most clicks from the previous period to the current period? List them in order, largest gain first, with the number of clicks each gained.
