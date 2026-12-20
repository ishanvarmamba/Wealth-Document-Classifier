#!/usr/bin/env python3
"""Score a results file against the right answers, and work out cost per 1,000 documents.

    python evaluate.py results/sync.jsonl
    python evaluate.py results/batch.jsonl

Prints accuracy, a table for each document type, a confusion table, every miss with
Claude's evidence, and cost per 1,000 documents for four setups (with and without
caching and batching). Saves the same report as Markdown next to the results file,
ready to paste into your README.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LABELS_FILE = ROOT / "data" / "labels.csv"
TYPES = ["statement", "tax_slip", "trade_confirm", "kyc_form", "beneficiary_form", "other"]

# US dollars per million tokens at standard rates, for prompts up to 100,000 tokens.
# From https://platform.claude.com/docs/en/about-claude/pricing on December 18, 2026.
# Prices change: check that page before you quote a number.
PRICES = {
    "claude-haiku-5-5": {"input": 0.10, "write_5m": 0.125, "write_1h": 0.20, "read": 0.01, "output": 0.50},
    "claude-sonnet-5-5": {"input": 2.00, "write_5m": 2.50, "write_1h": 4.00, "read": 0.10, "output": 10.00},
    "claude-opus-5-5": {"input": 4.00, "write_5m": 5.00, "write_1h": 8.00, "read": 0.20, "output": 20.00},
}
BATCH_MULTIPLIER = 0.5  # the Batch API charges half price, and the discount stacks with caching


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------
def load_labels(path: Path = LABELS_FILE) -> dict[str, dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return {row["doc_id"]: row for row in csv.DictReader(f)}


def load_results(path: Path) -> tuple[dict, list[dict]]:
    meta, records = {}, []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            item = json.loads(line)
            if "_meta" in item:
                meta = item["_meta"]
            else:
                records.append(item)
    return meta, records


# ---------------------------------------------------------------------------
# Accuracy
# ---------------------------------------------------------------------------
def score(labels: dict[str, dict], records: list[dict]) -> dict:
    rows = [(r, labels[r["doc_id"]]) for r in records if r["doc_id"] in labels]
    pairs = [(label["doc_type"], r.get("predicted") or "error") for r, label in rows]
    per_type = {}
    for t in TYPES:
        tp = sum(a == t and p == t for a, p in pairs)
        fp = sum(a != t and p == t for a, p in pairs)
        fn = sum(a == t and p != t for a, p in pairs)
        per_type[t] = {
            "count": tp + fn,
            "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / (tp + fn) if tp + fn else None,
        }

    def accuracy_where(keep) -> tuple[int, int]:
        chosen = [(r, label) for r, label in rows if keep(r, label)]
        return sum(r.get("predicted") == label["doc_type"] for r, label in chosen), len(chosen)

    return {
        "total": len(pairs),
        "correct": sum(a == p for a, p in pairs),
        "per_type": per_type,
        "confusion": Counter(pairs),
        "standard": accuracy_where(lambda r, label: label.get("tricky") != "yes"),
        "tricky": accuracy_where(lambda r, label: label.get("tricky") == "yes"),
        "by_confidence": {c: accuracy_where(lambda r, label, c=c: r.get("confidence") == c) for c in ("high", "medium", "low")},
        "misses": [(r, label) for r, label in rows if r.get("predicted") != label["doc_type"]],
    }


# ---------------------------------------------------------------------------
# Cost
# ---------------------------------------------------------------------------
def request_cost(usage: dict, price: dict, batch: bool = False) -> float:
    """Dollars for one request, from its usage numbers."""
    dollars = (
        usage["input_tokens"] * price["input"]
        + usage.get("cache_write_5m_tokens", 0) * price["write_5m"]
        + usage.get("cache_write_1h_tokens", 0) * price["write_1h"]
        + usage.get("cache_read_input_tokens", 0) * price["read"]
        + usage["output_tokens"] * price["output"]
    ) / 1_000_000
    return dollars * (BATCH_MULTIPLIER if batch else 1)


def token_profile(records: list[dict], meta: dict) -> tuple[float, float, float]:
    """Average tokens per document: (cacheable instructions, document part, output)."""
    usages = [r["usage"] for r in records if r.get("usage")]
    cached = [u["cache_read_input_tokens"] + u["cache_write_5m_tokens"] + u["cache_write_1h_tokens"] for u in usages]
    prefix = max(cached) if any(cached) else (meta.get("prefix_tokens") or 0)
    total_input = sum(u["input_tokens"] + c for u, c in zip(usages, cached)) / len(usages)
    output = sum(u["output_tokens"] for u in usages) / len(usages)
    return prefix, max(total_input - prefix, 0.0), output


def scenarios(prefix: float, doc: float, out: float, price: dict) -> dict[str, float]:
    """Cost of one document in four setups, once the cache is warm.

    The cache write happens once per time-to-live window, so across thousands of
    documents it rounds to nothing and is left out here.
    """
    plain = (prefix + doc) * price["input"] + out * price["output"]
    cached = prefix * price["read"] + doc * price["input"] + out * price["output"]
    return {
        "No caching, no batch": plain / 1e6,
        "Caching (5-minute), no batch": cached / 1e6,
        "Batch, no caching": plain * BATCH_MULTIPLIER / 1e6,
        "Batch and caching (1-hour)": cached * BATCH_MULTIPLIER / 1e6,
    }


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------
def pct(n: int, d: int) -> str:
    return f"{100 * n / d:.0f}% ({n}/{d})" if d else "n/a"


def fmt(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.2f}"


def build_report(path: Path, labels: dict, meta: dict, records: list[dict]) -> str:
    s = score(labels, records)
    model = meta.get("model", "claude-haiku-5-5")
    mode = meta.get("mode", "sync")
    price = PRICES.get(model)
    lines = [
        f"# Results: {path.name}",
        "",
        f"Model: {model} · mode: {mode} · caching: {meta.get('cache')} ({meta.get('ttl') or 'none'})",
        "",
        f"**Accuracy: {pct(s['correct'], s['total'])}**. Standard documents: {pct(*s['standard'])}. "
        f"Tricky documents: {pct(*s['tricky'])}.",
        "",
        "## By document type",
        "",
        "| Type | Documents | Precision | Recall |",
        "|---|---|---|---|",
        *[f"| {t} | {v['count']} | {fmt(v['precision'])} | {fmt(v['recall'])} |" for t, v in s["per_type"].items()],
        "",
        "Precision: of the documents Claude called this type, the share that really were. "
        "Recall: of the documents that really were this type, the share Claude found.",
        "",
        "## Is Claude's confidence honest?",
        "",
        "| Confidence | Accuracy |",
        "|---|---|",
        *[f"| {c} | {pct(*v)} |" for c, v in s["by_confidence"].items()],
        "",
        "## Confusion table (rows: right answer, columns: Claude's answer)",
        "",
        "| | " + " | ".join(TYPES + ["error"]) + " |",
        "|---" * (len(TYPES) + 2) + "|",
    ]
    for actual in TYPES:
        lines.append(f"| **{actual}** | " + " | ".join(str(s["confusion"].get((actual, p), "")) for p in TYPES + ["error"]) + " |")

    lines += ["", "## Misses", ""]
    if s["misses"]:
        lines += ["| Document | Right answer | Claude said | Confidence | Evidence | Variant |", "|---|---|---|---|---|---|"]
        for r, label in s["misses"]:
            said = r.get("predicted") or f"error: {r.get('error')}"
            evidence = (r.get("evidence") or "").replace("|", "/")
            lines.append(f"| {r['doc_id']} | {label['doc_type']} | {said} | {r.get('confidence') or ''} | {evidence} | {label.get('variant', '')} |")
    else:
        lines.append("None. Add harder documents before you trust this number.")

    lines += ["", "## Cost", ""]
    usable = [r for r in records if r.get("usage")]
    if price and usable:
        actual = sum(request_cost(r["usage"], price, batch=(mode == "batch")) for r in usable)
        prefix, doc, out = token_profile(records, meta)
        lines += [
            f"This run: ${actual:.4f} for {len(usable)} documents.",
            f"Average tokens per document: {prefix:,.0f} cacheable instructions, {doc:,.0f} document, {out:,.0f} output.",
            "",
            "| Setup | Per 1,000 documents | Per 1,000,000 documents | Saving |",
            "|---|---|---|---|",
        ]
        costs = scenarios(prefix, doc, out, price)
        base = costs["No caching, no batch"]
        for name, per_doc in costs.items():
            lines.append(f"| {name} | ${per_doc * 1_000:,.4f} | ${per_doc * 1_000_000:,.2f} | {100 * (1 - per_doc / base):.0f}% |")
        lines += [
            "",
            "Figures assume a warm cache. Cache hits inside a batch are best-effort, so the last row is a best case: "
            "check cache_read_input_tokens in your batch results to see how many requests really hit it.",
        ]
    elif not price:
        lines.append(f"No prices for {model}. Add them to PRICES in evaluate.py.")
    else:
        lines.append("No usage data in this file.")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("results", type=Path, help="a results file from classify.py")
    parser.add_argument("--labels", type=Path, default=LABELS_FILE)
    args = parser.parse_args()
    meta, records = load_results(args.results)
    report = build_report(args.results, load_labels(args.labels), meta, records)
    print(report)
    out = args.results.with_name(args.results.stem + "_report.md")
    out.write_text(report, encoding="utf-8")
    print(f"Saved {out}")


if __name__ == "__main__":
    main()
