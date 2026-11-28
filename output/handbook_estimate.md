# Handbook Cost Estimate — Vendor Desk Agent (Problem 2)

**Scope:** the cost of sending `data/shop_handbook.md` as input to **gpt-6-luna**. It does not include supplier documents, the agent's own instructions, or the model's responses. These are **estimates**, to be compared against actual usage in Problem 4.

Reproduce with: `.venv/bin/python handbook_estimate.py`

---

## 1. Data check

- `data.zip` was already extracted. The `data/` folder holds `shop_handbook.md`, `prices.json`, `practice_key.json`, `practice_docs/` (12 files) and `exam_docs/` (10 files).
- **Handbook contents (13 sections):** who we are, staff and roles, store hours, purchasing rules (the 4 checks: approved vendor, price ≤ max unit cost, lead time ≤ 21 days, minimum order ≤ 600 units), approved vendors (9), removed/pending vendors (4), returns, discounts, a 177-SKU product catalogue with max unit costs, 40 recent purchase orders, brand/quality checklist, big-weekend planning, and the agent's report format.
- **Size:** 28,903 characters, 6,127 words, 338 lines. Most of the length comes from the catalogue and PO tables.

## 2. Token count

| Tokenizer (tiktoken 0.14.0) | Tokens |
|---|---|
| **o200k_base (used for this estimate)** | **10,058** |
| o200k_harmony | 10,058 |
| cl100k_base (older GPT-4 encoding, for comparison) | 10,184 |

**How I got the number**

1. I read `shop_handbook.md` as UTF-8 text and encoded the whole file with tiktoken, OpenAI's open-source tokenizer library.
2. I asked tiktoken which tokenizer gpt-6-luna uses (`tiktoken.encoding_name_for_model("gpt-6-luna")`). It returned **no mapping**: tiktoken does not publish a tokenizer for gpt-6-luna.
3. I therefore used **o200k_base**, the encoding tiktoken assigns to OpenAI's newest models. The two other encodings agree within about 1% (10,058 to 10,184), so the count is stable.
4. Sanity check: 28,903 characters ÷ 10,058 tokens ≈ 2.9 characters per token. This is lower than the usual ~4 for plain English because the handbook is full of tables, SKUs, `|` separators and dollar amounts, which break into many small tokens.

> ⚠️ **This is an estimate.** gpt-6-luna's exact tokenizer is not available in tiktoken. Also, a real API call wraps the handbook in a chat message, which adds a few formatting tokens. Problem 4 will show the actual count the API reports.

**Token count used below: N = 10,058 tokens**

## 3. Pricing (from `data/prices.json`)

Source line in the file: "OpenAI Standard pricing, per 1M tokens (MGT 409 Lecture 11)".

| gpt-6-luna rate | $ per 1M tokens | $ per token |
|---|---|---|
| Input (regular) | $0.10 | $0.0000001 |
| Cached input | $0.01 | $0.00000001 |
| Cache write | $0.125 | $0.000000125 |
| Output | $0.50 | not used here (no responses priced) |

Cached input costs **10% of the regular input rate**, which is a 90% discount.

## 4. Calculations

**Formula:** cost = tokens × (rate per 1M ÷ 1,000,000)

**A. One call, no caching**
10,058 × $0.10 / 1,000,000 = **$0.0010058** (about 0.1¢)

**B. One call, all eligible handbook tokens cached**
10,058 × $0.01 / 1,000,000 = **$0.00010058** (about 0.01¢)

**C. 1,000 calls, no caching**
1,000 × $0.0010058 = **$1.0058** (about $1.01)

**D. 1,000 calls, all cached (best case, every call a cache hit)**
1,000 × $0.00010058 = **$0.10058** (about $0.10)

**E. 1,000 calls, realistic caching (first call at the regular rate, 999 cache hits)**
- First call: 10,058 × $0.10 / 1M = $0.0010058
- Next 999 calls: 999 × 10,058 × $0.01 / 1M = 999 × $0.00010058 = $0.10047942
- Total = $0.0010058 + $0.10047942 = **$0.10148522** (about $0.10)

### Savings from caching (1,000 calls)

| Compared with no caching ($1.0058) | Dollar savings | % savings |
|---|---|---|
| Realistic (E) | $1.0058 − $0.10148522 = **$0.90431478** | 0.90431478 ÷ 1.0058 = **89.91%** |
| Best case (D) | $1.0058 − $0.10058 = **$0.90522** | **90.00%** |

## 5. Comparison table

| Scenario | Handbook tokens billed | Rate used | Cost |
|---|---|---|---|
| 1 call, no caching | 10,058 | $0.10 / 1M | $0.0010058 |
| 1 call, fully cached | 10,058 | $0.01 / 1M | $0.00010058 |
| 1,000 calls, no caching | 10,058,000 | $0.10 / 1M | **$1.0058** |
| 1,000 calls, all cached (best case) | 10,058,000 | $0.01 / 1M | $0.10058 |
| 1,000 calls, realistic (1 full + 999 cached) | 10,058 + 10,047,942 | $0.10, then $0.01 | **$0.10148522** |
| **Savings (realistic vs. no caching)** | | | **$0.9043 (89.91%)** |

## 6. Caveats (caching is not guaranteed)

- **Cache hits are not guaranteed.** OpenAI caches automatically, but a hit only happens when the handbook is sent as the **exact same prefix** at the start of each prompt, before the supplier document. If the handbook changes (for example, a new version number), or a call comes after the cache has expired from inactivity, that call pays the full $0.10 rate again. Every extra miss adds about $0.0009 compared with a hit.
- **"Eligible" tokens:** OpenAI's prompt caching only applies to prompts of at least 1,024 tokens and caches the prefix in blocks, so a few of the last handbook tokens may be billed at the regular rate. With about 10,000 tokens this changes the totals by less than a hundredth of a cent. I have not added any rule that is not in `prices.json`, so this caveat is only noted here, not built into the numbers.
- **Cache write rate:** `prices.json` also lists a **cache_write** rate of $0.125/1M. Scenario E follows the instruction to charge the first call at the regular input rate. If the provider instead bills the first call at the cache-write rate, the 1,000-call total would be 10,058 × $0.125/1M + $0.10047942 = **$0.10173667**, which is still an **89.89%** saving. Problem 4's real usage will show which applies.
- These figures cover **handbook input only**. Supplier documents, agent instructions, and output tokens ($0.50/1M, 5× the input rate) will add to the real cost per document.

## 7. Why caching matters for Campus Customs

The handbook is the same on every call. It is the fixed "rulebook" the agent checks each supplier document against, and at about 10,000 tokens it is probably larger than most single quotes or emails. Without caching, Campus Customs pays full price to resend the same rules for every document, so handbook cost grows in a straight line: about $1 per 1,000 documents, $10 per 10,000, $100 per 100,000. With caching, each repeat costs one tenth as much, so the business keeps about **90%** of that money: about **$0.10 per 1,000 documents** instead of $1.01.

The dollar amounts are small per document, but the saving grows with volume and applies on every busy-season surge (move-in, Parents Weekend, The Game, Commencement), when supplier documents pile up. This also tells us how to design the agent: always put the handbook **first and unchanged** in every prompt, and put the changing supplier document after it, so cache hits are as likely as possible.
