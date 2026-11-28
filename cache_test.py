"""Problem 4: cached vs. uncached cost of the Vendor Desk Agent on real API calls.

Runs the unchanged agent on all 12 documents in data/practice_docs/ twice:
  1. cached   - default automatic prompt caching (stable prefix + stable prompt_cache_key)
  2. no_cache - prompt_cache_options mode 'explicit' with no breakpoints (nothing cached)

Every model call is recorded in output/cache_test.json with the API's original usage block.
Costs use data/prices.json. A failed run is recorded and retried (up to 3 attempts).

    .venv/bin/python cache_test.py
"""

from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path

from agent import CACHE_KEY, ORIGINAL, review_document
from tools import DATA_DIR, MODEL_NAME, OUTPUT_DIR, PRICES_FILE, load_prices, now_iso

DOCS = sorted(p for p in (DATA_DIR / "practice_docs").iterdir() if p.suffix.lower() in {".html", ".pdf", ".eml"})
RESULTS = OUTPUT_DIR / "cache_test.json"
MAX_ATTEMPTS = 3
SETUPS = [("cached", True), ("no_cache", False)]


def call_record(setup: str, caching: bool, doc: str, run_id: str, attempt: int, index: int,
                req: dict, raw: dict | None, prices: dict) -> dict:
    """One model call. Token counts come from the API's own usage block when available."""
    usage = (raw or {}).get("usage") or {}
    details = usage.get("input_tokens_details") or {}
    out_details = usage.get("output_tokens_details") or {}
    inp = usage.get("input_tokens", req["input_tokens"])
    cached = details.get("cached_tokens", req["cached_input_tokens"])
    write = details.get("cache_write_tokens", req["cache_write_tokens"])
    out = usage.get("output_tokens", req["output_tokens"])
    reasoning = out_details.get("reasoning_tokens", req["reasoning_tokens"])
    uncached = inp - cached - write  # cached and cache-write tokens are part of input_tokens
    cost = {
        "uncached_input": uncached * prices["input_per_1m"] / 1e6,
        "cached_input": cached * prices["cached_input_per_1m"] / 1e6,
        "cache_write": write * prices["cache_write_per_1m"] / 1e6,
        "output": out * prices["output_per_1m"] / 1e6,
    }
    pydantic_matches = (inp, cached, write, out) == (
        req["input_tokens"], req["cached_input_tokens"], req["cache_write_tokens"], req["output_tokens"])
    return {
        "setup": setup,
        "caching": caching,
        "document": doc,
        "run_id": run_id,
        "attempt": attempt,
        "call_index": index,
        "timestamp": req["timestamp"],
        "model": (raw or {}).get("model", MODEL_NAME),
        "response_id": req["response_id"],
        "input_tokens": inp,
        "cached_input_tokens": cached,
        "cache_write_tokens": write,
        "uncached_input_tokens": uncached,
        "output_tokens": out,
        "reasoning_tokens": reasoning,
        "total_tokens": usage.get("total_tokens", inp + out),
        "cost_usd": {k: round(v, 8) for k, v in cost.items()},
        "total_cost_usd": round(sum(cost.values()), 8),
        "raw_api_usage": usage or None,
        "raw_usage_found": raw is not None,
        "usage_matches_pydantic_ai": pydantic_matches,
        "prompt_cache_options": (raw or {}).get("prompt_cache_options"),
        "prompt_cache_key": (raw or {}).get("prompt_cache_key"),
        "prompt_cache_diagnostics": (raw or {}).get("prompt_cache_diagnostics"),
    }


def summarize(calls: list[dict], runs: list[dict], setup: str) -> dict:
    c = [x for x in calls if x["setup"] == setup]
    done = [r for r in runs if r["setup"] == setup and r["status"] == "success"]
    s = lambda key: sum(x[key] for x in c)
    total_cost = sum(x["total_cost_usd"] for x in c)
    return {
        "completed_documents": len(done),
        "failed_attempts": len([r for r in runs if r["setup"] == setup and r["status"] != "success"]),
        "model_calls": len(c),
        "input_tokens": s("input_tokens"),
        "cached_input_tokens": s("cached_input_tokens"),
        "cache_write_tokens": s("cache_write_tokens"),
        "uncached_input_tokens": s("uncached_input_tokens"),
        "output_tokens": s("output_tokens"),
        "reasoning_tokens": s("reasoning_tokens"),
        "total_tokens": s("total_tokens"),
        "calls_with_cached_tokens": len([x for x in c if x["cached_input_tokens"] > 0]),
        "calls_with_zero_cached_tokens": len([x for x in c if x["cached_input_tokens"] == 0]),
        "cache_hit_rate_of_input_tokens": round(s("cached_input_tokens") / s("input_tokens"), 4) if c else None,
        "cost_by_type_usd": {k: round(sum(x["cost_usd"][k] for x in c), 8) for k in c[0]["cost_usd"]} if c else {},
        "total_cost_usd": round(total_cost, 8),
        "avg_cost_per_document_usd": round(total_cost / len(done), 8) if done else None,
        "avg_model_calls_per_document": round(len(c) / len(done), 2) if done else None,
    }


async def main() -> None:
    prices = load_prices()
    experiment_id = uuid.uuid4().hex[:8]
    started = now_iso()
    calls, runs = [], []

    for setup, caching in SETUPS:
        print(f"\n=== {setup}: {len(DOCS)} documents ===")
        for doc in DOCS:
            for attempt in range(1, MAX_ATTEMPTS + 1):
                report = await review_document(str(doc.relative_to(DATA_DIR.parent)), caching=caching, quiet=True, layers=ORIGINAL)
                raw_by_id = {r.get("id"): r for r in report.raw_calls}
                for i, req in enumerate(report.usage.per_request, 1):
                    calls.append(call_record(setup, caching, doc.name, report.run_id, attempt, i, req,
                                             raw_by_id.get(req["response_id"]), prices))
                runs.append({
                    "setup": setup, "document": doc.name, "run_id": report.run_id, "attempt": attempt,
                    "status": report.usage.status, "error": report.error,
                    "model_calls": report.usage.model_requests,
                    "tool_calls": [t.tool for t in report.audit.tool_calls],
                    "decision": report.output.decision if report.output else None,
                    "missing_fields": report.output.missing_fields if report.output else None,
                    "total_cost_usd": round(sum(c["total_cost_usd"] for c in calls if c["run_id"] == report.run_id), 8),
                })
                if report.output is not None:
                    break

    summary = {s: summarize(calls, runs, s) for s, _ in SETUPS}
    unc, cac = summary["no_cache"]["total_cost_usd"], summary["cached"]["total_cost_usd"]
    nc_calls = [c for c in calls if c["setup"] == "no_cache"]
    verification = {
        "all_calls_have_raw_api_usage": all(c["raw_usage_found"] for c in calls),
        "raw_usage_matches_pydantic_ai_for_all_calls": all(c["usage_matches_pydantic_ai"] for c in calls),
        "no_cache_calls_with_nonzero_cached_tokens": len([c for c in nc_calls if c["cached_input_tokens"] > 0]),
        "no_cache_calls_with_nonzero_cache_write_tokens": len([c for c in nc_calls if c["cache_write_tokens"] > 0]),
        "no_cache_all_zero_cached": all(c["cached_input_tokens"] == 0 for c in nc_calls),
        "cached_setup_shows_reuse": summary["cached"]["cached_input_tokens"] > 0,
        "completed_runs": {s: summary[s]["completed_documents"] for s, _ in SETUPS},
    }
    experiment = {
        "experiment_id": experiment_id,
        "started": started,
        "finished": now_iso(),
        "model": MODEL_NAME,
        "prices_per_1m_usd": prices,
        "prices_source": str(PRICES_FILE.relative_to(DATA_DIR.parent)),
        "method": {
            "cached": f"Default implicit prompt caching. Static prefix = prompts/prompt.md + full handbook; "
                      f"stable prompt_cache_key '{CACHE_KEY}'.",
            "no_cache": "prompt_cache_options = {mode: 'explicit'} with no explicit breakpoints, so the API "
                        "neither writes nor reads the prompt cache. Same prompt, handbook, tools and output format.",
            "cost_formula": "uncached_input*input + cached*cached_input + cache_write*cache_write + output*output "
                            "(per 1M); uncached_input = input_tokens - cached_tokens - cache_write_tokens",
        },
        "summary": summary,
        "savings": {
            "dollars": round(unc - cac, 8),
            "percent": round((unc - cac) / unc * 100, 2) if unc else None,
            "formula": "(uncached_cost - cached_cost) / uncached_cost * 100",
        },
        "verification": verification,
        "runs": runs,
        "calls": calls,
    }

    existing = json.loads(RESULTS.read_text()) if RESULTS.exists() else {"experiments": []}
    existing["experiments"].append(experiment)
    RESULTS.write_text(json.dumps(existing, indent=2) + "\n")

    print("\n" + json.dumps({"summary": summary, "savings": experiment["savings"], "verification": verification}, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
