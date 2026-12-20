#!/usr/bin/env python3
"""Day 1: sort synthetic wealth documents into six types with Claude.

    python classify.py tokens                      how big the cached instructions are
    python classify.py one data/docs/doc_001.txt   one document, using messages.parse()
    python classify.py sync                        every document, one request at a time, with caching
    python classify.py sync --no-cache             the same run without caching, to compare costs
    python classify.py batch                       every document in one Message Batch (50% off)
    python classify.py batch --resume msgbatch_... collect a batch you started earlier

Add --model claude-sonnet-5-5 to any command to compare models, and --limit 5 to try a
few documents first. Set ANTHROPIC_API_KEY before you run it. Results are saved to
results/*.jsonl; score them with evaluate.py.

Three techniques, one place each:
  - Structured outputs: OUTPUT_CONFIG makes Claude answer in our exact JSON shape.
  - Prompt caching: system_blocks() marks the shared instructions as a cache breakpoint.
  - Batches: cmd_batch() sends every request at once and collects the results later.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Literal
from dotenv import load_dotenv

import anthropic
from pydantic import BaseModel, Field, ValidationError

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
DOCS_DIR = ROOT / "data" / "docs"
RESULTS_DIR = ROOT / "results"
INSTRUCTIONS = (ROOT / "prompts" / "instructions.md").read_text(encoding="utf-8")

DEFAULT_MODEL = "claude-haiku-5-5"  # cheapest current model; try claude-sonnet-5-5 to compare
MAX_TOKENS = 300  # the answer is about 40 to 80 tokens; leave room so it is never cut off


# ---------------------------------------------------------------------------
# 1. Structured outputs: the exact shape every answer must have
# ---------------------------------------------------------------------------
class DocType(str, Enum):
    statement = "statement"
    tax_slip = "tax_slip"
    trade_confirm = "trade_confirm"
    kyc_form = "kyc_form"
    beneficiary_form = "beneficiary_form"
    other = "other"

    @classmethod
    def _missing_(cls, value):
        # Structured outputs don't guarantee the capitalization of enum values,
        # so accept "Tax_Slip" as tax_slip.
        if isinstance(value, str):
            for member in cls:
                if member.value == value.strip().lower():
                    return member
        return None


class Classification(BaseModel):
    """What Claude must return for every document."""

    doc_type: DocType = Field(description="The single type that matches the document's main purpose.")
    confidence: Literal["high", "medium", "low"] = Field(description="How sure you are, using the rules in the instructions.")
    evidence: str = Field(
        description="Shortest exact quote from the document, under 20 words, that supports the type. "
        "No account numbers, plan numbers, SINs, dates of birth or addresses."
    )


# transform_schema() turns the Pydantic model into the JSON Schema subset the API accepts:
# it sets additionalProperties to false and moves unsupported limits into descriptions.
OUTPUT_CONFIG = {"format": {"type": "json_schema", "schema": anthropic.transform_schema(Classification)}}


# ---------------------------------------------------------------------------
# 2. Prompt caching: cache the shared instructions, never the document
# ---------------------------------------------------------------------------
def system_blocks(cache: bool = True, ttl: str = "5m") -> list[dict]:
    """The instructions as one system block, marked as a cache breakpoint.

    Claude caches the prompt up to and including the block that carries cache_control.
    The document comes after it, in the user message, so it is never cached: it is different
    in every request and would only add cache-write charges. The first request writes the
    cache; later requests within the time-to-live read it at a fraction of the input price
    (a tenth on Haiku 5.5).
    """
    block: dict = {"type": "text", "text": INSTRUCTIONS}
    if cache:
        block["cache_control"] = {"type": "ephemeral", "ttl": ttl}
    return [block]


def user_message(doc_text: str) -> list[dict]:
    return [{"role": "user", "content": f"<document>\n{doc_text}\n</document>"}]


def build_params(doc_text: str, *, model: str, cache: bool = True, ttl: str = "5m") -> dict:
    """One Messages API request. Sent as-is for sync calls, and as `params` inside a batch."""
    return {
        "model": model,
        "max_tokens": MAX_TOKENS,
        "system": system_blocks(cache, ttl),
        "messages": user_message(doc_text),
        "output_config": OUTPUT_CONFIG,
    }


# ---------------------------------------------------------------------------
# Reading answers and usage
# ---------------------------------------------------------------------------
def parse_answer(message) -> tuple[Classification | None, str | None]:
    """Turn a Message into a Classification, or say why we couldn't."""
    if message.stop_reason == "refusal":
        return None, "refusal"
    if message.stop_reason == "max_tokens":
        return None, "max_tokens (raise MAX_TOKENS)"
    text = "".join(block.text for block in message.content if block.type == "text")
    try:
        return Classification.model_validate_json(text), None
    except ValidationError as exc:
        return None, f"invalid output: {exc.errors()[0]['msg']}"


def usage_record(usage) -> dict:
    """The token counts that decide the bill, split the way the price list splits them."""
    created = usage.cache_creation
    return {
        "input_tokens": usage.input_tokens,  # tokens after the cache breakpoint: the document
        "output_tokens": usage.output_tokens,
        "cache_read_input_tokens": usage.cache_read_input_tokens or 0,  # instructions served from cache
        "cache_write_5m_tokens": created.ephemeral_5m_input_tokens if created else (usage.cache_creation_input_tokens or 0),
        "cache_write_1h_tokens": created.ephemeral_1h_input_tokens if created else 0,
    }


def make_record(doc_id: str, message, mode: str) -> dict:
    answer, error = parse_answer(message)
    return {
        "doc_id": doc_id,
        "mode": mode,
        "predicted": answer.doc_type.value if answer else None,
        "confidence": answer.confidence if answer else None,
        "evidence": answer.evidence if answer else None,
        "error": error,
        "stop_reason": message.stop_reason,
        "usage": usage_record(message.usage),
    }


def load_docs(limit: int | None = None) -> list[tuple[str, str]]:
    paths = sorted(DOCS_DIR.glob("doc_*.txt"))
    if not paths:
        sys.exit("No documents found. Run: python make_docs.py")
    if limit:
        paths = paths[:limit]
    return [(p.stem, p.read_text(encoding="utf-8")) for p in paths]


def prefix_tokens(client: anthropic.Anthropic, model: str) -> int | None:
    """Tokens in the cacheable part of the prompt, counted with a one-character document.

    The count includes the format instructions the API adds for structured outputs,
    so treat it as a close estimate of what gets cached.
    """
    try:
        return client.messages.count_tokens(
            model=model, system=system_blocks(cache=False), messages=user_message("."), output_config=OUTPUT_CONFIG
        ).input_tokens
    except anthropic.APIError as exc:
        print(f"(Couldn't count tokens: {exc.__class__.__name__})")
        return None


def run_meta(mode: str, model: str, cache: bool, ttl: str | None, prefix: int | None, **extra) -> dict:
    return {"_meta": {
        "mode": mode, "model": model, "cache": cache, "ttl": ttl, "prefix_tokens": prefix,
        "started": datetime.now(timezone.utc).isoformat(timespec="seconds"), **extra,
    }}


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------
def cmd_tokens(client: anthropic.Anthropic, args: argparse.Namespace) -> None:
    n = prefix_tokens(client, args.model)
    if n is not None:
        print(f"Cacheable prefix on {args.model}: about {n:,} tokens.")
        print("Haiku 5.5, Sonnet 5.5 and Opus 5.5 only cache prefixes of at least 512 tokens.")
        print("A shorter prefix is silently not cached: no error, just no savings.")


def cmd_one(client: anthropic.Anthropic, args: argparse.Namespace) -> None:
    """parse() is the convenient way for single calls: it sends the schema and validates the answer."""
    params = build_params(Path(args.path).read_text(encoding="utf-8"), model=args.model)
    params.pop("output_config")  # parse() builds it from the Pydantic model instead
    response = client.messages.parse(output_format=Classification, **params)
    if response.parsed_output is None:
        print(f"No answer. stop_reason: {response.stop_reason}")
    else:
        print(response.parsed_output.model_dump_json(indent=2))
    print("usage:", json.dumps(usage_record(response.usage)))


def cmd_sync(client: anthropic.Anthropic, args: argparse.Namespace) -> Path:
    docs = load_docs(args.limit)
    cache = not args.no_cache
    out = Path(args.out) if args.out else RESULTS_DIR / ("sync.jsonl" if cache else "sync_nocache.jsonl")
    out.parent.mkdir(parents=True, exist_ok=True)
    print(f"Classifying {len(docs)} documents with {args.model}, caching {'on' if cache else 'off'}.\n")
    with out.open("w", encoding="utf-8") as f:
        f.write(json.dumps(run_meta("sync", args.model, cache, "5m" if cache else None, prefix_tokens(client, args.model))) + "\n")
        for n, (doc_id, text) in enumerate(docs, start=1):
            try:
                message = client.messages.create(**build_params(text, model=args.model, cache=cache))
                record = make_record(doc_id, message, "sync")
            except anthropic.APIError as exc:  # the SDK already retried; note it and move on
                record = {"doc_id": doc_id, "mode": "sync", "predicted": None, "error": f"api error: {exc.__class__.__name__}", "usage": None}
            f.write(json.dumps(record) + "\n")
            u = record["usage"] or {}
            print(
                f"[{n:>2}/{len(docs)}] {doc_id}  {record['predicted'] or record['error']:<18}"
                f"cache write {u.get('cache_write_5m_tokens', 0):>5}   cache read {u.get('cache_read_input_tokens', 0):>5}   "
                f"document {u.get('input_tokens', 0):>4}   output {u.get('output_tokens', 0):>3}"
            )
    print(f"\nSaved {out}\nNext: python evaluate.py {out}")
    return out


def cmd_batch(client: anthropic.Anthropic, args: argparse.Namespace) -> Path:
    out = Path(args.out) if args.out else RESULTS_DIR / "batch.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    if args.resume:
        batch_id = args.resume
    else:
        docs = load_docs(args.limit)
        # custom_id must match ^[a-zA-Z0-9_-]{1,64}$ and is how you match results to documents:
        # results don't come back in the order you sent them.
        # The 1-hour cache: a batch can take longer than 5 minutes, so a 5-minute cache would
        # often expire before later requests run. Cache hits inside a batch are best-effort.
        requests = [
            {"custom_id": doc_id, "params": build_params(text, model=args.model, cache=True, ttl="1h")}
            for doc_id, text in docs
        ]
        batch = client.messages.batches.create(requests=requests)
        batch_id = batch.id
        (out.parent / "last_batch_id.txt").write_text(batch_id + "\n", encoding="utf-8")
        print(f"Created {batch_id} with {len(requests)} requests.")
        print(f"Most batches finish within an hour. If you stop this script, collect it later with:\n"
              f"  python classify.py batch --resume {batch_id}\n")

    while True:
        batch = client.messages.batches.retrieve(batch_id)
        counts = batch.request_counts
        print(f"{time.strftime('%H:%M:%S')}  {batch.processing_status}: {counts.succeeded} succeeded, "
              f"{counts.errored} errored, {counts.processing} still processing")
        if batch.processing_status == "ended":
            break
        time.sleep(args.poll)

    with out.open("w", encoding="utf-8") as f:
        f.write(json.dumps(run_meta("batch", args.model, True, "1h", prefix_tokens(client, args.model), batch_id=batch_id)) + "\n")
        for item in client.messages.batches.results(batch_id):
            result = item.result
            if result.type == "succeeded":
                record = make_record(item.custom_id, result.message, "batch")
            else:  # errored, canceled or expired: you aren't billed for these
                detail = f"errored: {result.error.error.type}" if result.type == "errored" else result.type
                record = {"doc_id": item.custom_id, "mode": "batch", "predicted": None, "error": detail, "usage": None}
            f.write(json.dumps(record) + "\n")
    print(f"\nSaved {out}\nNext: python evaluate.py {out}")
    return out


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    common = argparse.ArgumentParser(add_help=False)  # options every command accepts
    common.add_argument("--model", default=DEFAULT_MODEL, help=f"model ID (default {DEFAULT_MODEL})")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("tokens", parents=[common], help="count the tokens in the cacheable instructions")
    one = sub.add_parser("one", parents=[common], help="classify one document")
    one.add_argument("path")
    sync = sub.add_parser("sync", parents=[common], help="classify every document, one request at a time")
    sync.add_argument("--no-cache", action="store_true", help="turn prompt caching off")
    sync.add_argument("--limit", type=int, help="only the first N documents")
    sync.add_argument("--out", help="results file (default results/sync.jsonl)")
    batch = sub.add_parser("batch", parents=[common], help="classify every document in one Message Batch")
    batch.add_argument("--resume", metavar="BATCH_ID", help="collect a batch created earlier")
    batch.add_argument("--limit", type=int, help="only the first N documents")
    batch.add_argument("--out", help="results file (default results/batch.jsonl)")
    batch.add_argument("--poll", type=int, default=30, help="seconds between status checks (default 30)")
    args = parser.parse_args(argv)

    client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from the environment
    {"tokens": cmd_tokens, "one": cmd_one, "sync": cmd_sync, "batch": cmd_batch}[args.command](client, args)


if __name__ == "__main__":
    main()
