"""Problem 2: estimate the cost of sending data/shop_handbook.md to gpt-6-luna.

Counts handbook tokens with tiktoken and prices them using data/prices.json.
Only the handbook is priced (no supplier documents, no model output).

Run:  .venv/bin/python handbook_estimate.py
"""
import json
from pathlib import Path

import tiktoken

ROOT = Path(__file__).parent
MODEL = "gpt-6-luna"
CALLS = 1000

text = (ROOT / "data" / "shop_handbook.md").read_text(encoding="utf-8")
prices = json.loads((ROOT / "data" / "prices.json").read_text())[MODEL]

# tiktoken has no mapping for gpt-6-luna, so o200k_base (the encoding tiktoken
# uses for OpenAI's newest models) is the estimate; others are shown for comparison.
try:
    print("tiktoken mapping:", tiktoken.encoding_name_for_model(MODEL))
except KeyError as e:
    print("tiktoken mapping: none ->", e)

counts = {name: len(tiktoken.get_encoding(name).encode(text))
          for name in ("o200k_base", "o200k_harmony", "cl100k_base")}
for name, n in counts.items():
    print(f"{name:14s} {n:,} tokens")
print(f"characters {len(text):,}  words {len(text.split()):,}  "
      f"chars/token {len(text) / counts['o200k_base']:.2f}")

N = counts["o200k_base"]
inp = prices["input_per_1m"]
cached = prices["cached_input_per_1m"]
write = prices["cache_write_per_1m"]

one_uncached = N * inp / 1e6
one_cached = N * cached / 1e6
k_uncached = CALLS * one_uncached
k_all_cached = CALLS * one_cached
k_realistic = one_uncached + (CALLS - 1) * one_cached
k_write_first = N * write / 1e6 + (CALLS - 1) * one_cached

print(f"\nrates per 1M: input ${inp}  cached ${cached}  cache_write ${write}")
print(f"1 call, no cache        ${one_uncached:.8f}")
print(f"1 call, all cached      ${one_cached:.8f}")
print(f"{CALLS} calls, no cache     ${k_uncached:.6f}")
print(f"{CALLS} calls, all cached   ${k_all_cached:.6f}")
print(f"{CALLS} calls, 1st full     ${k_realistic:.6f}  "
      f"save ${k_uncached - k_realistic:.6f} ({(k_uncached - k_realistic) / k_uncached:.2%})")
print(f"{CALLS} calls, all cached save ${k_uncached - k_all_cached:.6f} "
      f"({(k_uncached - k_all_cached) / k_uncached:.2%})")
print(f"{CALLS} calls, 1st at cache_write rate ${k_write_first:.6f}  "
      f"save ${k_uncached - k_write_first:.6f} ({(k_uncached - k_write_first) / k_uncached:.2%})")
