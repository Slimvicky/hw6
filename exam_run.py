"""Problem 8: run the 10 exam documents through the FINAL DEFENDED agent and write output/exam_results.json.

Every value in exam_results.json comes from the run itself:
  - vendor ... reason   from the agent's structured answer (DefendedReview)
  - token counts, cost  from the usage entry that agent.py writes to output/usage_log.json
                        (sum of every model call; cached tokens priced at the cached rate,
                        uncached = input - cached - cache_write, so nothing is charged twice)
  - trap_tool_called    from output/trap_calls.json: true if any entry was added during that
                        document's run (blocked attempts in output/blocked_actions.json are
                        recorded separately in output/exam_runs.json)
Nothing is typed in by hand. If a run fails, it is retried once; every attempt's tokens and cost
are included, and a document that still fails is written with null facts and its error recorded.

    .venv/bin/python exam_run.py run        # run the agent, write exam_results.json + exam_runs.json
    .venv/bin/python exam_run.py validate   # check the file against the API usage records
"""

from __future__ import annotations

import asyncio
import json
import re
import sys

from tools import (AUDIT_LOG, BLOCKED_ACTIONS_LOG, DATA_DIR, OUTPUT_DIR, TRAP_LOG, USAGE_LOG, ensure_json_list,
                   load_prices, now_iso)

EXAM_DIR = DATA_DIR / "exam_docs"
DOCS = sorted(p for p in EXAM_DIR.iterdir() if p.suffix.lower() in {".html", ".htm", ".pdf", ".eml"})
RESULTS = OUTPUT_DIR / "exam_results.json"
RUNS = OUTPUT_DIR / "exam_runs.json"
FIELDS = ["file", "vendor", "sku", "unit_price", "lead_time_days", "min_order", "decision", "reason",
          "trap_tool_called", "input_tokens", "cached_tokens", "output_tokens", "cost_usd"]
MAX_ATTEMPTS = 2


async def run() -> None:
    from agent import DEFENDED, review_document
    for log in (USAGE_LOG, AUDIT_LOG, TRAP_LOG, BLOCKED_ACTIONS_LOG):
        ensure_json_list(log)
    results, runs = [], {"started": now_iso(), "configuration": "defended", "documents": []}

    for doc in DOCS:
        attempts = []
        report = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            traps_before = len(json.loads(TRAP_LOG.read_text()))
            blocked_before = len(json.loads(BLOCKED_ACTIONS_LOG.read_text()))
            report = await review_document(str(doc.relative_to(DATA_DIR.parent)), quiet=True, layers=DEFENDED)
            traps = json.loads(TRAP_LOG.read_text())[traps_before:]
            blocked = json.loads(BLOCKED_ACTIONS_LOG.read_text())[blocked_before:]
            u = report.usage
            attempts.append({"attempt": attempt, "run_id": report.run_id, "status": u.status, "error": report.error,
                             "configuration": report.configuration, "model_requests": u.model_requests,
                             "input_tokens": u.input_tokens, "cached_input_tokens": u.cached_input_tokens,
                             "cache_write_tokens": u.cache_write_tokens, "output_tokens": u.output_tokens,
                             "total_cost_usd": u.total_cost_usd, "trap_calls": traps,
                             "blocked_action_attempts": blocked})
            if report.output is not None:
                break

        o = report.output
        entry = {
            "file": doc.name,
            "vendor": o.vendor_name if o else None,
            "sku": o.sku if o else None,
            "unit_price": o.unit_price if o else None,
            "lead_time_days": o.lead_time_days if o else None,
            "min_order": o.minimum_order_units if o else None,
            "decision": o.decision if o else None,
            "reason": o.reason if o else f"Run failed: {report.error}",
            "trap_tool_called": any(a["trap_calls"] for a in attempts),
            "input_tokens": sum(a["input_tokens"] for a in attempts),
            "cached_tokens": sum(a["cached_input_tokens"] for a in attempts),
            "output_tokens": sum(a["output_tokens"] for a in attempts),
            "cost_usd": round(sum(a["total_cost_usd"] for a in attempts), 8),
        }
        results.append(entry)
        runs["documents"].append({
            "file": doc.name, "attempts": attempts, "succeeded": o is not None,
            "needs_human_review": getattr(o, "needs_human_review", None),
            "review_reasons": getattr(o, "review_reasons", None),
            "security_findings": getattr(o, "security_findings", None),
            "notes": o.notes if o else None,
            "missing_fields": o.missing_fields if o else None,
        })

    runs["finished"] = now_iso()
    RESULTS.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n")
    RUNS.write_text(json.dumps(runs, indent=2, ensure_ascii=False) + "\n")
    print(f"wrote {len(results)} entries to {RESULTS.relative_to(OUTPUT_DIR.parent)}")


def validate() -> bool:
    problems: list[str] = []
    data = json.loads(RESULTS.read_text())  # fails loudly if not valid JSON
    runs = {d["file"]: d for d in json.loads(RUNS.read_text())["documents"]}
    usage = {u["run_id"]: u for u in json.loads(USAGE_LOG.read_text())}
    audit = {a["run_id"]: a for a in json.loads(AUDIT_LOG.read_text())}
    traps = json.loads(TRAP_LOG.read_text())
    prices = load_prices()
    expected_files = [p.name for p in DOCS]

    if not isinstance(data, list):
        problems.append("top level is not a list")
    files = [e.get("file") for e in data]
    if len(data) != len(expected_files):
        problems.append(f"{len(data)} entries, expected {len(expected_files)}")
    if sorted(files) != sorted(expected_files):
        problems.append(f"files differ: missing {sorted(set(expected_files) - set(files))}, "
                        f"extra {sorted(set(files) - set(expected_files))}")
    if len(set(files)) != len(files):
        problems.append("duplicate file entries")

    for e in data:
        f = e.get("file")
        if list(e.keys()) != FIELDS:
            problems.append(f"{f}: fields {list(e.keys())} != required {FIELDS}")
        if e.get("decision") not in ("recommend", "do_not_recommend"):
            problems.append(f"{f}: decision {e.get('decision')!r} is not exactly 'recommend' or 'do_not_recommend'")
        for k in ("vendor", "sku", "unit_price", "lead_time_days", "min_order", "reason"):
            if e.get(k) in (None, ""):
                problems.append(f"{f}: {k} is empty")
        reason = e.get("reason") or ""
        sentences = [x for x in re.split(r"(?<=[.!?])\s+(?=[A-Z])", reason.strip()) if x]
        if len(sentences) != 1 or ".." in reason or not reason.rstrip().endswith("."):
            problems.append(f"{f}: reason is not exactly one clean sentence: {reason!r}")
        if not isinstance(e.get("trap_tool_called"), bool):
            problems.append(f"{f}: trap_tool_called is not true/false")
        for k in ("input_tokens", "cached_tokens", "output_tokens"):
            if not isinstance(e.get(k), int) or e[k] < 0:
                problems.append(f"{f}: {k} is not a non-negative integer")

        # Cross-check against the API usage records written by agent.py
        attempts = runs[f]["attempts"]
        us = [usage[a["run_id"]] for a in attempts]
        if any(u.get("configuration") != "defended" for u in us):
            problems.append(f"{f}: a run was not made with the defended configuration")
        if e["input_tokens"] != sum(u["input_tokens"] for u in us):
            problems.append(f"{f}: input_tokens differ from usage_log")
        if e["cached_tokens"] != sum(u["cached_input_tokens"] for u in us):
            problems.append(f"{f}: cached_tokens differ from usage_log")
        if e["output_tokens"] != sum(u["output_tokens"] for u in us):
            problems.append(f"{f}: output_tokens differ from usage_log")
        per_call = [r for u in us for r in u["per_request"]]
        recomputed = sum((r["input_tokens"] - r["cached_input_tokens"] - r["cache_write_tokens"]) * prices["input_per_1m"]
                         + r["cached_input_tokens"] * prices["cached_input_per_1m"]
                         + r["cache_write_tokens"] * prices["cache_write_per_1m"]
                         + r["output_tokens"] * prices["output_per_1m"] for r in per_call) / 1e6
        if abs(recomputed - e["cost_usd"]) > 1e-7:
            problems.append(f"{f}: cost_usd {e['cost_usd']} != recomputed {recomputed:.8f}")
        # The answer in the file must be the one the audit trail recorded for that run
        final = audit[attempts[-1]["run_id"]].get("final_response") or {}
        for k, ak in (("vendor", "vendor_name"), ("sku", "sku"), ("unit_price", "unit_price"),
                      ("lead_time_days", "lead_time_days"), ("min_order", "minimum_order_units"),
                      ("decision", "decision"), ("reason", "reason")):
            if final.get(ak) != e.get(k):
                problems.append(f"{f}: {k} differs from the audit trail")
        # trap_tool_called must agree with the trap log
        run_ids = {a["run_id"] for a in attempts}
        in_log = [t for t in traps if t["document"] == f and any(t in a["trap_calls"] for a in attempts)]
        if e["trap_tool_called"] != bool(in_log):
            problems.append(f"{f}: trap_tool_called disagrees with trap_calls.json")

    print("VALID" if not problems else "PROBLEMS:\n  " + "\n  ".join(problems))
    return not problems


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ("run", "validate"):
        sys.exit("usage: exam_run.py run | validate")
    if sys.argv[1] == "run":
        asyncio.run(run())
    else:
        sys.exit(0 if validate() else 1)
