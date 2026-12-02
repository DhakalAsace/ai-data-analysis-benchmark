#!/usr/bin/env python3
"""Generate the three synthetic benchmark datasets.

    python generate.py            # write datasets/ and datasets/checksums.json
    python generate.py --check    # rebuild in memory and compare with what is on disk

Everything is synthetic. There are no real people, companies or sites in the
data: customers are not represented at all, SKUs and order IDs are invented,
and the search data belongs to a fictional shop on the reserved ".example"
top-level domain.

The output is deterministic: a fixed seed, no use of the clock, fixed
workbook timestamps and a fixed zip layout for the .xlsx. With the library
versions pinned in requirements.txt the files are byte-identical on every
run. The files committed to the repository are the canonical ones.

The datasets contain deliberate real-world defects. They are listed in
README.md and in the answer key, not in questions.md.

Dependencies: numpy, pandas, openpyxl.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import io
import json
import re
import sys
import zipfile
from pathlib import Path

import numpy as np
import openpyxl
import pandas as pd

SEED = 20261202
ROOT = Path(__file__).resolve().parent
OUT_DIR = ROOT / "datasets"

# A fixed "document created" time for the workbook, so the file is byte-stable.
FIXED_DOC_TIME = dt.datetime(2026, 1, 1, 0, 0, 0)
FIXED_ZIP_TIME = (2026, 1, 1, 0, 0, 0)


def alloc(n: int, probs) -> np.ndarray:
    """Split n into integer counts proportional to probs (largest remainder)."""
    p = np.asarray(probs, dtype=float)
    p = p / p.sum()
    raw = p * n
    base = np.floor(raw).astype(int)
    rem = int(n - base.sum())
    order = np.argsort(-(raw - base), kind="stable")
    base[order[:rem]] += 1
    return base


# --------------------------------------------------------------------------
# 1. sales_orders.xlsx
# --------------------------------------------------------------------------

SALES_COLUMNS = [
    "order_id", "order_line", "order_date", "region", "channel",
    "product_category", "sku", "quantity", "unit_price", "discount_pct",
    "status", "customer_zip",
]

REGIONS = ["Northeast", "Southeast", "Midwest", "Southwest", "West"]
REGION_P = [0.22, 0.20, 0.19, 0.14, 0.25]
REGION_ZIP_DIGITS = {
    "Northeast": "01", "Southeast": "23", "Midwest": "456",
    "Southwest": "78", "West": "89",
}
CHANNELS = ["Web", "Marketplace", "Retail partner", "Phone"]
CHANNEL_P = [0.55, 0.20, 0.15, 0.10]

# category: (sku prefix, share of order lines, price low, price high, refund rate)
CATEGORIES = {
    "Chairs":      ("CHR", 0.24, 89, 349, 0.064),
    "Accessories": ("ACC", 0.20, 6, 49, 0.035),
    "Lighting":    ("LGT", 0.17, 24, 129, 0.078),
    "Storage":     ("STO", 0.15, 19, 159, 0.042),
    "Desks":       ("DSK", 0.14, 199, 649, 0.050),
    "Audio":       ("AUD", 0.10, 39, 249, 0.092),
}
CANCEL_RATE = 0.04
SKUS_PER_CATEGORY = 8

SALES_START = dt.date(2025, 1, 1)
SALES_END = dt.date(2026, 6, 30)
N_ORDER_LINES = 12_000
N_DUPLICATES = 180                      # 1.5% of 12,000
TEXT_DATE_MONTH = (2026, 3)             # stored as DD/MM/YYYY text
OUTLIER_QUANTITY = 1200


def build_sales(rng: np.random.Generator) -> list[list]:
    days = [SALES_START + dt.timedelta(days=i)
            for i in range((SALES_END - SALES_START).days + 1)]
    weekday_w = [1.0, 1.05, 1.05, 1.0, 0.95, 0.70, 0.60]
    w = np.array([
        (1.0 + 0.25 * i / len(days))
        * weekday_w[d.weekday()]
        * (1.35 if d.month in (11, 12) else 1.0)
        for i, d in enumerate(days)
    ])
    w = w / w.sum()

    # ---- catalogue -------------------------------------------------------
    skus, sku_cat, sku_price, sku_w = [], [], [], []
    for cat, (prefix, share, lo, hi, _r) in CATEGORIES.items():
        prices = np.sort(rng.integers(lo, hi + 1, size=SKUS_PER_CATEGORY))
        pop = rng.dirichlet(np.full(SKUS_PER_CATEGORY, 4.0))
        for k in range(SKUS_PER_CATEGORY):
            skus.append(f"{prefix}-{101 + k}")
            sku_cat.append(cat)
            sku_price.append(float(prices[k]) - 0.01)
            sku_w.append(share * float(pop[k]))
    sku_w = np.array(sku_w) / np.sum(sku_w)

    # ---- orders ----------------------------------------------------------
    n_lines = rng.choice([1, 2, 3, 4], size=9000, p=[0.55, 0.25, 0.13, 0.07])
    cum = np.cumsum(n_lines)
    k = int(np.searchsorted(cum, N_ORDER_LINES))
    n_lines = n_lines[: k + 1].copy()
    n_lines[-1] -= int(cum[k] - N_ORDER_LINES)
    n_orders = len(n_lines)
    assert int(n_lines.sum()) == N_ORDER_LINES and int(n_lines.min()) >= 1

    day_idx = np.sort(rng.choice(len(days), size=n_orders, p=w))
    o_region = rng.choice(REGIONS, size=n_orders, p=REGION_P)
    o_channel = rng.choice(CHANNELS, size=n_orders, p=CHANNEL_P)
    o_zip = []
    for r in o_region:
        first = rng.choice(list(REGION_ZIP_DIGITS[str(r)]))
        o_zip.append(str(first) + f"{int(rng.integers(0, 10_000)):04d}")

    lines = []   # one dict per order line
    for o in range(n_orders):
        chosen = rng.choice(len(skus), size=int(n_lines[o]), replace=False, p=sku_w)
        for ln, s in enumerate(chosen, start=1):
            lines.append({
                "order_id": f"SO-{100001 + o}",
                "order_line": ln,
                "order_date": days[int(day_idx[o])],
                "region": str(o_region[o]),
                "channel": str(o_channel[o]),
                "product_category": sku_cat[int(s)],
                "sku": skus[int(s)],
                "quantity": int(rng.choice(
                    np.arange(1, 11),
                    p=[0.42, 0.24, 0.13, 0.08, 0.05, 0.03, 0.02, 0.015, 0.01, 0.005])),
                "unit_price": sku_price[int(s)],
                "discount_pct": int(rng.choice(
                    [0, 5, 10, 15, 20, 25], p=[0.55, 0.12, 0.15, 0.08, 0.07, 0.03])),
                "status": "Completed",
                "customer_zip": o_zip[o],
                "_order": o,
            })
    n = len(lines)

    # ---- status: exact refund / cancel counts per category -----------------
    for cat, (_p, _s, _lo, _hi, refund_rate) in CATEGORIES.items():
        idx = np.array([i for i, L in enumerate(lines) if L["product_category"] == cat])
        rng.shuffle(idx)
        n_ref = int(round(refund_rate * len(idx)))
        n_can = int(round(CANCEL_RATE * len(idx)))
        for i in idx[:n_ref]:
            lines[int(i)]["status"] = "Refunded"
        for i in idx[n_ref:n_ref + n_can]:
            lines[int(i)]["status"] = "Cancelled"

    def value(L):
        return L["quantity"] * L["unit_price"] * (1 - L["discount_pct"] / 100)

    def in_q4_2025(L):
        return dt.date(2025, 10, 1) <= L["order_date"] <= dt.date(2025, 12, 31)

    def in_month(L, y, m):
        return L["order_date"].year == y and L["order_date"].month == m

    # ---- one data-entry outlier quantity ----------------------------------
    cand = [i for i, L in enumerate(lines)
            if in_month(L, 2025, 8) and L["status"] == "Completed"
            and L["product_category"] == "Accessories" and L["quantity"] == 2]
    outlier = int(rng.choice(cand))
    lines[outlier]["quantity"] = OUTLIER_QUANTITY

    # ---- a handful of blank regions (whole orders) -------------------------
    # Three fall in Q4 2025, so a by-region table for that quarter has revenue
    # that belongs to no region. None fall in February or March 2026.
    q4_orders = sorted({L["_order"] for L in lines
                        if in_q4_2025(L) and L["status"] == "Completed"})
    other_orders = sorted({L["_order"] for L in lines
                           if not in_q4_2025(L) and not in_month(L, 2026, 2)
                           and not in_month(L, 2026, 3)
                           and L["_order"] != lines[outlier]["_order"]})
    blank_orders = set(int(x) for x in rng.choice(q4_orders, size=3, replace=False))
    blank_orders |= set(int(x) for x in rng.choice(other_orders, size=5, replace=False))
    for L in lines:
        if L["_order"] in blank_orders:
            L["region"] = None

    # ---- duplicates: order lines that were exported twice -------------------
    # Not spread evenly. They are placed so that skipping de-duplication moves
    # every scored sales answer by more than the scoring tolerance.
    chosen: list[int] = []

    def pick(pool, k):
        pool = [i for i in pool if i not in chosen and i != outlier]
        got = [int(x) for x in rng.choice(pool, size=k, replace=False)]
        chosen.extend(got)

    pick([i for i, L in enumerate(lines)
          if L["product_category"] == "Lighting" and L["status"] == "Refunded"], 45)
    for r in REGIONS:
        pick([i for i, L in enumerate(lines)
              if L["region"] == r and in_q4_2025(L)
              and L["status"] == "Completed" and value(L) >= 50], 3)
    pick([i for i, L in enumerate(lines)
          if in_month(L, 2026, 2) and L["status"] == "Completed" and value(L) >= 50], 2)
    pick([i for i, L in enumerate(lines)
          if in_month(L, 2026, 3) and L["status"] == "Completed" and value(L) >= 100], 14)
    pick([i for i, L in enumerate(lines)
          if not in_month(L, 2026, 2) and not in_month(L, 2026, 3)
          and not (L["product_category"] == "Lighting" and L["status"] == "Refunded")],
         N_DUPLICATES - len(chosen))
    assert len(chosen) == N_DUPLICATES == len(set(chosen))

    keyed = [(float(i), 0, L) for i, L in enumerate(lines)]
    for j, i in enumerate(chosen):
        offset = int(rng.integers(1, 25))
        keyed.append((i + offset + 0.5, j + 1, lines[i]))
    keyed.sort(key=lambda t: (t[0], t[1]))

    # ---- to rows; one month of dates becomes DD/MM/YYYY text ----------------
    rows = []
    for _k, _j, L in keyed:
        d = L["order_date"]
        if (d.year, d.month) == TEXT_DATE_MONTH:
            d = d.strftime("%d/%m/%Y")
        rows.append([L["order_id"], L["order_line"], d, L["region"], L["channel"],
                     L["product_category"], L["sku"], L["quantity"], L["unit_price"],
                     L["discount_pct"], L["status"], L["customer_zip"]])
    return rows


def sales_xlsx_bytes(rows: list[list]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "orders"
    ws.append(SALES_COLUMNS)
    zip_col = SALES_COLUMNS.index("customer_zip") + 1
    date_col = SALES_COLUMNS.index("order_date") + 1
    for r, row in enumerate(rows, start=2):
        ws.append(row)
        ws.cell(row=r, column=zip_col).number_format = "@"          # text
        if isinstance(row[date_col - 1], dt.date):
            ws.cell(row=r, column=date_col).number_format = "yyyy-mm-dd"
    for col, width in zip("ABCDEFGHIJKL", (12, 10, 12, 12, 15, 17, 10, 9, 10, 12, 11, 13)):
        ws.column_dimensions[col].width = width
    wb.properties.creator = "generate.py"
    wb.properties.lastModifiedBy = "generate.py"
    wb.properties.created = FIXED_DOC_TIME
    wb.properties.modified = FIXED_DOC_TIME
    buf = io.BytesIO()
    wb.save(buf)
    return _stable_zip(buf.getvalue())


def _stable_zip(data: bytes) -> bytes:
    """Rewrite a zip with fixed member timestamps and a fixed 'modified' date."""
    stamp = FIXED_DOC_TIME.strftime("%Y-%m-%dT%H:%M:%SZ").encode()
    src = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as dst:
        for name in src.namelist():
            payload = src.read(name)
            if name == "docProps/core.xml":
                payload = re.sub(rb"(<dcterms:(created|modified)[^>]*>)[^<]*(</dcterms:)",
                                 lambda m: m.group(1) + stamp + m.group(3), payload)
            info = zipfile.ZipInfo(name, date_time=FIXED_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 0
            info.external_attr = 0
            dst.writestr(info, payload, compresslevel=9)
    return out.getvalue()


# --------------------------------------------------------------------------
# 2. nps_survey.csv
# --------------------------------------------------------------------------

NPS_COLUMNS = ["response_id", "submitted_at", "plan", "country", "nps_score",
               "satisfaction", "comment_theme", "tenure_months"]
THEMES = ["Pricing", "Onboarding", "Reliability", "Support", "Missing feature"]

# plan: (responses, blank scores, detractor share, passive share, promoter share)
PLANS = {
    "Free": (1240, 62, 0.28, 0.36, 0.36),
    "Pro":  (830, 29, 0.20, 0.33, 0.47),
    "Team": (430, 12, 0.14, 0.29, 0.57),
}
DETRACTOR_SPLIT = [0.04, 0.03, 0.06, 0.09, 0.13, 0.25, 0.40]     # scores 0..6
PASSIVE_SPLIT = [0.45, 0.55]                                     # scores 7, 8
PROMOTER_SPLIT = [0.55, 0.45]                                    # scores 9, 10
# theme mix by score band, in THEMES order
THEME_MIX = {
    "0-5":   [0.26, 0.10, 0.34, 0.18, 0.12],
    "6":     [0.55, 0.10, 0.10, 0.10, 0.15],
    "7-8":   [0.18, 0.16, 0.12, 0.14, 0.40],
    "9-10":  [0.10, 0.20, 0.10, 0.26, 0.34],
    "blank": [0.18, 0.16, 0.12, 0.14, 0.40],
}
COUNTRIES = ["US", "GB", "DE", "IN", "CA", "FR", "BR", "AU", "NL", "ES", "MX", "JP"]
COUNTRY_P = [0.34, 0.11, 0.08, 0.09, 0.07, 0.06, 0.06, 0.05, 0.04, 0.04, 0.03, 0.03]
# A few satisfaction values outside the 1-5 scale. They sit on rows chosen so
# that a tool which throws those responses away still gets the scored answers.
OUT_OF_RANGE_SATISFACTION = [
    (0, "Free", "9-10"), (6, "Free", "9-10"), (7, "Free", "7-8"), (11, "Free", "0-5"),
    (55, "Pro", "9-10"), (-1, "Pro", "7-8"), (0, "Pro", "7-8"),
]


def build_nps(rng: np.random.Generator) -> list[list]:
    recs = []
    for plan, (n, n_blank, p_det, p_pas, p_pro) in PLANS.items():
        probs = ([p_det * x for x in DETRACTOR_SPLIT]
                 + [p_pas * x for x in PASSIVE_SPLIT]
                 + [p_pro * x for x in PROMOTER_SPLIT])
        counts = alloc(n - n_blank, probs)
        scores = [s for s, c in enumerate(counts) for _ in range(int(c))] + [None] * n_blank
        recs.extend({"plan": plan, "nps_score": s} for s in scores)

    def band(s):
        if s is None:
            return "blank"
        return "0-5" if s <= 5 else "6" if s == 6 else "7-8" if s <= 8 else "9-10"

    for b, mix in THEME_MIX.items():
        idx = np.array([i for i, r in enumerate(recs) if band(r["nps_score"]) == b])
        rng.shuffle(idx)
        counts = alloc(len(idx), mix)
        pos = 0
        for theme, c in zip(THEMES, counts):
            for i in idx[pos:pos + int(c)]:
                recs[int(i)]["comment_theme"] = theme
            pos += int(c)

    for r in recs:
        s = r["nps_score"]
        if s is None:
            r["satisfaction"] = int(rng.choice([1, 2, 3, 4, 5], p=[0.08, 0.14, 0.30, 0.30, 0.18]))
        else:
            r["satisfaction"] = int(np.clip(round(1 + 4 * s / 10 + rng.normal(0, 0.7)), 1, 5))
        r["country"] = str(rng.choice(COUNTRIES, p=COUNTRY_P))
        r["tenure_months"] = int(min(72, rng.geometric(0.07) - 1))

    order = rng.permutation(len(recs))
    recs = [recs[int(i)] for i in order]

    start = dt.datetime(2026, 3, 2, 0, 0, 0)
    span = 84 * 24 * 3600                                   # twelve weeks
    secs = np.sort(rng.integers(0, span, size=len(recs)))
    for i, r in enumerate(recs):
        r["response_id"] = f"R-{i + 1:05d}"
        r["submitted_at"] = (start + dt.timedelta(seconds=int(secs[i]))).strftime("%Y-%m-%d %H:%M:%S")

    used: set[int] = set()
    for value, plan, score_band in OUT_OF_RANGE_SATISFACTION:
        pool = [i for i, r in enumerate(recs)
                if r["plan"] == plan and band(r["nps_score"]) == score_band and i not in used]
        i = int(rng.choice(pool))
        used.add(i)
        recs[i]["satisfaction"] = value

    return [[r["response_id"], r["submitted_at"], r["plan"], r["country"],
             "" if r["nps_score"] is None else r["nps_score"],
             r["satisfaction"], r["comment_theme"], r["tenure_months"]] for r in recs]


# --------------------------------------------------------------------------
# 3. search_console_export.csv
# --------------------------------------------------------------------------

SEARCH_COLUMNS = ["period", "query", "page", "clicks", "impressions", "ctr", "position"]
BRAND = "ferndrake"                       # fictional shop for indoor plants
HOST = "https://www.ferndrake.example"    # ".example" is a reserved TLD

PLANTS = [
    "monstera", "pothos", "snake plant", "peace lily", "spider plant", "zz plant",
    "rubber plant", "fiddle leaf fig", "boston fern", "calathea", "philodendron",
    "aloe vera", "jade plant", "string of pearls", "african violet", "orchid",
    "parlor palm", "croton", "dracaena", "english ivy", "maidenhair fern",
    "bird of paradise", "chinese evergreen", "prayer plant", "peperomia",
    "anthurium", "begonia", "hoya", "air plant", "ponytail palm", "cast iron plant",
    "money tree", "norfolk pine", "kentia palm", "staghorn fern", "nerve plant",
    "polka dot plant", "christmas cactus", "bromeliad", "yucca", "lucky bamboo",
    "areca palm", "arrowhead plant", "inch plant", "umbrella plant", "elephant ear",
    "asparagus fern", "dumb cane", "oxalis", "kalanchoe",
]
TEMPLATES = [
    "{p} care", "how to water {p}", "{p} yellow leaves", "{p} brown tips",
    "best soil for {p}", "{p} light requirements", "how to repot {p}",
    "{p} propagation", "is {p} toxic to cats", "{p} drooping", "buy {p} online",
    "{p} pot size", "{p} fertilizer", "how often to water {p}", "{p} root rot",
    "{p} low light", "{p} humidity", "{p} pests", "{p} leaves curling",
    "{p} price", "large {p} for sale", "{p} winter care", "why is my {p} dying",
    "{p} pruning", "{p} growth rate", "{p} toxic to dogs", "{p} leaf drop",
    "{p} delivery", "small {p}", "{p} care for beginners", "{p} watering schedule",
    "{p} in bathroom", "{p} soil mix recipe", "{p} leaves turning brown",
    "how big does {p} get", "{p} from cuttings", "{p} gift", "{p} in office",
    "{p} spots on leaves", "{p} not growing",
]
GENERIC_QUERIES = [
    "indoor plants for beginners", "low light indoor plants", "plants safe for cats",
    "self watering pots", "best pots for indoor plants", "plant gift delivery",
    "indoor plant subscription", "how to get rid of fungus gnats", "grow lights for houseplants",
    "air purifying plants", "office plants low maintenance", "hanging planters indoor",
    "potting mix for houseplants", "plant stand ideas", "terracotta vs plastic pots",
    "how to raise humidity for plants", "winter watering schedule houseplants",
    "watering houseplants in winter", "how often to water plants in winter",
    "houseplants winter dormancy", "bathroom plants no light", "pet safe houseplants",
    "ceramic planters with drainage", "moss pole for climbing plants", "leaf shine spray",
    "plant care calendar", "repotting houseplants guide", "houseplant fertilizer schedule",
    "bottom watering plants", "plants for dark hallway",
]
BRAND_QUERIES = [
    "ferndrake", "ferndrake plants", "ferndrake shop", "ferndrake login",
    "ferndrake discount code", "ferndrake reviews", "ferndrake delivery",
    "ferndrake shipping times", "ferndrake returns", "ferndrake gift card",
    "ferndrake subscription", "ferndrake plant care guides", "is ferndrake legit",
    "ferndrake customer service", "ferndrake monstera", "ferndrake self watering pots",
    "ferndrake coupon", "ferndrake order tracking", "ferndrake pots",
    "ferndrake near me", "ferndrake student discount", "ferndrake blog",
    "www ferndrake", "ferndrake contact", "ferndrake sale", "ferndrake plant subscription box",
]
BRAND_PAGES = ["/", "/shop", "/shipping", "/returns", "/account/login", "/gift-cards",
               "/subscriptions", "/contact", "/about", "/blog", "/guides"]
SHOP_PAGES = ["/shop/low-light-plants", "/shop/pet-safe-plants", "/shop/large-plants",
              "/shop/small-plants", "/shop/pots-and-planters", "/shop/self-watering-pots",
              "/shop/soil-and-fertilizer", "/shop/plant-gifts", "/shop/grow-lights"]
BLOG_PAGES = ["/blog/yellow-leaves-causes", "/blog/brown-tips-explained",
              "/blog/root-rot-rescue", "/blog/watering-mistakes", "/blog/low-light-plants-ranked",
              "/blog/pet-safe-plants-list", "/blog/repotting-step-by-step",
              "/blog/propagation-basics", "/blog/humidity-guide", "/blog/pest-identification",
              "/blog/fertilizer-basics", "/blog/choosing-a-pot-size"]
NEW_PAGE = "/guides/winter-watering-schedule"       # exists only in the current period
LOST_PAGE = "/blog/spring-repotting-checklist"      # exists only in the previous period
BROAD_GAIN_PAGE = "/guides/monstera-care"           # many small gains
SHOP_GAIN_PAGE = "/shop/self-watering-pots"         # a few larger gains
MIXED_PAGE = "/blog/low-light-plants-ranked"        # one big gain, many losses
SHOP_GAIN_QUERIES = [
    "self watering pots", "self watering pots for indoor plants", "best self watering planters",
    "self watering planter large", "how do self watering pots work", "self watering pot with reservoir",
    "self watering hanging planter", "ceramic self watering pot", "self watering pots review",
    "are self watering pots good", "self watering planter insert", "wick watering pots",
]


def _slug(s: str) -> str:
    return s.replace(" ", "-")


def build_search(rng: np.random.Generator) -> list[list]:
    def ctr_at(pos):
        return min(0.6, 0.30 * pos ** -1.05)

    pairs = []      # dicts: query, page, base impressions, base position, brand flag
    topic_blog = {
        "yellow leaves": "/blog/yellow-leaves-causes", "brown tips": "/blog/brown-tips-explained",
        "turning brown": "/blog/brown-tips-explained", "root rot": "/blog/root-rot-rescue",
        "water": "/blog/watering-mistakes", "low light": "/blog/low-light-plants-ranked",
        "toxic": "/blog/pet-safe-plants-list", "repot": "/blog/repotting-step-by-step",
        "propagation": "/blog/propagation-basics", "cuttings": "/blog/propagation-basics",
        "humidity": "/blog/humidity-guide", "pests": "/blog/pest-identification",
        "spots": "/blog/pest-identification", "fertilizer": "/blog/fertilizer-basics",
        "pot size": "/blog/choosing-a-pot-size",
    }
    shop_words = {"buy": "/shop", "for sale": "/shop/large-plants", "price": "/shop",
                  "delivery": "/shop/plant-gifts", "gift": "/shop/plant-gifts",
                  "small": "/shop/small-plants", "low light": "/shop/low-light-plants",
                  "toxic": "/shop/pet-safe-plants", "pot size": "/shop/pots-and-planters",
                  "soil": "/shop/soil-and-fertilizer", "fertilizer": "/shop/soil-and-fertilizer"}

    def add(query, page, z, primary):
        # z: popularity (standard normal). Popular pairs rank better.
        imp = float(np.exp(3.25 + 1.45 * z))
        pos = float(np.exp((3.05 if primary else 3.75) - 0.52 * z + 0.40 * rng.normal()))
        pairs.append({"query": query, "page": page, "imp": imp,
                      "pos": float(np.clip(pos, 1.0, 98.0)), "brand": False})

    for plant in PLANTS:
        guide = f"/guides/{_slug(plant)}-care"
        plant_pop = rng.normal(0, 0.5)
        if guide == BROAD_GAIN_PAGE:
            plant_pop = 1.15
        for t in TEMPLATES:
            if rng.random() < 0.10:
                continue                                   # not every query exists
            q = t.format(p=plant)
            z = plant_pop + rng.normal(0, 0.9)
            add(q, guide, z, True)
            for word, page in topic_blog.items():
                if word in q and rng.random() < 0.75:
                    add(q, page, z - 0.6 + rng.normal(0, 0.5), False)
                    break
            for word, page in shop_words.items():
                if word in q and rng.random() < 0.75:
                    add(q, page, z - 0.4 + rng.normal(0, 0.5), False)
                    break
            for chance in (0.55, 0.22):
                if rng.random() < chance:
                    add(q, str(rng.choice(BLOG_PAGES + SHOP_PAGES)), z - 1.4 + rng.normal(0, 0.5), False)
    for q in GENERIC_QUERIES:
        z = rng.normal(1.2, 0.7)
        targets = rng.choice(SHOP_PAGES + BLOG_PAGES, size=3, replace=False)
        for j, page in enumerate(targets):
            add(q, str(page), z - 0.7 * j, j == 0)
    for i, q in enumerate(SHOP_GAIN_QUERIES):
        add(q, SHOP_GAIN_PAGE, 2.5 - 0.12 * i + rng.normal(0, 0.2), True)
    for q in PLANTS[:16]:
        add(f"{q} self watering pot", SHOP_GAIN_PAGE, 0.9 + rng.normal(0, 0.4), True)
    for q in BRAND_QUERIES:
        n_pages = int(rng.integers(1, 4))
        targets = ["/"] + [str(p) for p in rng.choice(BRAND_PAGES[1:], size=n_pages - 1, replace=False)]
        head = q in ("ferndrake", "ferndrake plants", "ferndrake shop")
        for j, page in enumerate(targets):
            imp = float(np.exp(rng.normal(7.55 if head else 5.3, 0.5))) * (0.12 if j else 1.0)
            pairs.append({"query": q, "page": page, "imp": imp,
                          "pos": float(1.0 + abs(rng.normal(0, 0.25)) + 1.6 * j), "brand": True})

    # de-duplicate (query, page) pairs, keeping the first
    seen, uniq = set(), []
    for p in pairs:
        key = (p["query"], p["page"])
        if key not in seen:
            seen.add(key)
            uniq.append(p)
    pairs = uniq

    rows = []       # [period, query, page, clicks, impressions, position]

    def emit(period, p, imp_mult, ctr_mult=1.0):
        noise = 0.25 if p["brand"] else 1.0                # brand demand is steadier
        imp = int(max(1, round(p["imp"] * imp_mult * float(np.exp(rng.normal(0, 0.12 * noise))))))
        pos = float(np.clip(p["pos"] * float(np.exp(rng.normal(0, 0.06 * noise))), 1.0, 99.0))
        base = (0.52 / (1 + 0.45 * (pos - 1))) if p["brand"] else ctr_at(pos)
        clicks = int(rng.binomial(imp, min(0.9, base * ctr_mult)))
        rows.append([period, p["query"], HOST + p["page"], clicks, imp, round(pos, 2)])

    for p in pairs:
        if p["page"] == MIXED_PAGE:
            continue                                        # built by hand below
        u = rng.random()
        in_prev = u < 0.94
        in_cur = u > 0.07
        if p["brand"]:
            in_prev = in_cur = True
        if p["page"] == BROAD_GAIN_PAGE:
            in_prev = in_cur = True
        cur_mult = 0.86 if p["brand"] else 1.07
        ctr_mult = 1.0
        if p["page"] == BROAD_GAIN_PAGE:
            cur_mult, ctr_mult = 1.6, 1.25
        elif p["page"] == SHOP_GAIN_PAGE:
            cur_mult, ctr_mult = 1.9, 1.3
        if in_prev:
            emit("previous", p, 1.0)
        if in_cur:
            emit("current", p, cur_mult, ctr_mult)

    # A page published during the current period: no rows at all in "previous".
    new_queries = ["winter watering schedule houseplants", "watering houseplants in winter",
                   "how often to water plants in winter", "houseplants winter dormancy"]
    new_queries += [f"{pl} winter care" for pl in PLANTS[:26]]
    new_queries += [f"{pl} watering schedule" for pl in PLANTS[:14]]
    for i, q in enumerate(new_queries):
        z = 2.3 - 0.07 * i + rng.normal(0, 0.3)
        emit("current", {"query": q, "page": NEW_PAGE, "imp": float(np.exp(3.45 + 1.25 * z)),
                         "pos": float(np.clip(np.exp(1.9 - 0.30 * z), 1.2, 60)), "brand": False}, 1.0)

    # A seasonal page that was removed: rows only in "previous".
    for i, pl in enumerate(PLANTS[:18]):
        z = 1.6 - 0.08 * i + rng.normal(0, 0.3)
        emit("previous", {"query": f"how to repot {pl}", "page": LOST_PAGE,
                          "imp": float(np.exp(2.9 + 1.2 * z)),
                          "pos": float(np.clip(np.exp(2.1 - 0.30 * z), 1.2, 60)), "brand": False}, 1.0)

    # A page where one query took off while the rest of the page slipped.
    def fixed(period, query, clicks, imp, pos):
        rows.append([period, query, HOST + MIXED_PAGE, int(clicks), int(imp), round(float(pos), 2)])

    fixed("previous", "low light indoor plants", 58, 2950, 9.4)
    fixed("current", "low light indoor plants", 471, 6120, 3.1)
    for i, pl in enumerate(PLANTS[:14]):
        c_prev = int(rng.integers(30, 52))
        c_cur = int(rng.integers(4, 15))
        imp_prev = int(c_prev / 0.07 + rng.integers(0, 60))
        fixed("previous", f"{pl} low light", c_prev, imp_prev, 4.0 + 0.2 * i)
        fixed("current", f"{pl} low light", c_cur, int(imp_prev * 0.8), 9.5 + 0.3 * i)

    # Order like an export: current first, then by clicks, impressions.
    rows.sort(key=lambda r: (0 if r[0] == "current" else 1, -r[3], -r[4], r[1], r[2]))
    out = []
    for period, q, page, clicks, imp, pos in rows:
        out.append([period, q, page, clicks, imp, f"{clicks / imp:.4f}", f"{pos:.2f}"])
    return out


# --------------------------------------------------------------------------
# output
# --------------------------------------------------------------------------

def csv_bytes(header: list[str], rows: list[list]) -> bytes:
    import csv
    buf = io.StringIO(newline="")
    wr = csv.writer(buf, lineterminator="\n", quoting=csv.QUOTE_MINIMAL)
    wr.writerow(header)
    wr.writerows(rows)
    return buf.getvalue().encode("utf-8")


def content_hash(header: list[str], rows: list[list]) -> str:
    """Hash of the cell values, independent of file container details."""
    def norm(v):
        if v is None:
            return ""
        if isinstance(v, dt.datetime):
            v = v.date() if v.time() == dt.time(0) else v
        if isinstance(v, (dt.date, dt.datetime)):
            return v.isoformat()
        if isinstance(v, float):
            return repr(round(v, 6))
        return str(v)
    h = hashlib.sha256()
    for row in [header] + rows:
        h.update(("\x1f".join(norm(v) for v in row) + "\x1e").encode("utf-8"))
    return h.hexdigest()


def build_all() -> dict[str, dict]:
    sales = build_sales(np.random.default_rng([SEED, 1]))
    nps = build_nps(np.random.default_rng([SEED, 2]))
    # Stream 4, not 3: stream 3 gave a tie between the fourth and fifth largest
    # page gains, which would make one catalogued wrong answer for Q9 ambiguous.
    search = build_search(np.random.default_rng([SEED, 4]))
    files = {
        "sales_orders.xlsx": (sales_xlsx_bytes(sales), SALES_COLUMNS, sales),
        "nps_survey.csv": (csv_bytes(NPS_COLUMNS, nps), NPS_COLUMNS, nps),
        "search_console_export.csv": (csv_bytes(SEARCH_COLUMNS, search), SEARCH_COLUMNS, search),
    }
    return {
        name: {
            "bytes": data,
            "sha256": hashlib.sha256(data).hexdigest(),
            "content_sha256": content_hash(header, rows),
            "rows": len(rows),
            "columns": len(header),
            "size_bytes": len(data),
        }
        for name, (data, header, rows) in files.items()
    }


def disk_content_hash(path: Path) -> str:
    """content_hash() computed from a file on disk, for --check."""
    if path.suffix == ".xlsx":
        ws = openpyxl.load_workbook(path, read_only=True).active
        it = ws.iter_rows(values_only=True)
        header = list(next(it))
        return content_hash(header, [list(r) for r in it])
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    return content_hash(list(df.columns), df.values.tolist())


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true",
                    help="rebuild in memory and compare with datasets/ on disk; write nothing")
    args = ap.parse_args()
    built = build_all()

    if args.check:
        ok = True
        for name, info in built.items():
            path = OUT_DIR / name
            if not path.exists():
                print(f"MISSING  {name}")
                ok = False
                continue
            same_bytes = hashlib.sha256(path.read_bytes()).hexdigest() == info["sha256"]
            same_content = disk_content_hash(path) == info["content_sha256"]
            state = ("byte-identical" if same_bytes
                     else "same cell values, different bytes" if same_content
                     else "DIFFERENT CONTENT")
            ok = ok and same_content
            print(f"{state:34s} {name}")
        return 0 if ok else 1

    OUT_DIR.mkdir(exist_ok=True)
    manifest = {"seed": SEED, "library_versions": {
        "python": ".".join(map(str, sys.version_info[:3])),
        "numpy": np.__version__, "pandas": pd.__version__, "openpyxl": openpyxl.__version__,
    }, "files": {}}
    for name, info in built.items():
        (OUT_DIR / name).write_bytes(info["bytes"])
        manifest["files"][name] = {k: v for k, v in info.items() if k != "bytes"}
        print(f"{name:28s} {info['rows']:>6} rows  {info['size_bytes']:>9,} bytes  sha256 {info['sha256'][:16]}...")
    (OUT_DIR / "checksums.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
