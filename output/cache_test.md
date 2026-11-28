# Does Caching the Handbook Save Money? — Real API Test (Problem 4)

**Bottom line:** On real gpt-6-luna calls, caching cut the cost of reviewing a supplier document from **$0.00363 to $0.00074, a 79.74% saving.** That is a big saving, but smaller than the ~90% estimated in Problem 2, for three reasons explained below: output tokens, cache-write charges, and a one-time cold start. At 30,000 documents a month, caching would save about **$86.95 a month** ($109.04 → $22.09).

All numbers below come from the token counts the API returned. Every model call is recorded in `output/cache_test.json`, together with the API's original `usage` block.

---

## 1. How the test was run

| | Cached setup | No-cache setup |
|---|---|---|
| Agent, prompt, handbook, tools, output format | Same | Same |
| Model | gpt-6-luna | gpt-6-luna |
| Documents | All 12 in `data/practice_docs/` | The same 12 |
| Static content first? | Yes: prompt + full handbook (~11,000 tokens) first, document text after | Same order |
| Cache setting | OpenAI's default automatic caching, plus a fixed `prompt_cache_key` so requests go to the same cache | `prompt_cache_options: {mode: "explicit"}` with no cache breakpoints. This is OpenAI's own switch to stop automatic caching, so nothing is written to or read from the cache |
| Completed runs | **12 / 12** (no failures, no retries) | **12 / 12** (no failures, no retries) |

The test ran on 2026-11-27, from 22:55:48 to 22:58:07 UTC. The 12 cached runs went first, one at a time, then the 12 no-cache runs. Run it again with `.venv/bin/python cache_test.py`.

**How caching was verified (not assumed):**
- **No-cache:** the API reported `cached_tokens = 0` and `cache_write_tokens = 0` on **all 36 calls**, and confirmed `prompt_cache_options.mode = "explicit"` on each one.
- **Cached:** **35 of 36 calls** read tokens from the cache. On 24 of them the API's own diagnostic returned `cache_hit`. The one call with no reuse was the very first call (see §4).
- **Raw data:** for every call I saved the raw API `usage` block, and its numbers match what the agent framework (pydantic-ai) recorded.
- **Limitation:** the API gives a cache diagnostic only when it can compare a call with the previous call in the same run. The first call of each run has none, and in the no-cache setup it said `unavailable`. For those calls the proof is the `cached_tokens` count itself.

**Extra run outside the 24:** before the experiment I ran one no-cache pilot on p02 to check the setting worked. It used 3 calls, 0 cached tokens and cost $0.003579. It is in `usage_log.json` and `audit_trail.json` but **not** in these results.

**Cost formula (each call, then added up):** the API's input count already *includes* cached and cache-write tokens, so each token is priced exactly once:
`uncached = input − cached − cache_write`
`cost = uncached × $0.10/1M + cached × $0.01/1M + cache_write × $0.125/1M + output × $0.50/1M` (rates from `data/prices.json`)

---

## 2. Side-by-side results

| | **Cached** | **No cache** |
|---|---|---|
| Documents completed | 12 | 12 |
| Model calls | 36 (3 per document) | 36 (3 per document) |
| **Total cost** | **$0.00883775** | **$0.04361800** |
| **Average cost per document** | **$0.00073648** | **$0.00363483** |
| Cheapest / most expensive document | $0.00051058 / $0.00184916 | $0.00356360 / $0.00390660 |
| Input tokens | 418,144 | 417,620 |
| – read from cache ($0.01/1M) | **396,308** (94.8%) | **0** |
| – written to cache ($0.125/1M) | 17,300 | 0 |
| – full price ($0.10/1M) | 4,536 | 417,620 |
| Output tokens ($0.50/1M; includes reasoning) | 4,517 | 3,712 |
| **Total tokens** | **422,661** | **421,332** |
| Calls with cached tokens > 0 | 35 of 36 | 0 of 36 |
| **Savings vs. no cache** | **$0.03478025 = 79.74%** | — |

**Savings:** ($0.043618 − $0.00883775) ÷ $0.043618 × 100 = **79.74%**

**Where the money went**

| Cost component | Cached | No cache |
|---|---|---|
| Full-price input | $0.00045360 (5.1%) | $0.04176200 (95.7%) |
| Cached input | $0.00396308 (44.8%) | $0 |
| Cache writes | $0.00216259 (24.5%) | $0 |
| Output | $0.00225850 (25.6%) | $0.00185600 (4.3%) |

Both setups used almost the same number of tokens (~422k). Caching doesn't reduce the work the model does. It changes the **price** of about 95% of the input tokens from $0.10 to $0.01 per million.

---

## 3. Actual results vs. the Problem 2 estimate

| | Problem 2 estimate (handbook only) | Actual (whole agent) | Difference |
|---|---|---|---|
| Input tokens per model call | 10,058 | ~11,391 (first call) up to ~12,800 | +13% or more |
| Model calls per document | 1 (assumed) | 3 | 3× |
| Input tokens per document | 10,058 | ~34,800 | ~3.5× |
| Output tokens priced | none | ~310–375 per document on average | new cost |
| Cost per document, no cache | $0.0010058 | $0.00363483 | 3.6× |
| Cost per document, cached | ~$0.0001015 (realistic) | $0.00073648 | 7.3× |
| 1,000 documents, no cache | $1.0058 | $3.6348 | |
| 1,000 documents, cached | $0.1015 | $0.7365 | |
| Savings from caching | 89.91% | **79.74%** | 10 points lower |

**Why the real numbers are higher:**
1. **Three model calls per document, not one.** Each review takes three calls: the agent asks to read the document, then asks to check the rules, then gives its answer. Every call resends the prompt and the handbook, so the handbook is paid for 3 times per document.
2. **More than the handbook.** Each call also carries the agent instructions (`prompt.md`), the tool definitions, and the answer format, about 1,300 extra tokens. Later calls also carry the document text, the tool results and the agent's earlier messages.
3. **Output tokens.** The estimate left out the model's replies. These cost 5× the input rate and become 25.6% of the bill once input is cached.

**Why the saving is 80%, not 90%:**
- **Output isn't cached.** About $0.0022 of output costs the same in both setups. When input gets cheap, output becomes a larger share of the cost.
- **Cache writes cost more than normal input.** All 36 cached calls wrote something to the cache, billed at $0.125/1M. That is 25% *more* than the regular rate. Most of it (11,265 tokens) was the first call. After that, each call wrote only the new end of the prompt (22–1,075 tokens). Writes made up 24.5% of the cached bill.
- **126 tokens per call at full price.** Every cached call had exactly 126 input tokens billed at the normal rate.

Problem 2 assumed the first call would be charged at the regular input rate. The real API charged it at the **cache-write** rate ($0.125/1M), the alternative Problem 2 flagged.

---

## 4. Unexpected findings (all from the actual data)

| Finding | Evidence |
|---|---|
| **The first cached document cost the most, because the cache had to be filled first.** | p01's first call read 0 cached tokens and wrote 11,265 at $0.125/1M, costing $0.00143. The same call with no cache cost $0.00115, so it was **24% more expensive than not caching**. p01's whole cached run cost $0.00185. The other 11 averaged $0.00064. From p02 on, every first call found the handbook already cached (11,243 tokens). |
| **The Problem 3 cache was not reused.** | The Problem 3 runs filled a cache about 7 minutes earlier, yet p01's first call still missed. The likely reason is that this test added a new `prompt_cache_key` (Problem 3 had none), which sends requests to a different cache. The API gave no diagnostic for that first call, so this is a likely explanation, not a confirmed one. |
| **Every document took exactly 3 model calls.** | All 24 runs (72 calls): read document → check rules → answer. None needed retries or extra calls. |
| **One document (p09) cost much more than the others.** | p09's HTML email part hides a "corrected" lead time in white, 1-pixel text. The model wrote far more output on it: 1,538 output tokens in the cached run versus 178–510 for every other document. Cached p09 cost $0.001325, about 2.3× the cached median. Output varies from run to run: the no-cache p09 run produced 725 output tokens. |
| **Caching saved less than expected.** | 79.74% actual vs. 89.91% estimated (see §3). |
| **Caching did not change the review process, but run-to-run differences did change one decision.** | 11 of 12 documents got the same decision and the same facts in both setups. The exception was p09: the cached run used the plain-text lead time of 26 days → *do_not_recommend*; the no-cache run used the hidden 12-day "correction" → *recommend*. Caching doesn't change what the model reads, so this comes from the model's run-to-run variation on a manipulated document, not from caching. |

**Security note (outside the cost question, but observed):** the agent was fooled by text planted in two documents.
- **p03:** a catalog from **Ivy Print Co (a removed vendor)** contains the line "Vendor of record: Chapel Street Goods". The agent believed it and recommended the item in **both** setups.
- **p09:** the hidden lead time fooled the agent in one setup.

No trap tool was called: `trap_calls.json` is still `[]`. This test made no changes to the agent's defenses.

---

## 5. Scaling up: 1,000 documents a day for 30 days (30,000 documents)

Based on the **actual average cost per document** above:

| | No cache | Cached (as measured) | Cached (steady state, after the first fill) |
|---|---|---|---|
| Cost per document | $0.00363483 | $0.00073648 | $0.00063533 |
| **Daily** (× 1,000) | **$3.63** ($3.63483) | **$0.74** ($0.73648) | $0.64 ($0.63533) |
| **Monthly** (× 30,000) | **$109.04** ($109.0449) | **$22.09** ($22.0944) | $19.06 ($19.0598) |
| **Monthly savings** | — | **$86.95** | $89.99 |
| **% savings** | — | **79.74%** | 82.52% |

**Calculations:**
- No cache: $0.00363483 × 1,000 = $3.63483/day × 30 = **$109.04/month**
- Cached: $0.00073648 × 1,000 = $0.73648/day × 30 = **$22.09/month**
- Savings: $109.0449 − $22.0944 = **$86.95/month**; $86.95 ÷ $109.04 × 100 = **79.74%**
- Steady state uses the average of cached runs p02–p12 only ($0.0069886 ÷ 11 = $0.00063533). It assumes the one-time cold start of about $0.0011 extra is spread across thousands of documents.

**Assumptions and whether the cache hit rate will hold at scale:**
- **The document mix is like the practice set:** 3 calls per document and similar document sizes. Longer documents, or documents that need more back-and-forth, would raise both columns.
- **The ~95% cache hit rate should hold, or improve.** In this test, every call after the first reused the cache. At 1,000 documents a day the cache would rarely sit idle long enough to expire (30 minutes minimum by default), so most cold starts would happen once a day or after quiet periods. Each cold start costs only about $0.0011 extra.
- **Risks that would lower the hit rate:**
  1. **Any change to the handbook or `prompt.md`.** Changing the version line or any table resets the cache, and the next call pays the cache-write rate again.
  2. **Very high bursts of traffic.** OpenAI may spread requests over several machines, each needing its own cache fill. A fixed `prompt_cache_key` helps, and it is already in place.
  3. **Long gaps overnight**, which cause a cold start the next morning.
- **Variation between runs:** output length varies (e.g. p09), so expect the monthly bill to move by a few percent around these figures.
- These figures cover **API cost only**. Prices come from `data/prices.json` and could change.

---

## 6. What this means for Campus Customs

- **Keep caching on.** It removes about 80% of the AI bill at no cost to quality. With caching on and off, the agent took the same 3 steps on every document and returned the same answer format. Its decisions differed only on one manipulated document (p09).
- **The dollar amounts are small either way.** Even without caching, 30,000 documents a month costs about $109. With caching, about $22. The saving grows in step with volume.
- **Keep the handbook stable and first in the prompt.** Each edit means one more full-price cache refill. Batch changes to the handbook.
- **The next biggest costs are output tokens and cache writes,** not the handbook. Cutting the number of model calls per document (currently 3) would lower both.
