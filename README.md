# Wealth Document Classifier

Classifies wealth-management documents into six types using the Claude API: **statement, tax slip, trade confirmation, KYC form, beneficiary form, other**. Built to show how to run LLM classification in production: guaranteed output shape, low cost, and measured accuracy.

**All data is synthetic**: invented firms and securities, fake people, masked numbers. No real client data is used or should ever be added.

## Why this exists

Document intake is a real bottleneck in wealth management. Every statement, tax slip and form has to be identified before it can be filed, checked or routed. This project tests one answer to that problem and measures what it costs.

## What it demonstrates

| Technique | What it does here |
|---|---|
| **Structured outputs** | Every answer is valid JSON in a fixed schema: `doc_type`, `confidence`, `evidence`. Nothing downstream has to parse free text. |
| **Prompt caching** | The 3,281-token instructions are written to the cache once, then read at about 10% of the normal input price on every document. |
| **Message Batches** | The whole set runs as one batch at half price, for work that doesn't need an instant answer. |
| **Evaluation** | Accuracy, precision and recall per type, a confusion table, every miss with the model's evidence, and cost per 1,000 documents. |

## Results

Run on Claude Haiku 5.5. The numbers below come from the first 10 of the 36 documents and are a smoke test, not a benchmark.

| Measure | Result |
|---|---|
| Accuracy | 100% (10/10), including 3 deliberately tricky documents |
| Confidence | All 10 answers were "high" and all were correct |
| Tokens per document | 3,281 cached instructions, about 416 document, about 49 output |
| Batch turnaround | 10 requests finished in about 6 minutes |

**Cost per 1,000 documents**

| Setup | Cost | Saving |
|---|---|---|
| No caching, no batch | $0.39 | 0% |
| Prompt caching | $0.10 | 75% |
| Batch API | $0.20 | 50% |
| Batch and caching | $0.05 | 87% |

Cost figures are estimates from measured token counts at December 2026 list prices. They assume a warm cache, and cache hits inside a batch are best-effort, so the last row is a best case.

## How it works

1. `make_docs.py` generates labelled synthetic documents.
2. `classify.py` sends each document to Claude with the cached instructions in `prompts/instructions.md`, and a schema that forces the answer into the three fields.
3. `evaluate.py` compares the answers with the true labels and reports accuracy and cost.

## Project layout

| File | Purpose |
|---|---|
| `make_docs.py` | Generates 36 labelled synthetic documents, 6 per type, including tricky cases |
| `prompts/instructions.md` | Definitions, decision rules and examples (the cached part) |
| `classify.py` | Classifies one document, all documents in sequence, or all documents as a batch |
| `evaluate.py` | Scores a run and prints accuracy, confusion table, misses and cost per 1,000 documents |
| `tests/test_offline.py` | Offline tests against a fake API, so they need no key and cost nothing |

## Run it

You need Python 3.10 or later and an Anthropic API key. Set a spending limit in the Claude Console before you start.

```bash
git clone https://github.com/ishanvarmamba/Wealth-Document-Classifier.git
cd Wealth-Document-Classifier
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Create a file named `.env` in the project folder (it is git-ignored) containing:

```
ANTHROPIC_API_KEY=your-key-here
```

Then:

```bash
python make_docs.py                              # make the documents and labels
python classify.py tokens                        # check the instructions are long enough to cache
python classify.py one data/docs/doc_001.txt     # classify one document
python classify.py sync                          # classify all, with caching
python evaluate.py results/sync.jsonl            # score the run
python classify.py batch                         # run all as one batch
python evaluate.py results/batch.jsonl           # score the batch
pytest -q                                        # offline tests, no key needed
```

Useful options: `--limit 5` to try a few documents, `--model claude-sonnet-5-5` to compare models, and `sync --no-cache` to measure the cost without caching. If you stop a batch, collect it later with `python classify.py batch --resume <batch id>`.

A full run of 36 documents on Haiku 5.5 costs roughly a cent.

## Design notes

- **Structured outputs.** The request sets `output_config` with a JSON schema built from a Pydantic model. The script checks `stop_reason`, because a refusal or a cut-off can leave output that doesn't match. Enum values can come back in a different case, so the parser accepts any capitalization.
- **Caching.** The cache breakpoint sits on the instructions, and the document comes after it, because text that changes on every request should not be cached. Haiku 5.5 only caches prefixes of at least 512 tokens, and a shorter prefix fails silently, so the `tokens` command checks it. Any change to the instructions or the schema starts a new cache, and each model keeps its own.
- **Batches.** Every request has a `custom_id`, because results come back in any order. The script uses the 1-hour cache, since a batch can outlast a 5-minute one.

## Limitations

- Synthetic data only. Real documents have scan noise, odd layouts and edge cases that these do not.
- The test set is small, and perfect accuracy on easy documents proves little. The next steps are more documents, harder cases such as T4A slips, transfer forms and OCR errors, and a check that "high" confidence stays honest as the data gets harder.
- Test documents must not be copied into the prompt's examples, or the score stops meaning anything.

## Docs used

- [Structured outputs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs)
- [Prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching)
- [Batch processing](https://platform.claude.com/docs/en/build-with-claude/batch-processing)
- [Pricing](https://platform.claude.com/docs/en/about-claude/pricing)
