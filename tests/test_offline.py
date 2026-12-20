"""Offline tests: no API key, no network, no cost.

A fake transport stands in for the Claude API, so these tests check what you control:
the shape of every request, how answers and usage are read, the batch flow, and the
scoring and cost maths. Run them with: pytest -q
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import anthropic
import pytest

try:
    import httpx2 as httpx  # the Anthropic SDK 2.x talks HTTP through httpx2
except ImportError:  # older SDKs use httpx
    import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import classify  # noqa: E402
import evaluate  # noqa: E402
import make_docs  # noqa: E402

PREFIX = 2000  # pretend size of the cached instructions, in tokens


def batch_json(status: str, n: int) -> dict:
    ended = status == "ended"
    return {
        "id": "msgbatch_fake",
        "type": "message_batch",
        "processing_status": status,
        "request_counts": {"processing": 0 if ended else n, "succeeded": n if ended else 0, "errored": 0, "canceled": 0, "expired": 0},
        "created_at": "2026-12-18T15:00:00Z",
        "expires_at": "2026-12-19T15:00:00Z",
        "ended_at": "2026-12-18T15:20:00Z" if ended else None,
        "cancel_initiated_at": None,
        "archived_at": None,
        "results_url": "https://api.anthropic.com/v1/messages/batches/msgbatch_fake/results" if ended else None,
    }


class FakeAPI:
    """Answers like the Claude API would, using each document's known label."""

    def __init__(self, labels: dict, texts: dict, wrong: tuple[str, ...] = ()):
        self.label_of = {texts[d]: labels[d]["doc_type"] for d in texts}
        self.wrong = {texts[d] for d in wrong}
        self.requests: list[dict] = []
        self.batch_requests: list[dict] = []
        self.cache_written = False

    def message(self, body: dict) -> dict:
        doc = body["messages"][0]["content"].removeprefix("<document>\n").removesuffix("\n</document>")
        label = self.label_of[doc]
        if doc in self.wrong:
            label = "statement" if label != "statement" else "other"
        cache = body["system"][0].get("cache_control")
        write = bool(cache) and not self.cache_written
        self.cache_written = self.cache_written or bool(cache)
        ttl = (cache or {}).get("ttl", "5m")
        usage = {
            "input_tokens": 300 if cache else 300 + PREFIX,
            "output_tokens": 45,
            "cache_creation_input_tokens": PREFIX if write else 0,
            "cache_read_input_tokens": PREFIX if cache and not write else 0,
            "cache_creation": {
                "ephemeral_5m_input_tokens": PREFIX if write and ttl == "5m" else 0,
                "ephemeral_1h_input_tokens": PREFIX if write and ttl == "1h" else 0,
            },
        }
        answer = {"doc_type": label.title() if label == "kyc_form" else label,  # odd casing, on purpose
                  "confidence": "high", "evidence": "TITLE"}
        return {
            "id": "msg_fake", "type": "message", "role": "assistant", "model": body["model"],
            "content": [{"type": "text", "text": json.dumps(answer)}],
            "stop_reason": "end_turn", "stop_sequence": None, "usage": usage,
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content) if request.content else None
        if path == "/v1/messages/count_tokens":
            return httpx.Response(200, json={"input_tokens": PREFIX + 10})
        if path == "/v1/messages":
            self.requests.append(body)
            return httpx.Response(200, json=self.message(body))
        if path == "/v1/messages/batches":
            self.batch_requests = body["requests"]
            return httpx.Response(200, json=batch_json("in_progress", len(self.batch_requests)))
        if path == "/v1/messages/batches/msgbatch_fake":
            return httpx.Response(200, json=batch_json("ended", len(self.batch_requests)))
        if path == "/v1/messages/batches/msgbatch_fake/results":
            lines = [json.dumps({"custom_id": r["custom_id"], "result": {"type": "succeeded", "message": self.message(r["params"])}})
                     for r in self.batch_requests]
            return httpx.Response(200, content="\n".join(lines).encode())
        return httpx.Response(404, json={"type": "error", "error": {"type": "not_found_error", "message": path}})

    def client(self) -> anthropic.Anthropic:
        transport = httpx.MockTransport(self.handler)
        return anthropic.Anthropic(api_key="test-key", http_client=httpx.Client(transport=transport), max_retries=0)


@pytest.fixture()
def corpus(tmp_path, monkeypatch):
    """A small document set in a temporary folder, with the scripts pointed at it."""
    data = tmp_path / "data"
    make_docs.write_corpus(data, per_type=3, seed=11)
    monkeypatch.setattr(classify, "DOCS_DIR", data / "docs")
    labels = evaluate.load_labels(data / "labels.csv")
    texts = {p.stem: p.read_text(encoding="utf-8") for p in (data / "docs").glob("doc_*.txt")}
    return labels, texts, tmp_path


def test_corpus_has_every_type_and_tricky_cases(corpus):
    labels, texts, _ = corpus
    assert sorted({row["doc_type"] for row in labels.values()}) == sorted(make_docs.DOC_TYPES)
    assert any(row["tricky"] == "yes" for row in labels.values())
    assert set(labels) == set(texts)
    assert not any(re.search(r"\b\d{3} \d{3} \d{3}\b", t) for t in texts.values()), "an unmasked SIN-like number slipped in"


def test_request_shape():
    params = classify.build_params("hello", model="claude-haiku-5-5", ttl="1h")
    assert params["system"][0]["cache_control"] == {"type": "ephemeral", "ttl": "1h"}
    assert params["messages"][0]["content"] == "<document>\nhello\n</document>"
    schema = params["output_config"]["format"]["schema"]
    assert params["output_config"]["format"]["type"] == "json_schema"
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == {"doc_type", "confidence", "evidence"}
    assert set(schema["$defs"]["DocType"]["enum"]) == {t.value for t in classify.DocType}
    assert "cache_control" not in classify.build_params("hello", model="m", cache=False)["system"][0]


def test_answers_with_odd_casing_and_refusals():
    def message(text, stop="end_turn"):
        return anthropic.types.Message.model_validate({
            "id": "m", "type": "message", "role": "assistant", "model": "claude-haiku-5-5",
            "content": [{"type": "text", "text": text}], "stop_reason": stop, "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        })

    answer, error = classify.parse_answer(message('{"doc_type": "Tax_Slip", "confidence": "high", "evidence": "T5"}'))
    assert error is None and answer.doc_type is classify.DocType.tax_slip
    assert classify.parse_answer(message("", stop="refusal")) == (None, "refusal")
    assert classify.parse_answer(message('{"doc_type": "invoice"', stop="max_tokens"))[1].startswith("max_tokens")
    assert classify.parse_answer(message('{"doc_type": "invoice", "confidence": "high", "evidence": "x"}'))[1].startswith("invalid output")


def test_sync_run_writes_cache_once_then_reads_it(corpus):
    labels, texts, tmp = corpus
    wrong = sorted(texts)[0]
    fake = FakeAPI(labels, texts, wrong=(wrong,))
    out = classify.cmd_sync(fake.client(), argparse.Namespace(model="claude-haiku-5-5", no_cache=False, limit=None, out=str(tmp / "sync.jsonl")))

    meta, records = evaluate.load_results(out)
    assert meta["prefix_tokens"] == PREFIX + 10 and meta["cache"] is True
    assert all(r["system"][0]["cache_control"] == {"type": "ephemeral", "ttl": "5m"} for r in fake.requests)
    assert records[0]["usage"]["cache_write_5m_tokens"] == PREFIX
    assert all(r["usage"]["cache_read_input_tokens"] == PREFIX for r in records[1:])

    s = evaluate.score(labels, records)
    assert (s["correct"], s["total"]) == (len(texts) - 1, len(texts))
    assert [r["doc_id"] for r, _ in s["misses"]] == [wrong]


def test_batch_run(corpus):
    labels, texts, tmp = corpus
    fake = FakeAPI(labels, texts)
    out = classify.cmd_batch(fake.client(), argparse.Namespace(model="claude-haiku-5-5", resume=None, limit=None, out=str(tmp / "batch.jsonl"), poll=0))

    assert len(fake.batch_requests) == len(texts)
    for r in fake.batch_requests:
        assert re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", r["custom_id"])
        assert r["params"]["system"][0]["cache_control"]["ttl"] == "1h"
    meta, records = evaluate.load_results(out)
    assert meta["batch_id"] == "msgbatch_fake"
    assert evaluate.score(labels, records)["correct"] == len(texts)
    assert "Batch and caching (1-hour)" in evaluate.build_report(out, labels, meta, records)


def test_cost_maths():
    price = evaluate.PRICES["claude-haiku-5-5"]
    million_in = {"input_tokens": 1_000_000, "output_tokens": 0}
    assert evaluate.request_cost(million_in, price) == pytest.approx(0.10)
    assert evaluate.request_cost(million_in, price, batch=True) == pytest.approx(0.05)
    read = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 1_000_000}
    assert evaluate.request_cost(read, price) == pytest.approx(0.01)

    costs = evaluate.scenarios(prefix=2000, doc=300, out=45, price=price)
    assert costs["No caching, no batch"] == pytest.approx((2300 * 0.10 + 45 * 0.50) / 1e6)
    assert costs["Batch and caching (1-hour)"] == pytest.approx((2000 * 0.01 + 300 * 0.10 + 45 * 0.50) / 2e6)
