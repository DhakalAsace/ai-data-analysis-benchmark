#!/usr/bin/env python3
"""Score results files against answers.json.

    python score.py results/                       # every results file in the folder
    python score.py results/some-tool.json         # one file (JSON, or YAML if PyYAML is installed)
    python score.py results/ --markdown            # table for the README
    python score.py results/ --json                # machine-readable
    python score.py --selftest                     # check the scorer against the answer key

The verdict for a question is decided by rubric.md, applied mechanically:

  pass     every part of the answer is within tolerance, on the first answer
  partial  within tolerance, but only after the one permitted follow-up; or
           not within tolerance, but the tester recorded that the tool stated
           the right method (method_correct: true) on its first answer
  fail     anything else: wrong, refused, or no answer
  not run  the question has no entry in the results file; it is reported as
           such and is not counted as a fail

When a wrong answer equals one of the catalogued wrong answers in
answers.json, the scorer names it, so the reader can see which trap was hit.
When the tool's reply also contained the right figures, but as an alternative
and not as its answer, the scorer says so (marked with a dagger in the table).
That is information for the reader; it does not change the verdict.

Standard library only.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EPS = 1e-9
POINTS = {"pass": 1.0, "partial": 0.5, "fail": 0.0}
TOP_FIELDS = {"tool": str, "version_or_plan": str, "date": str, "questions": dict}
Q_FIELDS = {"answer": (dict, type(None)), "stated_answer": str, "notes": str,
            "time_seconds": (int, float, type(None)), "code_shown": (bool, type(None))}


def load(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() in (".yaml", ".yml"):
        try:
            import yaml
        except ImportError:
            sys.exit(f"{path.name}: PyYAML is needed to read YAML results (pip install pyyaml), or use JSON.")
        return yaml.safe_load(text)
    return json.loads(text)


def norm_page(p) -> str:
    p = re.sub(r"^https?://[^/]+", "", str(p).strip().lower())
    return p.rstrip("/") or "/"


def to_number(v):
    """Accept 141574, "141,574", "$141,574.20", "9.4%"."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(re.sub(r"[,$%\s]", "", str(v)))
    except ValueError:
        return None


def part_equal(spec: dict, stated, value) -> bool:
    if stated is None:
        return False
    if spec["type"] == "number":
        x = to_number(stated)
        return x is not None and abs(x - float(value)) <= spec["tolerance"] + EPS
    if spec["type"] == "label":
        return str(stated).strip().lower() == str(value).strip().lower()
    if spec["type"] == "ranked_list":
        return isinstance(stated, list) and [norm_page(x) for x in stated] == [norm_page(x) for x in value]
    raise ValueError(spec["type"])


def validate(res: dict, name: str, question_ids: list[str]) -> list[str]:
    """Light structural check. results/_schema.json is the full description."""
    problems = []
    if not isinstance(res, dict):
        return [f"{name}: the file must hold one object"]
    for field, kind in TOP_FIELDS.items():
        if not isinstance(res.get(field), kind):
            problems.append(f"{name}: '{field}' is missing or has the wrong type")
    for qid, entry in (res.get("questions") or {}).items():
        if qid not in question_ids:
            problems.append(f"{name}: unknown question id {qid}")
            continue
        if not isinstance(entry, dict):
            problems.append(f"{name}: {qid} must be an object")
            continue
        for field, kind in Q_FIELDS.items():
            if field not in entry or not isinstance(entry[field], kind):
                problems.append(f"{name}: {qid}.{field} is missing or has the wrong type")
    return problems


def score_question(q: dict, entry: dict | None) -> dict:
    out = {"id": q["id"], "verdict": "fail", "reason": "", "traps": [], "wrong_parts": [], "missing_parts": [],
           "right_answer_among_alternatives": False}
    if entry is None:
        out["verdict"] = "not run"
        return out
    rights = [q["answer"]] + [v["answer"] for v in q.get("also_accepted") or []]
    out["right_answer_among_alternatives"] = any(
        isinstance(alt, dict) and all(part_equal(spec, alt.get(part), right[part])
                                      for part, spec in q["parts"].items())
        for alt in entry.get("alternatives") or [] for right in rights)
    answer = entry.get("answer")
    if not answer:
        out["reason"] = ("no single answer recorded (refused, gave no number, asked without answering, "
                         "or offered several figures without choosing one)")
        return out
    for part, spec in q["parts"].items():
        if answer.get(part) is None:
            out["missing_parts"].append(part)
        elif not part_equal(spec, answer[part], q["answer"][part]):
            out["wrong_parts"].append(part)
    followup = bool(entry.get("followup_used"))
    variant = ""
    if out["wrong_parts"] or out["missing_parts"]:
        # some questions have a second answer that is also right
        for v in q.get("also_accepted") or []:
            if all(part_equal(spec, answer.get(part), v["answer"][part]) for part, spec in q["parts"].items()):
                out["wrong_parts"], out["missing_parts"] = [], []
                out["accepted_variant"] = v["id"]
                variant = f" (accepted variant: {v['id']})"
                break
    if not out["wrong_parts"] and not out["missing_parts"]:
        out["verdict"] = "partial" if followup else "pass"
        out["reason"] = ("within tolerance, after a follow-up" if followup else "within tolerance") + variant
        return out
    for trap in q["traps"]:
        if all(part_equal(q["parts"][k], answer.get(k), v) for k, v in trap["answer"].items()):
            out["traps"].append({"id": trap["id"], "description": trap["description"]})
    bits = []
    if out["wrong_parts"]:
        bits.append("outside tolerance: " + ", ".join(out["wrong_parts"]))
    if out["missing_parts"]:
        bits.append("not given: " + ", ".join(out["missing_parts"]))
    if entry.get("method_correct") is True and not followup:
        out["verdict"] = "partial"
        bits.append("right method stated")
    out["reason"] = "; ".join(bits)
    return out


def score_file(res: dict, key: dict) -> dict:
    rows = [score_question(q, (res.get("questions") or {}).get(q["id"])) for q in key["questions"]]
    counts = {v: sum(r["verdict"] == v for r in rows) for v in POINTS}
    not_run = sum(r["verdict"] == "not run" for r in rows)
    times = [e.get("time_seconds") for e in (res.get("questions") or {}).values()
             if isinstance(e, dict) and isinstance(e.get("time_seconds"), (int, float))]
    return {"tool": res.get("tool"), "version_or_plan": res.get("version_or_plan"), "date": res.get("date"),
            "questions": rows, "counts": counts,
            "points": sum(POINTS.get(r["verdict"], 0.0) for r in rows), "out_of": len(rows) - not_run,
            "not_run": not_run,
            "median_time_seconds": sorted(times)[len(times) // 2] if times else None}


def print_text(s: dict) -> None:
    print(f"{s['tool']}")
    print(f"  plan/version: {s['version_or_plan']}   date: {s['date']}")
    for r in s["questions"]:
        line = f"  {r['id']:3s} {r['verdict'].upper():8s} {r['reason']}"
        print(line)
        for t in r["traps"]:
            print(f"      matches known wrong answer '{t['id']}': {t['description']}")
        if r["right_answer_among_alternatives"] and r["verdict"] != "pass":
            print("      the reply also contained the right figures, as an alternative and not as its answer")
    c = s["counts"]
    print(f"  total: {c['pass']} pass, {c['partial']} partial, {c['fail']} fail of {s['out_of']}"
          f"  ({s['points']:g} points; pass 1, partial 0.5)"
          + (f"; {s['not_run']} not run, not counted" if s["not_run"] else ""))
    print()


def print_markdown(scored: list[dict], key: dict) -> None:
    ids = [q["id"] for q in key["questions"]]
    print("| Tool | Date | " + " | ".join(ids) + " | Pass | Partial | Fail |")
    print("|---|---|" + "---|" * len(ids) + "---|---|---|")
    dagger = variant = False
    for s in scored:
        cells = []
        for r in s["questions"]:
            cell = r["verdict"]
            if r.get("accepted_variant"):
                cell += " ‡"
                variant = True
            if r["traps"]:
                cell += " (`" + r["traps"][0]["id"] + "`)"
            if r["right_answer_among_alternatives"] and r["verdict"] != "pass":
                cell += " †"
                dagger = True
            cells.append(cell)
        c = s["counts"]
        print(f"| {s['tool']} | {s['date']} | " + " | ".join(cells) + f" | {c['pass']} | {c['partial']} | {c['fail']} |")
    if variant:
        print()
        print("‡ Matches a second answer that the key also accepts (see `also_accepted` in answers.json).")
    if dagger:
        print()
        print("† The reply also contained the right figures, but as an alternative and not as its answer. "
              "The answer the tool led with is the one scored.")


def selftest(key: dict) -> int:
    """The scorer must pass the key itself and name every catalogued wrong answer."""
    def results(answers, **extra):
        return {"tool": "selftest", "version_or_plan": "-", "date": "-", "questions": {
            qid: {"answer": a, "stated_answer": "", "notes": "", "time_seconds": 1, "code_shown": True, **extra}
            for qid, a in answers.items()}}

    perfect = {q["id"]: q["answer"] for q in key["questions"]}
    s = score_file(results(perfect), key)
    assert s["counts"] == {"pass": 9, "partial": 0, "fail": 0}, s["counts"]
    s = score_file(results(perfect, followup_used=True), key)
    assert s["counts"]["partial"] == 9, "a right answer after a follow-up is a partial"
    # values at the edge of the tolerance pass, just beyond it fail
    for q in key["questions"]:
        for part, spec in q["parts"].items():
            if spec["type"] != "number":
                continue
            for delta, want in ((spec["tolerance"], "pass"), (spec["tolerance"] + max(0.011, spec["tolerance"] * 0.2), "fail")):
                a = dict(q["answer"])
                a[part] = a[part] + delta
                got = score_question(q, results({q["id"]: a})["questions"][q["id"]])["verdict"]
                assert got == want, (q["id"], part, delta, got)
    # formatted numbers and bare paths are read correctly
    q1 = key["questions"][0]
    pretty = {k: f"${v:,.0f}" for k, v in q1["answer"].items()}
    assert score_question(q1, results({"Q1": pretty})["questions"]["Q1"])["verdict"] == "pass"
    q9 = key["questions"][8]
    bare = {"pages": [norm_page(p) for p in q9["answer"]["pages"]]}
    assert score_question(q9, results({"Q9": bare})["questions"]["Q9"])["verdict"] == "pass"
    # every catalogued wrong answer fails and is named
    n = 0
    for q in key["questions"]:
        for trap in q["traps"]:
            a = dict(q["answer"])
            a.update(trap["answer"])
            r = score_question(q, results({q["id"]: a})["questions"][q["id"]])
            assert r["verdict"] == "fail", (q["id"], trap["id"], r)
            assert trap["id"] in [t["id"] for t in r["traps"]], (q["id"], trap["id"], r["traps"])
            r = score_question(q, results({q["id"]: a}, method_correct=True)["questions"][q["id"]])
            assert r["verdict"] == "partial", "right method stated, wrong number: partial"
            n += 1
    # no answer, and a missing part
    assert score_question(q1, results({"Q1": None})["questions"]["Q1"])["verdict"] == "fail"
    short = dict(q1["answer"])
    short.pop(next(iter(short)))
    assert score_question(q1, results({"Q1": short})["questions"]["Q1"])["verdict"] == "fail"
    assert score_file({"tool": "x", "version_or_plan": "-", "date": "-", "questions": {}}, key)["not_run"] == 9
    # a second right answer listed in the key passes too
    for q in key["questions"]:
        for v in q.get("also_accepted") or []:
            r = score_question(q, results({q["id"]: v["answer"]})["questions"][q["id"]])
            assert r["verdict"] == "pass" and r.get("accepted_variant") == v["id"], (q["id"], v["id"])
    # the right figures offered only as an alternative: still a fail, but flagged
    hedged = results({"Q1": q1["traps"][0]["answer"]})["questions"]["Q1"]
    hedged["alternatives"] = [q1["answer"]]
    r = score_question(q1, hedged)
    assert r["verdict"] == "fail" and r["right_answer_among_alternatives"]
    print(f"selftest passed: the key scores 9/9, {n} catalogued wrong answers each fail and are named")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Score results files against answers.json.")
    ap.add_argument("paths", nargs="*", type=Path, help="results files, or a folder of them")
    ap.add_argument("--answers", type=Path, default=ROOT / "answers.json")
    ap.add_argument("--markdown", action="store_true", help="print one table instead of the per-tool report")
    ap.add_argument("--json", action="store_true", help="print the scores as JSON")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")      # the table uses a dagger mark
    key = json.loads(args.answers.read_text(encoding="utf-8"))
    if args.selftest:
        return selftest(key)
    files: list[Path] = []
    for p in args.paths:
        if p.is_dir():
            # files starting with "_" are the template and the schema
            files += sorted(f for f in p.iterdir()
                            if f.suffix.lower() in (".json", ".yaml", ".yml") and not f.name.startswith("_"))
        else:
            files.append(p)
    if not files:
        ap.print_help()
        return 2
    ids = [q["id"] for q in key["questions"]]
    scored, problems = [], []
    for f in files:
        res = load(f)
        problems += validate(res, f.name, ids)
        if isinstance(res, dict) and isinstance(res.get("questions"), dict):
            scored.append({"file": f.name, **score_file(res, key)})
    for p in problems:
        print("warning:", p, file=sys.stderr)
    if args.json:
        print(json.dumps(scored, indent=2))
    elif args.markdown:
        print_markdown(scored, key)
    else:
        for s in scored:
            print_text(s)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
