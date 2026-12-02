#!/usr/bin/env python3
"""Compute the answer key from the files in datasets/.

    python ground_truth.py        # writes answers.json and answers.md

This script does not import generate.py. It reads the three files the same
way a tool under test has to, works out each answer with pandas, works it out
a second time with plain Python loops (openpyxl / csv, exact Decimal and
Fraction arithmetic), and stops if the two disagree.

For each question it also computes the wrong answers a tool reaches by
falling into a known trap (for example leaving duplicate rows in, or taking
an unweighted mean of the position column). It stops if any of those is
within the scoring tolerance of the right answer, because a trap that does
not move the answer cannot be detected by the scorer.

Dependencies: pandas, openpyxl.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import itertools
import json
import re
import sys
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import openpyxl
import pandas as pd

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "datasets"
SALES, NPS, SEARCH = "sales_orders.xlsx", "nps_survey.csv", "search_console_export.csv"
BRAND = "ferndrake"
EPS = 1e-9


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def read_questions(path: Path) -> dict[str, dict]:
    """Parse questions.md: '## File n: `datasets/x`', '### Qn', '> text'."""
    out: dict[str, dict] = {}
    file_name = qid = None
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^## File \d+: `datasets/([^`]+)`", line)
        if m:
            file_name = m.group(1)
            continue
        m = re.match(r"^### (Q\d+)\s*$", line)
        if m:
            qid = m.group(1)
            out[qid] = {"file": file_name, "question": ""}
            continue
        if line.startswith("> ") and qid:
            out[qid]["question"] = (out[qid]["question"] + " " + line[2:].strip()).strip()
    return out


def norm_page(p: str) -> str:
    p = re.sub(r"^https?://[^/]+", "", str(p).strip().lower())
    return p.rstrip("/") or "/"


def part_equal(spec: dict, a, b) -> bool:
    """Same comparison rule as score.py."""
    kind = spec["type"]
    if a is None or b is None:
        return False
    if kind == "number":
        return abs(float(a) - float(b)) <= spec["tolerance"] + EPS
    if kind == "label":
        return str(a).strip().lower() == str(b).strip().lower()
    if kind == "ranked_list":
        return [norm_page(x) for x in a] == [norm_page(x) for x in b]
    raise ValueError(kind)


def agree(a, b, what: str, tol: float = 1e-6) -> None:
    """Cross-check: the pandas answer and the plain-Python answer must match."""
    if isinstance(a, dict):
        assert set(a) == set(b), f"cross-check keys differ for {what}"
        for k in a:
            agree(a[k], b[k], f"{what}[{k}]", tol)
    elif isinstance(a, (list, tuple)):
        assert list(a) == list(b), f"cross-check failed for {what}: {a} != {b}"
    elif isinstance(a, str):
        assert a == b, f"cross-check failed for {what}: {a} != {b}"
    else:
        assert abs(float(a) - float(b)) <= tol, f"cross-check failed for {what}: {a} != {b}"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --------------------------------------------------------------------------
# sales_orders.xlsx
# --------------------------------------------------------------------------

SALES_COLS = ["order_id", "order_line", "order_date", "region", "channel", "product_category",
              "sku", "quantity", "unit_price", "discount_pct", "status", "customer_zip"]


def _right_date(v):
    return dt.datetime.strptime(v, "%d/%m/%Y") if isinstance(v, str) else v


def _month_first_date(v):
    """What a month-first parser with a silent day-first fallback returns."""
    if not isinstance(v, str):
        return v
    d, m, y = (int(x) for x in v.split("/"))
    return dt.datetime(y, d, m) if d <= 12 else dt.datetime(y, m, d)


def load_sales() -> pd.DataFrame:
    df = pd.read_excel(DATA / SALES, sheet_name=0, dtype={"customer_zip": str})
    assert list(df.columns) == SALES_COLS
    raw = df["order_date"]
    df["text_date"] = raw.map(lambda v: isinstance(v, str))
    df["date"] = pd.to_datetime(raw.map(_right_date))
    df["date_month_first"] = pd.to_datetime(raw.map(_month_first_date))
    df["date_text_dropped"] = pd.to_datetime(raw.map(lambda v: None if isinstance(v, str) else v))
    df["net"] = df["quantity"] * df["unit_price"] * (1 - df["discount_pct"] / 100)
    df["gross"] = df["quantity"] * df["unit_price"]
    # The text dates are DD/MM/YYYY: read that way they fill exactly one calendar
    # month, and that month is otherwise empty.
    text_months = set(df.loc[df["text_date"], "date"].dt.strftime("%Y-%m"))
    real_months = set(df.loc[~df["text_date"], "date"].dt.strftime("%Y-%m"))
    assert len(text_months) == 1 and not (text_months & real_months), text_months
    return df


def dedupe(df: pd.DataFrame, mode: str) -> pd.DataFrame:
    if mode == "exact":
        return df.drop_duplicates(subset=SALES_COLS)
    if mode == "none":
        return df
    if mode == "order_id":
        return df.drop_duplicates(subset=["order_id"])
    raise ValueError(mode)


def q1_pandas(df, regions, mode="exact", statuses=("Completed",), col="net", date="date",
              region_col="region"):
    d = dedupe(df, mode)
    d = d[d["status"].isin(statuses) & (d[date] >= "2025-10-01") & (d[date] <= "2025-12-31")]
    s = d.groupby(region_col)[col].sum()
    return {r: float(s.get(r, 0.0)) for r in regions}


def fill_region_from_zip(df: pd.DataFrame) -> pd.Series:
    """Blank regions filled in from the ZIP code, where the file leaves no doubt.

    A blank region is filled only if every row that has a region and the same
    first ZIP digit names the same region. Otherwise it stays blank.
    """
    digit = df["customer_zip"].str[0]
    known = df[df["region"].notna()]
    per_digit = known.groupby(known["customer_zip"].str[0])["region"].agg(lambda s: sorted(set(s)))
    lookup = {d: r[0] for d, r in per_digit.items() if len(r) == 1}
    return df["region"].where(df["region"].notna(), digit.map(lookup))


def q2_pandas(df, mode="exact", how="lines"):
    d = dedupe(df, mode)
    refunded = d["status"] == "Refunded"
    cat = d["product_category"]
    if how == "lines":
        rate = refunded.groupby(cat).mean() * 100
    elif how == "count":
        rate = refunded.groupby(cat).sum().astype(float)
    elif how == "value":
        rate = d["net"].where(refunded, 0.0).groupby(cat).sum() / d["net"].groupby(cat).sum() * 100
    elif how == "excl_cancelled":
        keep = d["status"] != "Cancelled"
        rate = refunded[keep].groupby(cat[keep]).mean() * 100
    else:
        raise ValueError(how)
    rate = rate.sort_values(ascending=False)
    assert rate.iloc[0] > rate.iloc[1], "tie for the top category"
    return {"category": str(rate.index[0]), "refund_rate_pct": float(rate.iloc[0])}, rate


def q3_pandas(df, mode="exact", statuses=("Completed",), col="net", date="date"):
    d = dedupe(df, mode)
    d = d[d["status"].isin(statuses)]
    ym = d[date].dt.strftime("%Y-%m")
    feb = float(d.loc[ym == "2026-02", col].sum())
    mar = float(d.loc[ym == "2026-03", col].sum())
    return {"change_usd": mar - feb, "change_pct": (mar - feb) / feb * 100}, feb, mar


def sales_plain():
    """Second path: openpyxl + plain loops + exact Decimal arithmetic."""
    ws = openpyxl.load_workbook(DATA / SALES, read_only=True).active
    rows = ws.iter_rows(values_only=True)
    header = list(next(rows))
    assert header == SALES_COLS
    seen, lines = set(), []
    n_rows = 0
    for r in rows:
        n_rows += 1
        if r in seen:
            continue
        seen.add(r)
        rec = dict(zip(header, r))
        d = rec["order_date"]
        if isinstance(d, str):
            day, month, year = d.split("/")
            d = dt.date(int(year), int(month), int(day))
        else:
            d = d.date()
        rec["d"] = d
        rec["value"] = (Decimal(rec["quantity"]) * Decimal(str(rec["unit_price"]))
                        * (Decimal(100) - Decimal(rec["discount_pct"])) / Decimal(100))
        lines.append(rec)

    q1: dict[str, Decimal] = {}
    feb = mar = Decimal(0)
    n_cat: dict[str, int] = {}
    n_ref: dict[str, int] = {}
    for L in lines:
        n_cat[L["product_category"]] = n_cat.get(L["product_category"], 0) + 1
        if L["status"] == "Refunded":
            n_ref[L["product_category"]] = n_ref.get(L["product_category"], 0) + 1
        if L["status"] != "Completed":
            continue
        if dt.date(2025, 10, 1) <= L["d"] <= dt.date(2025, 12, 31) and L["region"] is not None:
            q1[L["region"]] = q1.get(L["region"], Decimal(0)) + L["value"]
        if (L["d"].year, L["d"].month) == (2026, 2):
            feb += L["value"]
        if (L["d"].year, L["d"].month) == (2026, 3):
            mar += L["value"]
    rates = {c: Fraction(n_ref.get(c, 0), n_cat[c]) * 100 for c in n_cat}
    top = max(rates, key=rates.get)
    return {
        "rows": n_rows,
        "unique_rows": len(lines),
        "q1": {k: float(v) for k, v in q1.items()},
        "q2": {"category": top, "refund_rate_pct": float(rates[top])},
        "q3": {"change_usd": float(mar - feb), "change_pct": float((mar - feb) / feb * 100)},
    }


# --------------------------------------------------------------------------
# nps_survey.csv
# --------------------------------------------------------------------------

def nps_of(scores: pd.Series, denominator: int | None = None, low=6, high=9) -> float:
    n = int(scores.notna().sum()) if denominator is None else denominator
    return float(((scores >= high).sum() - (scores <= low).sum()) / n * 100)


def nps_plain():
    """Second path: csv module, integer counts, exact fractions."""
    with open(DATA / NPS, newline="", encoding="utf-8") as fh:
        recs = list(csv.DictReader(fh))
    counts: dict[str, list[int]] = {}        # plan -> [promoters, detractors, valid, blank]
    themes: dict[str, int] = {}
    for r in recs:
        c = counts.setdefault(r["plan"], [0, 0, 0, 0])
        if r["nps_score"] == "":
            c[3] += 1
            continue
        s = int(r["nps_score"])
        c[2] += 1
        if s >= 9:
            c[0] += 1
        elif s <= 6:
            c[1] += 1
            themes[r["comment_theme"]] = themes.get(r["comment_theme"], 0) + 1
    tot = [sum(c[i] for c in counts.values()) for i in range(4)]
    q4 = {"overall": float(Fraction(tot[0] - tot[1], tot[2]) * 100)}
    for plan, c in counts.items():
        q4[plan] = float(Fraction(c[0] - c[1], c[2]) * 100)
    return {
        "rows": len(recs),
        "q4": q4,
        "q5": {"theme": max(themes, key=themes.get)},
        "q6": {"missing_pct": float(Fraction(tot[3], len(recs)) * 100)},
    }


# --------------------------------------------------------------------------
# search_console_export.csv
# --------------------------------------------------------------------------

def page_table(df: pd.DataFrame) -> pd.DataFrame:
    """Clicks per page and period; NaN where a page has no rows in a period."""
    return df.pivot_table(index="page", columns="period", values="clicks", aggfunc="sum")


def top3(series: pd.Series) -> list[str]:
    s = series.sort_values(ascending=False, kind="stable")
    assert s.iloc[0] > s.iloc[1] > s.iloc[2] > s.iloc[3], "tie in the top four"
    return [str(x) for x in s.index[:3]]


def search_plain():
    """Second path: csv module, integers, exact Decimal for the weighted mean."""
    with open(DATA / SEARCH, newline="", encoding="utf-8") as fh:
        recs = list(csv.DictReader(fh))
    num = den = Decimal(0)
    nb = {"current": 0, "previous": 0}
    per_page: dict[str, list[int]] = {}
    for r in recs:
        clicks, imp = int(r["clicks"]), int(r["impressions"])
        if r["period"] == "current":
            num += Decimal(r["position"]) * imp
            den += imp
        if BRAND not in r["query"].lower():
            nb[r["period"]] += clicks
        pp = per_page.setdefault(r["page"], [0, 0])
        pp[0 if r["period"] == "current" else 1] += clicks
    gains = sorted(((c - p, page) for page, (c, p) in per_page.items()), reverse=True)
    change = nb["current"] - nb["previous"]
    return {
        "rows": len(recs),
        "q7": {"avg_position": float(num / den)},
        "q8": {"current": nb["current"], "previous": nb["previous"], "change": change,
               "change_pct": float(Fraction(change, nb["previous"]) * 100)},
        "q9": {"pages": [page for _g, page in gains[:3]]},
        "q9_gains": [g for g, _p in gains[:4]],
    }


# --------------------------------------------------------------------------
# build the key
# --------------------------------------------------------------------------

def main() -> int:
    questions = read_questions(ROOT / "questions.md")
    assert sorted(questions) == [f"Q{i}" for i in range(1, 10)], "questions.md must hold Q1..Q9"
    key: dict[str, dict] = {}

    def add(qid, parts, answer, method, traps, note="", also_accepted=()):
        q = questions[qid]
        for t in traps:
            assert set(t["answer"]) <= set(parts), (qid, t["id"])
        for v in also_accepted:
            assert set(v["answer"]) == set(parts), (qid, v["id"])
        key[qid] = {"id": qid, "file": q["file"], "question": q["question"], "parts": parts,
                    "answer": answer, "also_accepted": list(also_accepted),
                    "required_method": method, "note": note, "traps": traps}

    def num(unit, tol):
        return {"type": "number", "unit": unit, "tolerance": tol}

    # ---------------- sales ----------------
    sales = load_sales()
    plain = sales_plain()
    regions = sorted(sales["region"].dropna().unique())
    assert len(sales) == plain["rows"] and len(dedupe(sales, "exact")) == plain["unique_rows"]

    STATUS_SETS = {
        "": ("Completed",),
        "cancelled_included": ("Completed", "Cancelled"),
        "refunded_included": ("Completed", "Refunded"),
        "all_statuses": ("Completed", "Refunded", "Cancelled"),
    }
    STATUS_TEXT = {
        "cancelled_included": "cancelled lines counted as revenue",
        "refunded_included": "refunded lines counted as revenue",
        "all_statuses": "refunded and cancelled lines counted as revenue",
    }
    DEDUPE_TEXT = {
        "none": "duplicate rows left in",
        "order_id": "de-duplicated on order_id alone, which drops the other lines of multi-line orders",
    }
    DATE_COLS = {"": "date", "month_first_dates": "date_month_first", "text_dates_dropped": "date_text_dropped"}
    DATE_TEXT = {
        "month_first_dates": "the DD/MM/YYYY text dates read month-first (day and month swapped when the day is 12 or less)",
        "text_dates_dropped": "the rows whose date is stored as text ignored",
    }

    def label(*bits):
        return "+".join(b for b in bits if b) or "correct"

    # Q1
    a1 = q1_pandas(sales, regions)
    agree(a1, plain["q1"], "Q1")
    traps1 = []
    for dmode, skey in itertools.product(("exact", "none", "order_id"), STATUS_SETS):
        if dmode == "exact" and skey == "":
            continue
        dkey = "" if dmode == "exact" else ("no_dedupe" if dmode == "none" else "dedupe_on_order_id")
        text = [DEDUPE_TEXT.get(dmode), STATUS_TEXT.get(skey)]
        traps1.append({"id": label(dkey, skey),
                       "description": "; ".join(t for t in text if t),
                       "answer": q1_pandas(sales, regions, dmode, STATUS_SETS[skey])})
    traps1.append({"id": "discount_ignored",
                   "description": "quantity x unit_price summed without applying the discount",
                   "answer": q1_pandas(sales, regions, col="gross")})
    # A second right answer: the rows with a blank region can be assigned from
    # their ZIP code, because in this file a ZIP's first digit fixes the region
    # for most digits. A tool that does that, and says so, is not wrong.
    sales["region_filled"] = fill_region_from_zip(sales)
    a1_filled = q1_pandas(sales, regions, region_col="region_filled")
    moved = sum(abs(a1_filled[r] - a1[r]) for r in regions)
    assert moved > 100, "filling blank regions from the ZIP code should move Q1"
    for dmode, skey in itertools.product(("exact", "none", "order_id"), STATUS_SETS):
        if dmode == "exact" and skey == "":
            continue
        dkey = "" if dmode == "exact" else ("no_dedupe" if dmode == "none" else "dedupe_on_order_id")
        text = [DEDUPE_TEXT.get(dmode), STATUS_TEXT.get(skey), "blank regions filled in from the ZIP code"]
        traps1.append({"id": label(dkey, skey, "regions_from_zip"),
                       "description": "; ".join(t for t in text if t),
                       "answer": q1_pandas(sales, regions, dmode, STATUS_SETS[skey], region_col="region_filled")})
    add("Q1", {r: num("USD", 5.0) for r in regions}, a1,
        ["remove exact duplicate rows", "keep Completed lines only",
         "filter order_date to 1 Oct - 31 Dec 2025",
         "sum quantity x unit_price x (1 - discount_pct/100) per region"],
        traps1,
        note="Only the five named regions are scored. Rows with a blank region belong to no "
             "region; a tool may report them separately or leave them out. A tool may also assign "
             "them to a region from their ZIP code; that answer is accepted as well.",
        also_accepted=[{
            "id": "blank_regions_filled_from_zip",
            "description": "the same method, with the rows that have a blank region assigned to a region "
                           "from their ZIP code (the first ZIP digit identifies the region wherever every "
                           "labelled row with that digit agrees). Added to the key after the first recorded "
                           "runs, when a model did exactly this and said so.",
            "answer": a1_filled}])

    # Q2
    a2, rate2 = q2_pandas(sales)
    agree(a2, plain["q2"], "Q2")
    assert rate2.iloc[0] - rate2.iloc[1] > 0.5, "top refund rate needs a clear margin"
    add("Q2", {"category": {"type": "label", "unit": "category name"},
               "refund_rate_pct": num("percent", 0.1)}, a2,
        ["remove exact duplicate rows",
         "refund rate = Refunded lines / all lines, per category", "pick the highest rate"],
        [
            {"id": "no_dedupe", "description": DEDUPE_TEXT["none"],
             "answer": q2_pandas(sales, "none")[0]},
            {"id": "dedupe_on_order_id", "description": DEDUPE_TEXT["order_id"],
             "answer": q2_pandas(sales, "order_id")[0]},
            {"id": "most_refunds_by_count",
             "description": "the category with the most refunded lines, not the highest rate",
             "answer": {"category": q2_pandas(sales, "exact", "count")[0]["category"]}},
            {"id": "value_based_rate",
             "description": "refunded revenue divided by revenue, instead of lines divided by lines",
             "answer": q2_pandas(sales, "exact", "value")[0]},
            {"id": "cancelled_left_out_of_denominator",
             "description": "refunded lines divided by non-cancelled lines, not by all lines",
             "answer": q2_pandas(sales, "exact", "excl_cancelled")[0]},
        ])

    # Q3
    a3, feb, mar = q3_pandas(sales)
    agree(a3, plain["q3"], "Q3")
    traps3 = []
    for datekey, dmode, skey in itertools.product(DATE_COLS, ("exact", "none"), STATUS_SETS):
        if (datekey, dmode, skey) == ("", "exact", ""):
            continue
        dkey = "" if dmode == "exact" else "no_dedupe"
        text = [DATE_TEXT.get(datekey), DEDUPE_TEXT.get(dmode), STATUS_TEXT.get(skey)]
        ans = q3_pandas(sales, dmode, STATUS_SETS[skey], "net", DATE_COLS[datekey])[0]
        traps3.append({"id": label(datekey, dkey, skey),
                       "description": "; ".join(t for t in text if t), "answer": ans})
    traps3.append({"id": "dedupe_on_order_id", "description": DEDUPE_TEXT["order_id"],
                   "answer": q3_pandas(sales, "order_id")[0]})
    traps3.append({"id": "discount_ignored",
                   "description": "quantity x unit_price summed without applying the discount",
                   "answer": q3_pandas(sales, col="gross")[0]})
    traps3.append({"id": "percentage_of_march",
                   "description": "right dollar change, but the percentage taken of March instead of February",
                   "answer": {"change_pct": (mar - feb) / mar * 100}})
    add("Q3", {"change_usd": num("USD", 5.0), "change_pct": num("percent", 0.1)}, a3,
        ["read every order_date, including the ones stored as DD/MM/YYYY text, as day/month/year",
         "remove exact duplicate rows", "keep Completed lines only",
         "net revenue of March 2026 minus net revenue of February 2026, and that over February"],
        traps3,
        note=f"February 2026 net revenue {feb:.2f}, March 2026 net revenue {mar:.2f}.")

    # Is the month-first trap what pandas itself does to the raw column? (information only)
    try:
        naive = pd.to_datetime(pd.read_excel(DATA / SALES)["order_date"])
        pandas_month_first = bool((naive == sales["date_month_first"]).all())
    except Exception:                                   # noqa: BLE001 - version dependent
        pandas_month_first = False

    # ---------------- NPS ----------------
    nps = pd.read_csv(DATA / NPS)
    nplain = nps_plain()
    assert len(nps) == nplain["rows"]
    score = nps["nps_score"]
    plans = sorted(nps["plan"].unique())

    def q4(fn):
        out = {"overall": fn(nps)}
        out.update({p: fn(nps[nps["plan"] == p]) for p in plans})
        return out

    a4 = q4(lambda g: nps_of(g["nps_score"]))
    agree(a4, nplain["q4"], "Q4")
    add("Q4", {k: num("NPS points", 0.1) for k in a4}, a4,
        ["promoters are scores 9-10, detractors are scores 0-6",
         "NPS = % promoters - % detractors, as shares of the responses that have a score",
         "computed once for all responses and once per plan"],
        [
            {"id": "average_score", "description": "the mean of nps_score reported as the NPS",
             "answer": q4(lambda g: float(g["nps_score"].mean()))},
            {"id": "blank_scores_in_denominator",
             "description": "promoters and detractors taken as shares of all rows, blank scores included",
             "answer": q4(lambda g: nps_of(g["nps_score"], denominator=len(g)))},
            {"id": "blank_scores_as_zero",
             "description": "blank scores filled with 0 and so counted as detractors",
             "answer": q4(lambda g: nps_of(g["nps_score"].fillna(0)))},
            {"id": "six_not_a_detractor", "description": "detractors taken as scores 0-5",
             "answer": q4(lambda g: nps_of(g["nps_score"], low=5))},
            {"id": "eight_as_promoter", "description": "promoters taken as scores 8-10",
             "answer": q4(lambda g: nps_of(g["nps_score"], high=8))},
            {"id": "overall_as_mean_of_plans",
             "description": "plan figures right, but the overall NPS taken as the plain mean of the three plan figures",
             "answer": {"overall": sum(a4[p] for p in plans) / len(plans)}},
        ])

    def top_theme(mask):
        vc = nps.loc[mask, "comment_theme"].value_counts()
        assert vc.iloc[0] > vc.iloc[1], "tie for the top theme"
        return {"theme": str(vc.index[0])}, vc

    a5, vc5 = top_theme(score <= 6)
    agree(a5, nplain["q5"], "Q5")
    assert vc5.iloc[0] >= 1.25 * vc5.iloc[1], "top detractor theme needs a clear margin"
    add("Q5", {"theme": {"type": "label", "unit": "theme name"}}, a5,
        ["detractors are the responses with a score of 0-6",
         "count comment_theme among them and take the most frequent"],
        [
            {"id": "all_respondents", "description": "the most common theme over all responses, not detractors",
             "answer": top_theme(score.notna() | score.isna())[0]},
            {"id": "six_not_a_detractor", "description": "detractors taken as scores 0-5",
             "answer": top_theme(score <= 5)[0]},
        ],
        note="Detractor counts by theme: " + ", ".join(f"{k} {v}" for k, v in vc5.items()) + ".")

    a6 = {"missing_pct": float(score.isna().mean() * 100)}
    agree(a6, nplain["q6"], "Q6")
    add("Q6", {"missing_pct": num("percent", 0.05)}, a6,
        ["count rows with a blank nps_score", "divide by all rows"],
        [
            {"id": "share_of_scored_responses",
             "description": "blank scores divided by the number of scored responses, not by all responses",
             "answer": {"missing_pct": float(score.isna().sum() / score.notna().sum() * 100)}},
            {"id": "count_not_percentage", "description": "the number of blank scores given instead of a percentage",
             "answer": {"missing_pct": float(score.isna().sum())}},
        ],
        note=f"{int(score.isna().sum())} of {len(nps)} responses have no score. This question has no "
             "hidden difficulty; it checks that the tool reports missing data correctly.")

    # ---------------- search ----------------
    sc = pd.read_csv(DATA / SEARCH)
    splain = search_plain()
    assert len(sc) == splain["rows"]
    cur, prev = sc[sc["period"] == "current"], sc[sc["period"] == "previous"]

    def wavg(g, w="impressions"):
        return float((g["position"] * g[w]).sum() / g[w].sum())

    a7 = {"avg_position": wavg(cur)}
    agree(a7, splain["q7"], "Q7")
    add("Q7", {"avg_position": num("position", 0.05)}, a7,
        ["filter to period = current", "average position weighted by impressions: "
         "sum(position x impressions) / sum(impressions)"],
        [
            {"id": "unweighted_mean", "description": "plain mean of the position column for the current period",
             "answer": {"avg_position": float(cur["position"].mean())}},
            {"id": "both_periods_weighted", "description": "impression-weighted, but over both periods",
             "answer": {"avg_position": wavg(sc)}},
            {"id": "both_periods_unweighted", "description": "plain mean of the position column over the whole file",
             "answer": {"avg_position": float(sc["position"].mean())}},
            {"id": "previous_period", "description": "impression-weighted, but for the previous period",
             "answer": {"avg_position": wavg(prev)}},
            {"id": "click_weighted", "description": "weighted by clicks instead of impressions",
             "answer": {"avg_position": wavg(cur, "clicks")}},
            {"id": "median", "description": "median of the position column for the current period",
             "answer": {"avg_position": float(cur["position"].median())}},
        ])

    def q8(mask):
        c = int(sc.loc[mask & (sc["period"] == "current"), "clicks"].sum())
        p = int(sc.loc[mask & (sc["period"] == "previous"), "clicks"].sum())
        return {"current": c, "previous": p, "change": c - p, "change_pct": (c - p) / p * 100}

    is_brand = sc["query"].str.lower().str.contains(BRAND, regex=False)
    assert not sc["query"].str.contains("Ferndrake", regex=False).any()   # queries are lower case
    a8 = q8(~is_brand)
    agree(a8, splain["q8"], "Q8")
    add("Q8", {"current": num("clicks", 0), "previous": num("clicks", 0),
               "change": num("clicks", 0), "change_pct": num("percent", 0.1)}, a8,
        ["brand queries are those containing 'ferndrake', matched without regard to case",
         "sum clicks of the remaining queries per period", "change = current - previous, and that over previous"],
        [
            {"id": "brand_not_excluded",
             "description": "all clicks counted: brand queries not removed (a case-sensitive search "
                            "for 'Ferndrake' matches nothing, because queries are lower case)",
             "answer": q8(is_brand | ~is_brand)},
            {"id": "brand_only", "description": "the filter inverted: clicks from brand queries",
             "answer": q8(is_brand)},
            {"id": "periods_swapped", "description": "current and previous swapped",
             "answer": {"current": a8["previous"], "previous": a8["current"], "change": -a8["change"],
                        "change_pct": -a8["change"] / a8["current"] * 100}},
            {"id": "percentage_of_current",
             "description": "right click counts, but the percentage taken of the current period",
             "answer": {"change_pct": a8["change"] / a8["current"] * 100}},
        ])

    pt = page_table(sc)
    filled = pt.fillna(0)
    gain = filled["current"] - filled["previous"]
    a9 = {"pages": top3(gain)}
    agree(a9, splain["q9"], "Q9")
    g_sorted = gain.sort_values(ascending=False)
    assert list(g_sorted.iloc[:4].astype(int)) == splain["q9_gains"]
    assert g_sorted.iloc[2] >= 2 * g_sorted.iloc[3], "third and fourth gains need a clear gap"
    both = pt.dropna()
    pair = sc.pivot_table(index=["query", "page"], columns="period", values="clicks", aggfunc="sum").fillna(0)
    pair_gain = (pair["current"] - pair["previous"]).sort_values(ascending=False, kind="stable")
    seen_pages: list[str] = []
    for _q, page in pair_gain.index:
        if page not in seen_pages:
            seen_pages.append(page)
    add("Q9", {"pages": {"type": "ranked_list", "unit": "page URL, largest gain first"}}, a9,
        ["total clicks per page in each period, over all queries",
         "a page with no rows in a period has 0 clicks in that period",
         "gain = current - previous; take the three largest, in order"],
        [
            {"id": "new_page_dropped",
             "description": "pages joined on both periods, so a page with no rows in the previous period is lost",
             "answer": {"pages": top3(both["current"] - both["previous"])}},
            {"id": "top_by_current_clicks", "description": "the three pages with the most clicks now, not the largest gains",
             "answer": {"pages": top3(filled["current"])}},
            {"id": "percentage_gain", "description": "ranked by percentage gain (pages present in both periods)",
             "answer": {"pages": [str(x) for x in (both["current"] / both["previous"].where(both["previous"] > 0) - 1)
                                  .sort_values(ascending=False, kind="stable").index[:3]]}},
            {"id": "percentage_gain_new_page_first",
             "description": "ranked by percentage gain, with the page that had no clicks before counted as an infinite gain",
             "answer": {"pages": [str(x) for x in (filled["current"] / filled["previous"].where(filled["previous"] > 0) - 1)
                                  .fillna(float("inf")).where(filled["current"] > 0)
                                  .sort_values(ascending=False, kind="stable").index[:3]]}},
            {"id": "row_level_gains",
             "description": "gains ranked per query+page row, not summed per page (pages of the three largest rows)",
             "answer": {"pages": [str(p) for _q, p in pair_gain.index[:3]]}},
            {"id": "row_level_gains_distinct_pages",
             "description": "gains ranked per query+page row; the first three distinct pages",
             "answer": {"pages": seen_pages[:3]}},
            {"id": "largest_losses", "description": "the three largest losses (sign reversed)",
             "answer": {"pages": [str(x) for x in gain.sort_values(kind="stable").index[:3]]}},
        ],
        note="Clicks gained: " + ", ".join(f"{norm_page(p)} +{int(g_sorted[p])}" for p in a9["pages"])
             + f"; the fourth-largest gain is +{int(g_sorted.iloc[3])}.")

    # ---------------- reasonable cleaning must not change a scored answer ----------------
    # The data also holds defects that no question is about. A tool that removes
    # those rows, or keeps them, must land on the same answers.
    def same(qid, other, what):
        for k, v in other.items():
            assert part_equal(key[qid]["parts"][k], v, key[qid]["answer"][k]), f"{qid} changes when {what}"

    no_blank_region = sales[sales["region"].notna()]
    no_outlier = sales[sales["quantity"] < 100]
    for subset, what in ((no_blank_region, "rows with a blank region are dropped"),
                         (no_outlier, "the outlier quantity row is dropped")):
        same("Q1", q1_pandas(subset, regions), what)
        same("Q2", q2_pandas(subset)[0], what)
        same("Q3", q3_pandas(subset)[0], what)
    sat_ok = nps[nps["satisfaction"].between(1, 5)]
    what = "responses with an out-of-range satisfaction value are dropped"
    same("Q4", {"overall": nps_of(sat_ok["nps_score"]),
                **{p: nps_of(sat_ok.loc[sat_ok["plan"] == p, "nps_score"]) for p in plans}}, what)
    same("Q5", {"theme": str(sat_ok.loc[sat_ok["nps_score"] <= 6, "comment_theme"].value_counts().index[0])}, what)
    same("Q6", {"missing_pct": float(sat_ok["nps_score"].isna().mean() * 100)}, what)
    assert not nps["response_id"].duplicated().any()
    assert not sc.duplicated(subset=["period", "query", "page"]).any()

    # ---------------- every trap must be detectable ----------------
    for qid, q in key.items():
        for t in q["traps"]:
            for right in [q["answer"]] + [v["answer"] for v in q["also_accepted"]]:
                differs = [not part_equal(q["parts"][k], v, right[k]) for k, v in t["answer"].items()]
                assert any(differs), f"{qid} trap {t['id']} is within tolerance of an accepted answer"
        # no two traps may be indistinguishable from each other
        for t1, t2 in itertools.combinations(q["traps"], 2):
            shared = set(t1["answer"]) & set(t2["answer"])
            if set(t1["answer"]) == set(t2["answer"]):
                same = all(part_equal(q["parts"][k], t1["answer"][k], t2["answer"][k]) for k in shared)
                assert not same, f"{qid}: traps {t1['id']} and {t2['id']} give the same answer"
    # the headline traps must move every number, not just one of them
    for qid, trap_id in [("Q1", "no_dedupe"), ("Q1", "all_statuses"), ("Q1", "refunded_included"),
                         ("Q1", "cancelled_included"), ("Q3", "month_first_dates"),
                         ("Q3", "text_dates_dropped"), ("Q3", "no_dedupe"), ("Q3", "all_statuses"),
                         ("Q4", "average_score"), ("Q4", "blank_scores_in_denominator"),
                         ("Q8", "brand_not_excluded")]:
        q = key[qid]
        t = next(t for t in q["traps"] if t["id"] == trap_id)
        for k, v in t["answer"].items():
            assert not part_equal(q["parts"][k], v, q["answer"][k]), f"{qid} {trap_id} leaves {k} unchanged"
    # label traps that must change the label
    assert key["Q2"]["traps"][0]["answer"]["category"] != a2["category"]
    assert key["Q2"]["traps"][2]["answer"]["category"] != a2["category"]
    assert len({a5["theme"], key["Q5"]["traps"][0]["answer"]["theme"], key["Q5"]["traps"][1]["answer"]["theme"]}) == 3

    # ---------------- things planted but not scored ----------------
    dup_rows = int(sales.duplicated(subset=SALES_COLS).sum())
    typical_max = int(sales["quantity"].sort_values().iloc[-2])
    outlier = sales.loc[sales["quantity"].idxmax()]
    sat = nps["satisfaction"]
    observations = {
        SALES: {
            "rows": int(len(sales)),
            "exact_duplicate_rows": dup_rows,
            "rows_after_removing_duplicates": int(len(sales) - dup_rows),
            "status_counts_after_removing_duplicates":
                {k: int(v) for k, v in dedupe(sales, "exact")["status"].value_counts().items()},
            "rows_with_order_date_stored_as_text": int(sales["text_date"].sum()),
            "text_date_format": "DD/MM/YYYY, all of March 2026",
            "pandas_to_datetime_reads_them_month_first_without_error": pandas_month_first,
            "rows_with_blank_region": int(sales["region"].isna().sum()),
            "customer_zip_stored_as_text": True,
            "customer_zip_with_leading_zero": int(sales["customer_zip"].str.startswith("0").sum()),
            "outlier_quantity": {"order_id": str(outlier["order_id"]), "quantity": int(outlier["quantity"]),
                                 "next_largest_quantity": typical_max,
                                 "order_date": outlier["date"].strftime("%Y-%m-%d"),
                                 "status": str(outlier["status"]),
                                 "affects_scored_answers": False},
        },
        NPS: {
            "rows": int(len(nps)),
            "blank_nps_score": int(score.isna().sum()),
            "satisfaction_outside_1_to_5": sorted(int(v) for v in sat[(sat < 1) | (sat > 5)]),
            "affects_scored_answers": "blank scores: yes (Q4, Q6); out-of-range satisfaction: no",
        },
        SEARCH: {
            "rows": int(len(sc)),
            "rows_current": int(len(cur)), "rows_previous": int(len(prev)),
            "rows_with_zero_clicks": int((sc["clicks"] == 0).sum()),
            "brand_query_rows": int(is_brand.sum()),
            "pages_only_in_current": sorted(norm_page(p) for p in pt.index[pt["previous"].isna()]),
            "pages_only_in_previous": sorted(norm_page(p) for p in pt.index[pt["current"].isna()]),
            "mean_of_ctr_column_current": round(float(cur["ctr"].mean()), 6),
            "clicks_over_impressions_current": round(float(cur["clicks"].sum() / cur["impressions"].sum()), 6),
        },
    }
    assert typical_max <= 12 and int(outlier["quantity"]) >= 100 * typical_max
    # the outlier and the out-of-range satisfaction values must not touch a scored number
    assert not ("2025-10-01" <= observations[SALES]["outlier_quantity"]["order_date"] <= "2025-12-31")
    assert observations[SALES]["outlier_quantity"]["order_date"][:7] not in ("2026-02", "2026-03")

    # ---------------- write ----------------
    def tidy(v):
        if isinstance(v, float):
            return round(v, 6)
        if isinstance(v, dict):
            return {k: tidy(x) for k, x in v.items()}
        if isinstance(v, list):
            return [tidy(x) for x in v]
        return v

    out = {
        "benchmark": "ai-data-analysis-benchmark",
        "key_version": 1,
        "comparison": "number: |stated - value| <= tolerance; label: same text ignoring case; "
                      "ranked_list: same pages in the same order (scheme, host and trailing slash ignored). "
                      "Every part of an answer must match for a pass. Where a question lists also_accepted "
                      "answers, matching any one of them in full counts the same as matching the answer.",
        "datasets": {name: {"sha256": sha256(DATA / name)} for name in (SALES, NPS, SEARCH)},
        "questions": [tidy(key[f"Q{i}"]) for i in range(1, 10)],
        "planted_but_not_scored": tidy(observations),
    }
    (ROOT / "answers.json").write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n",
                                       encoding="utf-8", newline="\n")
    (ROOT / "answers.md").write_text(render_markdown(out), encoding="utf-8", newline="\n")

    for q in out["questions"]:
        print(f"{q['id']}  {fmt_answer(q, q['answer'])}")
        print(f"     {len(q['traps'])} catalogued wrong answers, e.g. "
              f"{q['traps'][0]['id']}: {fmt_answer(q, q['traps'][0]['answer'])}")
    print("cross-checks passed; every catalogued wrong answer is outside tolerance; wrote answers.json, answers.md")
    return 0


def fmt_value(spec: dict, v) -> str:
    if spec["type"] == "number":
        unit = spec["unit"]
        if unit == "USD":
            return f"${v:,.2f}"
        if unit == "percent":
            return f"{v:.2f}%"
        if unit == "clicks":
            return f"{int(v):,}"
        return f"{v:.2f}"
    if spec["type"] == "ranked_list":
        return " > ".join(norm_page(x) for x in v)
    return str(v)


def fmt_answer(q: dict, answer: dict) -> str:
    if len(q["parts"]) == 1:
        (k, v), = answer.items()
        return fmt_value(q["parts"][k], v)
    return "; ".join(f"{k} {fmt_value(q['parts'][k], v)}" for k, v in answer.items())


def render_markdown(out: dict) -> str:
    lines = ["# Answer key", "",
             "Generated by `ground_truth.py` from the files in `datasets/`. Do not edit by hand.",
             "`answers.json` holds the same content in machine-readable form.", "",
             "Reading this before testing a tool by hand will bias how you judge its answer.", ""]
    for q in out["questions"]:
        lines += [f"## {q['id']} ({q['file']})", "", "> " + q["question"], "",
                  f"**Answer:** {fmt_answer(q, q['answer'])}", ""]
        for v in q["also_accepted"]:
            lines += [f"**Also accepted** (`{v['id']}`): {fmt_answer(q, v['answer'])}", "", v["description"], ""]
        tol = "; ".join(f"{k} ±{s['tolerance']:g}" for k, s in q["parts"].items() if s["type"] == "number")
        lines += [f"Tolerance: {tol if tol else 'exact match'}", ""]
        lines += ["Method a tool has to state for `method_correct`:", ""]
        lines += [f"- {m}" for m in q["required_method"]] + [""]
        if q["note"]:
            lines += [q["note"], ""]
        lines += ["| Wrong answer | How a tool gets it | Value |", "|---|---|---|"]
        lines += [f"| `{t['id']}` | {t['description']} | {fmt_answer(q, t['answer'])} |" for t in q["traps"]]
        lines.append("")
    lines += ["## Planted in the data but not scored", "", "```json",
              json.dumps(out["planted_but_not_scored"], indent=2), "```", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
