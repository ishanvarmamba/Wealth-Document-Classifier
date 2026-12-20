# Day 1: Sort wealth documents with Claude

A classifier that reads synthetic Canadian wealth-management documents and sorts each one into six types: statement, tax slip, trade confirmation, KYC form, beneficiary form, or other. It uses three Claude API features that matter in production:

- **Structured outputs**, so every answer is valid JSON in exactly your shape
- **Prompt caching**, so the long instructions are paid for once, not with every document
- **Message Batches**, so a big job runs at half price

Everything here is synthetic: invented firms and securities, fake people, masked numbers. Never put real client data in this repo.

## What's in the folder

| File | What it does |
|---|---|
| `make_docs.py` | Makes 36 labelled fake documents, 6 per type, including deliberately tricky ones |
| `prompts/instructions.md` | The classifier's instructions: definitions, decision rules and examples. This is the part that gets cached |
| `classify.py` | Runs the classifier on one document, on every document one by one, or as a batch |
| `evaluate.py` | Scores a run: accuracy, precision and recall per type, a confusion table, every miss, and cost per 1,000 documents |
| `tests/test_offline.py` | Checks request shapes, the batch flow and the cost maths against a fake API, so it costs nothing |

## Setup (about 10 minutes)

You need Python 3.10 or later.

```bash
cd day1_classifier
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Create an API key in the [Claude Console](https://platform.claude.com), and set a monthly spend limit on your workspace first. The API has no free tier: buy credits ($5 minimum), or claim the API credits included with a Max, Ultra or Team plan.

```bash
export ANTHROPIC_API_KEY="sk-ant-..."        # Windows PowerShell: $env:ANTHROPIC_API_KEY="sk-ant-..."
```

## Run it, step by step

1. **Make the documents.** `python make_docs.py` writes `data/docs/doc_001.txt` to `doc_036.txt` and the right answers to `data/labels.csv`. Open a few of each type.
2. **Check what gets cached.** `python classify.py tokens` counts the tokens in the instructions. The count must be at least 512, or Haiku 5.5 silently won't cache it.
3. **Classify one document.** `python classify.py one data/docs/doc_001.txt` prints the JSON answer and the token usage.
4. **Classify all of them, with caching.** `python classify.py sync`. Watch the output: the first request writes the cache, and every request after it reads the cache. Then score the run with `python evaluate.py results/sync.jsonl`.
5. **Run the same thing without caching.** `python classify.py sync --no-cache`, then `python evaluate.py results/sync_nocache.jsonl`. Compare the "This run" cost lines.
6. **Run it as a batch.** `python classify.py batch` submits all 36 documents together and checks the status every 30 seconds. Most batches finish within an hour. If you stop the script, collect the results later with `python classify.py batch --resume <batch id>`. Then run `python evaluate.py results/batch.jsonl`.
7. **Run the offline tests.** `pytest -q` needs no API key.

Add `--limit 5` to any run to try a few documents first, and `--model claude-sonnet-5-5` to compare models.

## Done when

- `results/` has a report for each run (`*_report.md`) showing accuracy, the misses, and cost per 1,000 documents for all four setups.
- You can explain each of the three techniques below in two sentences, without notes.

## How the three techniques work

**Structured outputs.** The request includes `output_config={"format": {"type": "json_schema", "schema": ...}}`, and Claude's answer is constrained to that schema. `anthropic.transform_schema()` builds a compatible schema from the Pydantic model, and for single calls `client.messages.parse()` does the work for you and returns `parsed_output`. Still check `stop_reason`, because a refusal or hitting `max_tokens` can leave output that doesn't match. Enum values can also come back in a different case, so `DocType` accepts any capitalization.

**Prompt caching.** `cache_control` on the system block marks the end of the cached prefix. The first request writes the cache, at 1.25 times the input price for a 5-minute cache or twice the price for a 1-hour one. Later requests read it at a tenth of the input price on Haiku 5.5. The document comes after the breakpoint, because caching text that changes on every request only adds write charges. Two things trip people up. Haiku 5.5 only caches prefixes of 512 tokens or more, and a shorter prefix fails silently. And any change to the instructions or the schema starts a new cache.

**Message Batches.** One batch holds up to 100,000 requests or 256 MB and runs at half price. Most batches finish within an hour. Any request not processed within 24 hours expires and isn't billed, and results are kept for 29 days. Every request needs a `custom_id`, because results come back in any order. The script uses the 1-hour cache because a batch can outlast a 5-minute cache. Cache hits inside a batch are best-effort, so check `cache_read_input_tokens` in the results.

## What it costs

A full run of 36 documents on Claude Haiku 5.5 costs about a cent or less, so the whole day should stay well under $1. `evaluate.py` shows the real figure for every run.

## Make it yours (this is where the learning happens)

- Read every miss in the report, along with Claude's evidence. Change one rule in `prompts/instructions.md`, rerun, and write down the score before and after.
- The tricky documents test whether Claude follows rules the instructions spell out. To test how it generalizes, add tricky cases the instructions don't mention, such as a T4A slip, a T2033 transfer form, or a scanned page full of OCR errors.
- Don't copy test documents into the prompt's examples. Your score would go up, but it would no longer mean anything. This is called leakage, and interviewers ask about it.
- Run `--model claude-sonnet-5-5` and compare accuracy against cost per 1,000 documents. Is the better model worth the price for this job?
- Add a seventh type, such as account transfer forms. Update `DocType`, the instructions and `make_docs.py`. Notice that the first run after the change writes a new cache.
- Check whether "high" confidence is honest. If high-confidence answers are sometimes wrong, you can't route documents on confidence yet, which matters on Day 5.

## For your notes and post

Record the problem, your approach, overall and tricky-document accuracy, cost per million documents across the four setups, and one failure you found and fixed.

## Results

Model: Claude Haiku 5.5, 36 synthetic documents across six types.

Accuracy	x% (n/36)
Average tokens per document	3,281 cached instructions, ~416 document, ~49 output

Cost per 1,000 documents

Setup	Cost	Saving
No caching, no batch	$0.39	0%
Prompt caching	$0.10	75%
Batch API	$0.20	50%
Batch + caching	$0.05	87%

Caching serves the 3,281-token instructions at about 10% of the normal input price. Batch halves the price again for work that can wait; a 10-document batch finished in about 6 minutes. Cost figures are estimates from measured token counts at December 2026 list prices. Data is synthetic and the test set is small, so treat accuracy as a smoke test, not a benchmark.


## Docs used

- [Structured outputs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs)
- [Prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching)
- [Batch processing](https://platform.claude.com/docs/en/build-with-claude/batch-processing)
- [Pricing](https://platform.claude.com/docs/en/about-claude/pricing)
