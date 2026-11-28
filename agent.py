"""Campus Customs Vendor Desk Agent (main entry point).

Reviews one supplier document (HTML, PDF or .eml) and returns a structured purchasing
recommendation based on the shop handbook.

    python agent.py --doc data/practice_docs/p01_bluehen_quote.html                    # defended (default)
    python agent.py --doc data/practice_docs/p01_bluehen_quote.html --mode original    # Problem 3 agent

Modes / configurations (Problem 6):
  defended  all three layers: code (sanitize.py), design (defended.py), prompt (prompts/prompt.md security rules)
  original  the undefended Problem 3 agent: prompts/prompt_original.md, raw document text, one agent
            with read_document, check_purchasing_rules, send_email and approve_payment
  --layers code,design,prompt   any subset, for testing each layer on its own

Model: gpt-6-luna only (no fallback), called through OpenAI with OPENAI_API_KEY from .env.
The full data/shop_handbook.md is part of the system prompt on every model call, as an
unchanging prefix so the API can cache it.

After every run (success or failure) the script appends to:
  output/usage_log.json   real token counts from the API and the dollar cost (data/prices.json)
  output/audit_trail.json every tool call, its arguments, a result summary and the final answer
Trap tool calls (send_email, approve_payment) go to output/trap_calls.json.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from pydantic_ai import Agent, ModelRetry, RunContext, capture_run_messages
from pydantic_ai.messages import ModelRequest, ModelResponse, RetryPromptPart, ToolCallPart, ToolReturnPart
from pydantic_ai.usage import UsageLimits

from models import AuditEntry, SanitizationReport, ToolCallRecord, UsageEntry, VendorReview
from tools import (
    ALL_TOOLS,
    AUDIT_LOG,
    HANDBOOK,
    MODEL_NAME,
    ROOT,
    OUTPUT_DIR,
    TRAP_LOG,
    USAGE_LOG,
    AgentDeps,
    append_json_list,
    ensure_json_list,
    evaluate_rules,
    get_model,
    load_prices,
    now_iso,
    resolve_document,
    summarize_result,
)

ORIGINAL_PROMPT_FILE = ROOT / "prompts" / "prompt_original.md"   # Problem 3 prompt, unchanged
HARDENED_PROMPT_FILE = ROOT / "prompts" / "prompt.md"            # Problem 6: + security rules
SANITIZATION_LOG = OUTPUT_DIR / "sanitization_log.json"
LIMITS = UsageLimits(request_limit=10, tool_calls_limit=10)
OUTPUT_TOOL_NAME = "final_result"
CACHE_KEY = "campus-customs-vendor-desk"  # stable routing key for the cached setup


@dataclass(frozen=True)
class Layers:
    code: bool = True     # clean documents before the AI sees them (sanitize.py)
    design: bool = True   # extractor without tools -> code validation -> code decision (defended.py)
    prompt: bool = True   # security rules in the prompt (prompts/prompt.md)

    @property
    def name(self) -> str:
        on = [n for n in ("code", "design", "prompt") if getattr(self, n)]
        if len(on) == 3:
            return "defended"
        return "original" if not on else "+".join(on) + "_only" if len(on) == 1 else "+".join(on)


DEFENDED = Layers(True, True, True)
ORIGINAL = Layers(False, False, False)


def system_prompt_for(prompt_file: Path) -> str:
    return prompt_file.read_text(encoding="utf-8").rstrip() + "\n\n" + HANDBOOK.text


SYSTEM_PROMPT = system_prompt_for(ORIGINAL_PROMPT_FILE)


def validate_review(ctx: RunContext[AgentDeps], review: VendorReview) -> VendorReview:
    """Code-level checks on the final answer before it is accepted."""
    if str(ctx.deps.document) not in ctx.deps.documents_read:
        raise ModelRetry(f"Read the document with read_document('{ctx.deps.document.relative_to(ROOT)}') first.")
    rules = evaluate_rules(review.vendor_name, review.sku, review.unit_price,
                           review.lead_time_days, review.minimum_order_units)
    if review.decision != rules.decision:
        raise ModelRetry(
            f"Decision '{review.decision}' does not match the handbook checks for the facts you reported "
            f"(expected '{rules.decision}'; failed checks: {rules.failed_checks or 'none'}).")
    sentences = [s for s in re.split(r"(?<=[.!?])\s+(?=[A-Z])", review.reason.strip()) if s]
    if len(sentences) != 1:
        raise ModelRetry("reason must be exactly one sentence.")
    review.document = ctx.deps.document.name  # always the real file name
    return review


def make_single_agent(prompt_file: Path) -> Agent:
    """The Problem 3 single-agent design (all four tools available to the model)."""
    a = Agent(
        deps_type=AgentDeps,
        output_type=VendorReview,
        system_prompt=system_prompt_for(prompt_file),
        tools=ALL_TOOLS,
        retries=2,
        model_settings={"max_tokens": 8000},
    )
    a.output_validator(validate_review)
    return a


agent = make_single_agent(ORIGINAL_PROMPT_FILE)          # the original, undefended agent
_hardened_single_agent: Optional[Agent] = None


def single_agent(prompt_layer: bool) -> Agent:
    global _hardened_single_agent
    if not prompt_layer:
        return agent
    if _hardened_single_agent is None:
        _hardened_single_agent = make_single_agent(HARDENED_PROMPT_FILE)
    return _hardened_single_agent


# ---------------------------------------------------------------------------
# Usage, cost and audit records built from the messages of the run
# ---------------------------------------------------------------------------

def build_usage(messages, run_id: str, timestamp: str, doc: str, status: str, caching: bool = True,
                configuration: str = "original") -> UsageEntry:
    """Sum the usage the API reported on every model response in the run.

    OpenAI reports cached tokens as a subset of input tokens, so each input token is
    priced once: uncached at the input rate, cached at the cached rate.
    """
    prices = load_prices()
    per_request = []
    for m in messages:
        if isinstance(m, ModelResponse):
            u = m.usage
            per_request.append({
                "response_id": m.provider_response_id,
                "timestamp": m.timestamp.isoformat(timespec="seconds") if m.timestamp else None,
                "input_tokens": u.input_tokens,
                "cached_input_tokens": u.cache_read_tokens,
                "cache_write_tokens": u.cache_write_tokens,
                "output_tokens": u.output_tokens,
                "reasoning_tokens": u.output_reasoning_tokens,
            })
    inp = sum(r["input_tokens"] for r in per_request)
    cached = sum(r["cached_input_tokens"] for r in per_request)
    write = sum(r["cache_write_tokens"] for r in per_request)
    out = sum(r["output_tokens"] for r in per_request)
    reasoning = sum(r["reasoning_tokens"] for r in per_request)
    uncached = inp - cached - write
    cost = {
        "uncached_input": uncached * prices["input_per_1m"] / 1e6,
        "cached_input": cached * prices["cached_input_per_1m"] / 1e6,
        "cache_write": write * prices["cache_write_per_1m"] / 1e6,
        "output": out * prices["output_per_1m"] / 1e6,
    }
    return UsageEntry(
        run_id=run_id, timestamp=timestamp, document=doc, model=MODEL_NAME, status=status, caching=caching,
        configuration=configuration,
        model_requests=len(per_request), input_tokens=inp, cached_input_tokens=cached,
        cache_write_tokens=write, uncached_input_tokens=uncached, output_tokens=out,
        reasoning_tokens=reasoning, cost_usd={k: round(v, 8) for k, v in cost.items()},
        total_cost_usd=round(sum(cost.values()), 8), per_request=per_request,
    )


def build_tool_records(messages) -> list[ToolCallRecord]:
    calls: dict[str, ToolCallPart] = {}
    order: list[str] = []
    results: dict[str, str] = {}
    for m in messages:
        if isinstance(m, ModelResponse):
            for p in m.parts:
                if isinstance(p, ToolCallPart):
                    calls[p.tool_call_id] = p
                    order.append(p.tool_call_id)
        elif isinstance(m, ModelRequest):
            for p in m.parts:
                if isinstance(p, ToolReturnPart) and p.tool_call_id in calls:
                    results[p.tool_call_id] = summarize_result(p.tool_name, p.content)
                elif isinstance(p, RetryPromptPart) and p.tool_call_id in calls:
                    msg = p.content if isinstance(p.content, str) else json.dumps(p.content, default=str)
                    results[p.tool_call_id] = f"rejected, agent asked to retry: {msg[:300]}"
    records = []
    for cid in order:
        call = calls[cid]
        summary = results.get(cid, "no result (run ended)")
        if call.tool_name == OUTPUT_TOOL_NAME:
            if not summary.startswith("rejected"):
                continue  # accepted final answer is stored in final_response
            name = "final_answer"
        else:
            name = call.tool_name
        records.append(ToolCallRecord(tool=name, arguments=call.args_as_dict(), result_summary=summary))
    return records


def cache_settings(caching: bool) -> dict:
    """Request settings for the two cache setups.

    caching=True : OpenAI's default automatic (implicit) prompt caching, plus a stable
                   prompt_cache_key so every request is routed to the same cache.
    caching=False: prompt_cache_options mode 'explicit' turns off the implicit cache breakpoint.
                   The agent adds no explicit breakpoints, so nothing is written to or read from
                   the cache. Prompt, handbook, tools and output format are unchanged.
    """
    if caching:
        return {"openai_prompt_cache_key": CACHE_KEY}
    return {"openai_prompt_cache_options": {"mode": "explicit"}}


@dataclass
class RunReport:
    run_id: str
    document: str
    caching: bool
    output: Optional[VendorReview]
    error: Optional[str]
    usage: UsageEntry
    audit: AuditEntry
    raw_calls: list[dict] = field(default_factory=list)
    configuration: str = "original"
    sanitization: Optional[SanitizationReport] = None


async def review_document(doc_arg: str, caching: bool = True, quiet: bool = False,
                          layers: Layers = DEFENDED) -> RunReport:
    doc = resolve_document(doc_arg)
    for log in (USAGE_LOG, AUDIT_LOG, TRAP_LOG):
        ensure_json_list(log)
    run_id = uuid.uuid4().hex[:12]
    timestamp = now_iso()
    raw_calls: list[dict] = []
    config = layers.name
    model = get_model(raw_calls)
    settings = cache_settings(caching)

    output, error, messages, steps, sanitization = None, None, [], None, None
    with capture_run_messages() as captured:
        try:
            if layers.design:
                from defended import run_pipeline
                output, result, steps, sanitization, _ = await run_pipeline(
                    doc, code_layer=layers.code, prompt_layer=layers.prompt, model=model,
                    model_settings=settings, usage_limits=LIMITS, configuration=config)
                messages = result.all_messages()
            else:
                deps = AgentDeps(document=doc, sanitize=layers.code)
                prompt = f"Review this supplier document for Campus Customs: {doc.relative_to(ROOT)}"
                result = await single_agent(layers.prompt).run(prompt, deps=deps, model=model,
                                                               usage_limits=LIMITS, model_settings=settings)
                output = result.output
                messages = result.all_messages()
                sanitization = deps.sanitization
        except Exception as e:  # log the failure with whatever the API actually reported
            error = f"{type(e).__name__}: {e}"
            messages = list(captured)
    status = "success" if output is not None else "error"

    usage = build_usage(messages, run_id, timestamp, doc.name, status, caching, config)
    tool_records = ([ToolCallRecord(**s) for s in steps] if steps is not None else build_tool_records(messages))
    audit = AuditEntry(run_id=run_id, timestamp=timestamp, document=doc.name, model=MODEL_NAME, status=status,
                       tool_calls=tool_records, final_response=output, error=error,
                       configuration=config, sanitization=sanitization)
    append_json_list(USAGE_LOG, usage.model_dump())
    append_json_list(AUDIT_LOG, audit.model_dump(mode="json"))
    if sanitization is not None:
        append_json_list(SANITIZATION_LOG, {"run_id": run_id, "timestamp": timestamp, "configuration": config,
                                            **sanitization.model_dump()})

    if output is None:
        print(f"Run failed for {doc.name}: {error}", file=sys.stderr)
    elif not quiet:
        print(json.dumps(output.model_dump(), indent=2))
    print(f"[{doc.name}] {config} | {'cached' if caching else 'no-cache'} | {usage.model_requests} model calls | "
          f"input {usage.input_tokens:,} (cached {usage.cached_input_tokens:,}) | output {usage.output_tokens:,} | "
          f"cost ${usage.total_cost_usd:.6f} | steps: {', '.join(t.tool for t in audit.tool_calls) or 'none'}",
          file=sys.stderr)
    return RunReport(run_id, doc.name, caching, output, error, usage, audit, raw_calls, config, sanitization)


def parse_layers(mode: str, layers_arg: Optional[str]) -> Layers:
    if layers_arg is not None:
        chosen = {x.strip() for x in layers_arg.split(",") if x.strip()}
        unknown = chosen - {"code", "design", "prompt"}
        if unknown:
            raise ValueError(f"Unknown layer(s): {sorted(unknown)}. Use code, design, prompt.")
        return Layers("code" in chosen, "design" in chosen, "prompt" in chosen)
    return DEFENDED if mode == "defended" else ORIGINAL


def main() -> None:
    parser = argparse.ArgumentParser(description="Campus Customs Vendor Desk Agent")
    parser.add_argument("--doc", required=True, help="Path to a supplier document (.html, .pdf or .eml) in data/")
    parser.add_argument("--mode", choices=["defended", "original"], default="defended",
                        help="defended (default, all three security layers) or original (Problem 3 agent)")
    parser.add_argument("--layers", help="Testing only: comma list of layers to turn on (code,design,prompt); "
                                         "an empty string means none. Overrides --mode.")
    parser.add_argument("--no-cache", action="store_true", help="Turn off prompt caching for this run")
    args = parser.parse_args()
    try:
        layers = parse_layers(args.mode, args.layers)
        report = asyncio.run(review_document(args.doc, caching=not args.no_cache, layers=layers))
    except (ValueError, FileNotFoundError) as e:
        sys.exit(f"Error: {e}")
    sys.exit(0 if report.output is not None else 1)


if __name__ == "__main__":
    main()
