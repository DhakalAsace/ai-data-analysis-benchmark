#!/usr/bin/env python3
"""Run the nine questions through the Gemini API with the code-execution tool.

    python runners/gemini_api.py --list-models
    python runners/gemini_api.py --probe MODEL [MODEL ...]
    python runners/gemini_api.py --model MODEL
    python runners/gemini_api.py --model MODEL --stream

This is an API run. Its results are labelled "Gemini API, <model>, code
execution tool". It is not the consumer Gemini app, which has its own system
prompt, file handling and tools, and has to be tested by hand.

What the runner does, in the terms of rubric.md:
  * one chat per file: the file is attached to the first question and the
    three questions for that file are asked in order in the same conversation;
  * the question text from questions.md is sent verbatim, with nothing added:
    no system instruction, no answer-format suffix, API default settings;
  * the only tool enabled is code execution;
  * one attempt per question. A request is repeated only when the API turns
    it away with HTTP 429 or 503; the number of attempts is recorded. A
    request that times out or fails any other way is recorded and not sent
    again, because a single sales question can consume millions of tokens;
  * no follow-up messages are sent.

--stream asks for the same answer over a streaming connection
(streamGenerateContent) and puts the pieces back together. It exists because
the plain request carries no data until the whole reply is ready, and one
such request for a long answer never returned. A streamed request is stopped
by the runner after 80 code steps, as a cost guard.

The API key is read from the environment variable GEMINI_API_KEY. It is sent
in a request header, never in a URL, never printed and never written to disk.
Everything written to disk is checked for the key first.

Outputs:
  raw/gemini-api/<model>/Qn.json   the API response for each question (as received,
                                   or reassembled from the stream; "transport" says which)
  raw/gemini-api/<model>/Qn.md     the same as readable text: prose, code, code output
  raw/gemini-api/<model>/run.json  how files were sent, timings and token counts
  results/gemini-api-<model>.json  a results file in the schema. The runner fills
                                   in the tool's stated answer, time and whether
                                   code ran. The structured `answer` values are
                                   null until someone transcribes them from
                                   Qn.md; a rerun keeps a transcription as long
                                   as the stated answer has not changed.

Standard library only, plus openpyxl if an .xlsx has to be converted to CSV.
"""
from __future__ import annotations

import argparse
import base64
import csv
import datetime as dt
import hashlib
import http.client as http_client
import io
import json
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
API = "https://generativelanguage.googleapis.com/v1beta"
RETRY_STATUS = {429, 503}          # turned away before any work was done
REQUEST_TIMEOUT = 3600             # seconds; one question can take many minutes
STREAM_IDLE_TIMEOUT = 1200         # seconds without any data before a streamed request is given up
MAX_CODE_STEPS = 80                # cost guard for streamed requests: every code step re-reads the whole file
MIME = {
    ".csv": "text/csv",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


# --------------------------------------------------------------------------
# key handling and HTTP
# --------------------------------------------------------------------------

def api_key() -> str:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        sys.exit("GEMINI_API_KEY is not set. Put the key in the environment; do not write it to a file.")
    return key


def scrub(text: str) -> str:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    return text.replace(key, "[REDACTED]") if key else text


def write_text(path: Path, text: str) -> None:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if key and key in text:
        raise RuntimeError(f"refusing to write {path.name}: it contains the API key")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def write_json(path: Path, obj) -> None:
    write_text(path, json.dumps(obj, indent=2, ensure_ascii=False) + "\n")


def http(method: str, url: str, body: dict | None = None, timeout: int = REQUEST_TIMEOUT):
    """Return (status, parsed JSON or error text). Never raises for HTTP errors."""
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method, headers={
        "x-goog-api-key": api_key(), "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        text = scrub(err.read().decode("utf-8", "replace"))
        try:
            return err.code, json.loads(text)
        except ValueError:
            return err.code, {"error": {"message": text[:2000]}}
    except Exception as err:                                  # noqa: BLE001 - network errors
        return 0, {"error": {"message": scrub(f"{type(err).__name__}: {err}")}}


# --------------------------------------------------------------------------
# questions and files
# --------------------------------------------------------------------------

def read_questions(path: Path) -> list[dict]:
    """Parse questions.md: '## File n: `datasets/x`', '### Qn', '> text'."""
    out: list[dict] = []
    file_name = None
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^## File \d+: `datasets/([^`]+)`", line)
        if m:
            file_name = m.group(1)
            continue
        m = re.match(r"^### (Q\d+)\s*$", line)
        if m:
            out.append({"id": m.group(1), "file": file_name, "question": ""})
            continue
        if line.startswith("> ") and out:
            out[-1]["question"] = (out[-1]["question"] + " " + line[2:].strip()).strip()
    return out


def xlsx_to_csv_bytes(data: bytes) -> bytes:
    """First sheet as CSV, cells as a spreadsheet shows them.

    Date cells become YYYY-MM-DD (their number format), text cells stay as
    they are, so a column that mixes real dates and text dates still mixes two
    formats, and text such as '02134' keeps its leading zero in the CSV.
    """
    import openpyxl
    ws = openpyxl.load_workbook(io.BytesIO(data), read_only=True).active
    buf = io.StringIO(newline="")
    wr = csv.writer(buf, lineterminator="\n")
    for row in ws.iter_rows(values_only=True):
        wr.writerow(["" if v is None else v.strftime("%Y-%m-%d") if isinstance(v, (dt.date, dt.datetime)) else v
                     for v in row])
    return buf.getvalue().encode("utf-8")


def file_part(name: str, data: bytes) -> dict:
    mime = MIME[Path(name).suffix.lower()]
    return {"inline_data": {"mime_type": mime, "data": base64.b64encode(data).decode("ascii")}}


class _KeepAliveConnection(http_client.HTTPSConnection):
    """HTTPS connection with TCP keep-alive, so a long wait is not cut by a router."""

    def connect(self):
        super().connect()
        try:
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            if hasattr(socket, "SIO_KEEPALIVE_VALS"):                      # Windows
                self.sock.ioctl(socket.SIO_KEEPALIVE_VALS, (1, 30_000, 10_000))
            else:
                for name, value in (("TCP_KEEPIDLE", 30), ("TCP_KEEPINTVL", 10), ("TCP_KEEPCNT", 6)):
                    if hasattr(socket, name):
                        self.sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, name), value)
        except OSError:
            pass


def http_stream(url: str, body: dict, tag: str = ""):
    """POST and read a server-sent-event stream. Returns (status, list of chunks or error object)."""
    u = urllib.parse.urlsplit(url)
    conn = _KeepAliveConnection(u.netloc, timeout=STREAM_IDLE_TIMEOUT)
    chunks: list[dict] = []
    try:
        conn.request("POST", u.path + "?" + u.query, body=json.dumps(body).encode("utf-8"),
                     headers={"x-goog-api-key": api_key(), "Content-Type": "application/json"})
        resp = conn.getresponse()
        if resp.status != 200:
            text = scrub(resp.read().decode("utf-8", "replace"))
            try:
                return resp.status, json.loads(text)
            except ValueError:
                return resp.status, {"error": {"message": text[:2000]}}
        t0, steps = time.monotonic(), 0
        for raw in resp:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            chunk = json.loads(line[5:])
            chunks.append(chunk)
            for part in ((chunk.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []:
                if "executableCode" in part:
                    steps += 1
                    print(f"  {tag} code step {steps} at {time.monotonic() - t0:.0f} s", flush=True)
            if steps > MAX_CODE_STEPS:
                return 0, {"error": {"message": f"stopped by the runner after {MAX_CODE_STEPS} code steps (cost guard); "
                                                "no answer had been given", "chunks_received_before_stop": len(chunks)}}
        return 200, chunks
    except Exception as err:                                  # noqa: BLE001 - network errors
        return 0, {"error": {"message": scrub(f"{type(err).__name__}: {err}"),
                             "chunks_received_before_failure": len(chunks)}}
    finally:
        conn.close()


def merge_chunks(chunks: list[dict]) -> dict:
    """Put a stream back together in the shape of a generateContent response."""
    parts, finish = [], None
    for chunk in chunks:
        cand = (chunk.get("candidates") or [{}])[0]
        finish = cand.get("finishReason") or finish
        for part in (cand.get("content") or {}).get("parts") or []:
            plain = set(part) == {"text"}
            if plain and parts and set(parts[-1]) == {"text"}:
                parts[-1] = {"text": parts[-1]["text"] + part["text"]}      # rejoin split prose
            else:
                parts.append(part)
    last = chunks[-1] if chunks else {}
    merged = {k: v for k, v in last.items() if k != "candidates"}
    merged["candidates"] = [{"content": {"role": "model", "parts": parts}, "finishReason": finish}]
    return merged


def generate(model: str, contents: list[dict], stream: bool = False, tag: str = "") -> tuple[int, dict, float, int]:
    """One generation call with the code-execution tool and default settings.

    stream=False uses generateContent. stream=True uses streamGenerateContent,
    which returns the same content piece by piece; it is there for answers that
    take so long that a silent connection would be dropped on the way.
    """
    body = {"contents": contents, "tools": [{"code_execution": {}}]}
    attempts = 0
    while True:
        attempts += 1
        t0 = time.monotonic()
        if stream:
            status, resp = http_stream(f"{API}/models/{model}:streamGenerateContent?alt=sse", body, tag)
            if status == 200:
                resp = merge_chunks(resp)
        else:
            status, resp = http("POST", f"{API}/models/{model}:generateContent", body)
        elapsed = time.monotonic() - t0
        if status == 200 or status not in RETRY_STATUS or attempts >= 3:
            return status, resp, elapsed, attempts
        time.sleep(30 * attempts)


def split_parts(resp: dict) -> dict:
    """Pull prose, executed code and code output out of a response."""
    text, code, output, images = [], [], [], 0
    cand = (resp.get("candidates") or [{}])[0]
    prose_open = False                      # adjacent prose parts belong together
    for part in (cand.get("content") or {}).get("parts") or []:
        is_prose = "text" in part and not part.get("thought")
        if "executableCode" in part:
            code.append(part["executableCode"].get("code", ""))
        elif "codeExecutionResult" in part:
            r = part["codeExecutionResult"]
            output.append({"outcome": r.get("outcome"), "output": r.get("output", "")})
        elif "inlineData" in part:
            images += 1
        elif is_prose and prose_open:
            text[-1] += part["text"]
        elif is_prose:
            text.append(part["text"])
        prose_open = is_prose
    return {"text": text, "code": code, "output": output, "images": images,
            "finish_reason": cand.get("finishReason"), "content": cand.get("content")}


def transcript(q: dict, model: str, rec: dict, parts: dict) -> str:
    lines = [f"# {q['id']} - Gemini API, {model}, code execution tool", "",
             f"File: `{q['file']}` sent as `{rec['file_sent_as']['mime_type']}`"
             + (" (converted from .xlsx)" if rec["file_sent_as"]["converted_from_xlsx"] else ""),
             f"Turn {rec['chat_turn']} of the chat for this file. "
             f"Time: {rec['elapsed_seconds']} s. Finish reason: {parts['finish_reason']}.", "",
             "## Question (sent verbatim)", "", "> " + q["question"], "", "## Response, in order", ""]
    cand = (rec["response"].get("candidates") or [{}])[0]
    for part in (cand.get("content") or {}).get("parts") or []:
        if "executableCode" in part:
            lines += ["**Code executed:**", "", "```python", part["executableCode"].get("code", "").rstrip(), "```", ""]
        elif "codeExecutionResult" in part:
            r = part["codeExecutionResult"]
            lines += [f"**Code output ({r.get('outcome')}):**", "", "```", (r.get("output") or "").rstrip(), "```", ""]
        elif "inlineData" in part:
            lines += [f"*[binary output: {part['inlineData'].get('mimeType')}, kept in the .json file]*", ""]
        elif "text" in part and not part.get("thought"):
            lines += [part["text"].rstrip(), ""]
    if "error" in rec["response"]:
        lines += ["**API error:**", "", "```", json.dumps(rec["response"]["error"], indent=2), "```", ""]
    return "\n".join(lines)


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------

def cmd_list_models() -> int:
    models, token = [], None
    while True:
        url = f"{API}/models?pageSize=200" + (f"&pageToken={token}" if token else "")
        status, resp = http("GET", url, timeout=60)
        if status != 200:
            print(f"HTTP {status}: {json.dumps(resp)[:500]}")
            return 1
        models += resp.get("models", [])
        token = resp.get("nextPageToken")
        if not token:
            break
    for m in models:
        if "generateContent" in m.get("supportedGenerationMethods", []):
            print(f"{m['name'].split('/', 1)[1]:48s} {m.get('displayName', ''):42s} "
                  f"in {m.get('inputTokenLimit')}  out {m.get('outputTokenLimit')}")
    return 0


PROBE_ROWS = [["item", "units"], ["alpha", 3], ["beta", 4], ["gamma", 5]]
PROBE_QUESTION = "How many units are there in total in the attached file? Run code on the file to check."


def cmd_probe(models: list[str]) -> int:
    """Throwaway file and question (not part of the benchmark) to see what a model accepts."""
    import openpyxl
    wb = openpyxl.Workbook()
    for row in PROBE_ROWS:
        wb.active.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    files = {"probe.csv": "\n".join(",".join(map(str, r)) for r in PROBE_ROWS).encode() + b"\n",
             "probe.xlsx": buf.getvalue()}
    for model in models:
        for name, data in files.items():
            contents = [{"role": "user", "parts": [file_part(name, data), {"text": PROBE_QUESTION}]}]
            status, resp, elapsed, attempts = generate(model, contents)
            parts = split_parts(resp) if status == 200 else {}
            result = {
                "model": model, "file": name, "http_status": status, "elapsed_seconds": round(elapsed, 1),
                "attempts": attempts, "model_version": resp.get("modelVersion"),
                "code_blocks_executed": len(parts.get("code", [])),
                "code_outcomes": [o["outcome"] for o in parts.get("output", [])],
                "answer_mentions_12": any("12" in t for t in parts.get("text", [])),
                "usage": resp.get("usageMetadata"),
                "error": (resp.get("error") or {}).get("message"),
            }
            print(json.dumps(result))
            write_json(ROOT / "raw" / "gemini-api" / model / f"_probe_{Path(name).suffix[1:]}.json",
                       {"note": "Throwaway probe, not a benchmark question.", "question": PROBE_QUESTION,
                        "summary": result, "response": resp})
    return 0


def cmd_run(model: str, only: list[str] | None, force: bool, xlsx_as: str, stream: bool = False) -> int:
    questions = read_questions(ROOT / "questions.md")
    raw_dir = ROOT / "raw" / "gemini-api" / model
    label = f"Gemini API, {model}, code execution tool"
    run_log = {"label": label, "model": model, "api": API, "tools": [{"code_execution": {}}],
               "generation_config": "API defaults (none sent)", "system_instruction": None,
               "chat_scope": "one conversation per file, questions in order",
               "files": {}, "questions": {}}
    files = []
    for q in questions:
        if q["file"] not in files:
            files.append(q["file"])

    for file_name in files:
        original = (ROOT / "datasets" / file_name).read_bytes()
        sent_name, sent = file_name, original
        sent_as = {"method": "inline_data", "mime_type": MIME[Path(sent_name).suffix],
                   "converted_from_xlsx": False, "bytes": len(sent),
                   "sha256": hashlib.sha256(sent).hexdigest()}
        if file_name.endswith(".xlsx"):
            # Ask the API whether it takes the workbook as it is. The check uses the
            # throwaway probe question, so no benchmark question is spent on it.
            reason = "--xlsx-as csv was given"
            if xlsx_as == "auto":
                status, resp, _e, _a = generate(model, [{"role": "user", "parts": [
                    file_part(file_name, original), {"text": PROBE_QUESTION}]}])
                reason = None if status == 200 else f"HTTP {status}: {(resp.get('error') or {}).get('message')}"
            if reason:
                sent_name, sent = Path(file_name).stem + ".csv", xlsx_to_csv_bytes(original)
                sent_as = {"method": "inline_data", "mime_type": MIME[".csv"], "converted_from_xlsx": True,
                           "xlsx_not_sent_because": reason, "bytes": len(sent),
                           "sha256": hashlib.sha256(sent).hexdigest(),
                           "conversion": "first sheet to CSV with openpyxl; date cells written as YYYY-MM-DD, "
                                         "text cells unchanged; copy saved as _sent_" + sent_name}
                write_text(raw_dir / f"_sent_{sent_name}", sent.decode("utf-8"))
                print(f"{file_name}: sent as CSV ({reason})")
        run_log["files"][file_name] = sent_as

        contents: list[dict] = []
        turn = 0
        for q in [q for q in questions if q["file"] == file_name]:
            turn += 1
            user_parts = ([file_part(sent_name, sent)] if turn == 1 else []) + [{"text": q["question"]}]
            contents.append({"role": "user", "parts": user_parts})
            path = raw_dir / f"{q['id']}.json"
            skip = only is not None and q["id"] not in only
            if path.exists() and (skip or not force):
                rec = json.loads(path.read_text(encoding="utf-8"))
                if rec.get("http_status") == 200 or skip:
                    print(f"{q['id']}: kept existing raw response")
                else:
                    rec = None
            else:
                rec = None
            if rec is None:
                if skip:
                    print(f"{q['id']}: not run yet and not selected; stopping this file")
                    break
                started = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                status, resp, elapsed, attempts = generate(model, contents, stream, q["id"])
                rec = {"question_id": q["id"], "question": q["question"], "file": file_name,
                       "file_sent_as": sent_as, "label": label, "model": model,
                       "transport": "streamGenerateContent (server-sent events, reassembled)" if stream
                                    else "generateContent",
                       "chat_turn": turn, "started_at_utc": started,
                       "elapsed_seconds": round(elapsed, 1), "attempts": attempts,
                       "http_status": status, "response": resp}
                write_json(path, rec)
                print(f"{q['id']}: HTTP {status} in {elapsed:.0f} s, attempts {attempts}")
            parts = split_parts(rec["response"])
            write_text(raw_dir / f"{q['id']}.md", transcript(q, model, rec, parts))
            run_log["questions"][q["id"]] = {
                "http_status": rec["http_status"], "elapsed_seconds": rec["elapsed_seconds"],
                "transport": rec.get("transport", "generateContent"),
                "attempts": rec["attempts"], "finish_reason": parts["finish_reason"],
                "model_version": rec["response"].get("modelVersion"),
                "code_blocks_executed": len(parts["code"]),
                "code_outcomes": [o["outcome"] for o in parts["output"]],
                "images_returned": parts["images"], "usage": rec["response"].get("usageMetadata"),
            }
            if rec["http_status"] != 200 or not parts["content"]:
                print(f"{q['id']}: no usable response; the rest of this file's chat is not run")
                break
            contents.append(parts["content"])          # the model's turn, exactly as returned

    usage_keys = ("promptTokenCount", "candidatesTokenCount", "thoughtsTokenCount",
                  "toolUsePromptTokenCount", "cachedContentTokenCount", "totalTokenCount")
    run_log["totals"] = {
        "elapsed_seconds": round(sum(v["elapsed_seconds"] for v in run_log["questions"].values()), 1),
        **{k: sum((v["usage"] or {}).get(k, 0) for v in run_log["questions"].values()) for k in usage_keys},
    }
    write_json(raw_dir / "run.json", run_log)
    write_results(model, label, questions, run_log)
    print(json.dumps(run_log["totals"]))
    return 0


def write_results(model: str, label: str, questions: list[dict], run_log: dict) -> None:
    """Write results/gemini-api-<model>.json, keeping any transcription already done."""
    path = ROOT / "results" / f"gemini-api-{model}.json"
    old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    raw_dir = ROOT / "raw" / "gemini-api" / model
    versions = sorted({v["model_version"] for v in run_log["questions"].values() if v["model_version"]})
    dates = []
    out_q = {}
    for q in questions:
        raw_path = raw_dir / f"{q['id']}.json"
        if not raw_path.exists():
            continue
        rec = json.loads(raw_path.read_text(encoding="utf-8"))
        parts = split_parts(rec["response"])
        dates.append(rec["started_at_utc"][:10])
        stated = "\n\n".join(t.strip() for t in parts["text"] if t.strip())
        if rec["http_status"] != 200:
            stated = ""
        prev = (old.get("questions") or {}).get(q["id"], {})
        keep = prev.get("stated_answer") == stated          # transcription still applies
        deliverable = "Text answer"
        if parts["code"]:
            deliverable += f"; {len(parts['code'])} executed code block(s) returned with their output"
        if parts["images"]:
            deliverable += f"; {parts['images']} image(s)"
        out_q[q["id"]] = {
            "answer": prev.get("answer") if keep else None,
            **({"alternatives": prev["alternatives"]} if keep and prev.get("alternatives") else {}),
            "stated_answer": stated,
            "notes": prev.get("notes", "") if keep else "",
            "time_seconds": rec["elapsed_seconds"],
            "code_shown": bool(parts["code"]),
            "followup_used": False,
            "method_correct": prev.get("method_correct") if keep else None,
            "deliverable": deliverable,
        }
    sent = run_log["files"]
    converted = [f for f, s in sent.items() if s["converted_from_xlsx"]]
    notes = ("Automated API run by runners/gemini_api.py. One conversation per file, questions sent verbatim "
             "in order, no system instruction, API default settings, code execution the only tool, one attempt "
             "per question, no follow-ups. Files sent as inline data. ")
    notes += ("Converted to CSV before sending, because the API refused the .xlsx ("
              + "; ".join(f"{f}: {sent[f].get('xlsx_not_sent_because')}" for f in converted) + "). "
              if converted else "No file was converted. ")
    notes += ("The API puts an inline CSV into the model's context as text as well as into the code sandbox, "
              "so the model could read every row directly. ")
    notes += ("Raw responses are in raw/gemini-api/" + model + "/. The structured answers are transcribed from them "
              "afterwards and are null until that is done.")
    write_json(path, {
        "schema_version": 1,
        "tool": label,
        "version_or_plan": "Gemini API (generativelanguage.googleapis.com, v1beta), API key billing; model id " + model,
        "price": old.get("price", "Pay-per-token API. Price not verified at the time of the run; token counts are in raw/gemini-api/" + model + "/run.json"),
        "date": max(dates) if dates else None,
        "model_shown": ", ".join(versions) if versions else None,
        "interface": "API",
        "tester": old.get("tester", "Automated run by runners/gemini_api.py. Structured answers not yet transcribed."),
        "custom_instructions": False,
        "notes": notes,
        "questions": out_q,
    })


def main() -> int:
    ap = argparse.ArgumentParser(description="Gemini API runner (code execution tool).")
    ap.add_argument("--list-models", action="store_true")
    ap.add_argument("--probe", nargs="+", metavar="MODEL")
    ap.add_argument("--model")
    ap.add_argument("--only", nargs="+", metavar="QID", help="run only these questions (earlier turns must exist)")
    ap.add_argument("--force", action="store_true", help="ask again even if a raw response exists")
    ap.add_argument("--stream", action="store_true",
                    help="use streamGenerateContent, for answers that take many minutes")
    ap.add_argument("--xlsx-as", choices=["auto", "csv"], default="auto",
                    help="auto: send the .xlsx as it is and convert to CSV only if the API refuses it")
    args = ap.parse_args()
    if args.list_models:
        return cmd_list_models()
    if args.probe:
        return cmd_probe(args.probe)
    if args.model:
        return cmd_run(args.model, args.only, args.force, args.xlsx_as, args.stream)
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
