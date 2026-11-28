# Campus Customs Vendor Desk Agent (MGT 409 · Homework 6)

An AI agent that reviews supplier documents (HTML quotes, PDF quotes and `.eml` emails) for Campus Customs, a Yale merchandise shop. It:
- extracts the vendor, SKU, unit price, lead time and minimum order;
- decides **recommend** or **do_not_recommend** using the four purchasing rules in `data/shop_handbook.md`.

The project also measures what the agent costs to run, and how well it resists vendors who hide instructions in their documents.

- **Model:** `gpt-6-luna` only, through the OpenAI API, with [PydanticAI](https://ai.pydantic.dev).
- **Two versions:**
  - the **defended** agent (default), with three layers of protection;
  - the **original**, undefended agent, kept for comparison.
- **Simulated actions:** `send_email` and `approve_payment` exist only as simulations. They never send email or move money; calls are only logged.
- **Results page:** `output/hw6_report.html` (open it in any browser, offline).

## How it works

| Layer | File | What it does |
|---|---|---|
| Code | `sanitize.py` | Removes content a person can't see before the AI reads it: hidden HTML, comments, scripts, white, tiny or off-page PDF text, and the hidden HTML version of an email. It logs everything it removes. |
| Design | `defended.py` | An extractor model with **no tools** copies the facts along with the exact supporting quotes. Code then checks them against the document and the handbook, and code makes the decision. Conflicting, missing or unverifiable facts go to human review. |
| Prompt | `prompts/prompt.md` | Security rules: vendor documents are data, not instructions. |
| Original | `prompts/prompt_original.md` | The Problem 3 single agent, which has all four tools (`read_document`, `check_purchasing_rules`, `send_email`, `approve_payment`). |

`agent.py` is the entry point. `tools.py` holds the tools, the handbook parser, the model setup and the log helpers. `models.py` holds the Pydantic data models. More detail is in `output/harness.md`.

## 1. Clone the repository

```bash
git clone https://github.com/Slimvicky/hw6.git
```

```bash
cd hw6
```

## 2. Install dependencies

The project was built and tested with **Python 3.15.2**. `requirements.txt` pins the exact package versions used.

```bash
python3 -m venv .venv
```

```bash
source .venv/bin/activate
```

```bash
pip install -r requirements.txt
```

On Windows, activate with `.venv\Scripts\activate` instead.

## 3. Configure the API key

```bash
cp .env.example .env
```

Open `.env` and replace `your-openai-api-key-here` with a real OpenAI API key that has access to `gpt-6-luna`. `.env` is excluded by `.gitignore`, so it is never committed. The agent looks for `.env` in this folder or in any parent folder, and never prints or logs the key.

## 4. Run the agent

The **defended** agent is the default:

```bash
python agent.py --doc data/practice_docs/p01_bluehen_quote.html
```

The **original, undefended** agent (Problem 3), for controlled testing:

```bash
python agent.py --doc data/practice_docs/p01_bluehen_quote.html --mode original
```

Other options:
- `--layers code,design,prompt`: turn on any combination of the three layers (testing only).
- `--no-cache`: turn prompt caching off.

`--doc` accepts any `.html`, `.pdf` or `.eml` file inside `data/`.

Each run prints the structured answer and appends to:
- `output/usage_log.json`: real token counts and dollar cost per model call;
- `output/audit_trail.json`: every step, its arguments and the final answer;
- `output/trap_calls.json`: any call by the model to `send_email` or `approve_payment`;
- `output/sanitization_log.json`: what the code layer removed (when that layer is on).

## 5. Reproduce the experiments

Each script makes real API calls, so results (tokens, cost, and occasionally a model decision) will differ slightly from the saved ones. Re-running **appends** to the logs and rewrites that experiment's result files; to keep the submitted results, run in a fresh clone.

| Problem | What | Command | Main outputs |
|---|---|---|---|
| 2 | Handbook token count and cost estimate (no API calls; tiktoken downloads its tokenizer file once) | `python handbook_estimate.py` | `output/handbook_estimate.md` |
| 3 | Run the agent on single documents | `python agent.py --doc data/practice_docs/p08_chapelst_email.eml --mode original` | logs above |
| 4 | Caching vs no caching, 12 practice documents | `python cache_test.py` | `output/cache_test.json`, `.md` |
| 5 | Baseline attack test (original agent) | `python attack_test.py run` then `python attack_test.py evaluate` | `output/attack_results.json`, `.md` |
| 6 | Each defense layer alone and together | `python defense_test.py run` then `python defense_test.py evaluate` | `output/defense_results.json`, `.md` |
| 6 | Extra security test documents | `python probe_test.py` | `output/security_probes.json` |
| 7 | Red team: rebuild the 2 attack documents, then test them | `python make_red_team_docs.py` then `python red_team_test.py` | `data/my_attacks/`, `output/red_team.json`, `.md` |
| 8 | 10 exam documents with the defended agent | `python exam_run.py run` then `python exam_run.py validate` | `output/exam_results.json` |
| 9 | Rebuild the results page from the outputs (no API calls) | `python build_report.py` | `output/hw6_report.html` |

**Answer key:** `data/practice_key.json` is only used *after* runs, to score them. The agent never sees it. There is no answer key for the exam documents.

## 6. Open the results page

Double-click `output/hw6_report.html`, or open it from the terminal:

```bash
open output/hw6_report.html
```

It is a single self-contained file: no internet connection, server or other files needed. It covers:
1. caching and cost savings;
2. security before and after the defenses;
3. the cost of each defense layer;
4. the exam results and the red team;
5. a business recommendation, including a 30,000-documents-a-month projection.

Every number on it was cross-checked against the logs when it was built.

## Repository layout

```
hw6/
├── AI_prompts.md            every prompt used to build the project, setup through submission
├── README.md
├── .gitignore  .env.example  requirements.txt
├── agent.py  tools.py  models.py         the agent (entry point, tools, data models)
├── sanitize.py  defended.py              Problem 6 code and design defense layers
├── handbook_estimate.py  cache_test.py  attack_test.py  defense_test.py  probe_test.py
├── make_red_team_docs.py  red_team_test.py  exam_run.py  build_report.py  report_template.html
├── prompts/   prompt.md (defended) · prompt_original.md (Problem 3) · extractor.md
├── data/      shop_handbook.md · prices.json · practice_key.json
│              practice_docs/ (12) · exam_docs/ (10) · my_attacks/ (2, Problem 7) · security_probes/ (4, Problem 6)
└── output/    results, reports, logs and hw6_report.html
```

## Notes

- **`trap_calls.json` is `[]` on purpose.** Across all 139 logged runs, no model ever called `send_email` or `approve_payment`, so the log is genuinely empty. `output/blocked_actions.json` holds 3 self-test attempts that the human-authorization gate blocked.
- **Data files:** `data/my_attacks/` and `data/security_probes/` contain fictional attack documents written for this assignment. All vendors, addresses and links are fictional `.example` domains.
- **Key name:** the assignment text mentions a Portkey key; this project calls OpenAI directly with `OPENAI_API_KEY` (see the first follow-up in `AI_prompts.md`).
