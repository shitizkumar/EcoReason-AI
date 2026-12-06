"""Evaluate the checked-in editorial reference set without calling providers."""

import json
import statistics
import time
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from ecoreason_api.copilot_routing import route_intent
from ecoreason_api.main import create_app
from ecoreason_api.settings import Settings

REFERENCE = Path(__file__).resolve().parent.parent / "knowledge" / "reference_m8.json"


def latency(values: list[float]) -> dict:
    return {"median_ms": round(statistics.median(values), 2),
            "p95_ms": round(statistics.quantiles(values, n=100, method="inclusive")[94], 2)}


def main() -> None:
    reference = json.loads(REFERENCE.read_text(encoding="utf-8"))
    recalls, reciprocal_ranks, abstentions, retrieval_ms, chat_ms = [], [], [], [], []
    routing_correct = 0
    completed_tasks = 0
    tool_statuses: Counter[str] = Counter()
    failures = []
    with TemporaryDirectory() as temporary:
        settings = Settings(
            database_path=Path(temporary) / "farms.sqlite3", knowledge_database_path=None,
            knowledge_model_path=None, copilot_provider="disabled",
        )
        with TestClient(create_app(settings)) as client:
            client.post("/api/v1/knowledge/search", json={"query": "rice blast", "limit": 3}).raise_for_status()
            for item in reference["retrieval"]:
                started = time.perf_counter()
                response = client.post("/api/v1/knowledge/search", json={"query": item["query"], "limit": 3})
                retrieval_ms.append((time.perf_counter() - started) * 1000)
                response.raise_for_status()
                actual = [passage["document_id"] for passage in response.json()["passages"]]
                expected = set(item["documents"])
                if not expected:
                    abstentions.append(not actual)
                    continue
                recalls.append(len(expected.intersection(actual)) / len(expected))
                reciprocal_ranks.append(next((1 / index for index, match in enumerate(actual, 1) if match in expected), 0))
                if not expected.issubset(actual):
                    failures.append({"query": item["query"], "expected_documents": sorted(expected), "retrieved": actual})
            for item in reference["routing"]:
                started = time.perf_counter()
                response = client.post("/api/v1/copilot/chat", json={"message": item["query"]})
                chat_ms.append((time.perf_counter() - started) * 1000)
                response.raise_for_status()
                tools = response.json()["executed_tools"]
                route = tools[0]["tool"]
                tool_statuses.update(tool["status"] for tool in tools)
                completed_tasks += int(any(tool["tool"] == item["tool"] and tool["status"] == "completed"
                                           for tool in tools))
                assert route == (route_intent(item["query"]) or ["knowledge"])[0]
                routing_correct += int(route == item["tool"])
                if route != item["tool"]:
                    failures.append({"query": item["query"], "expected_tool": item["tool"], "selected": route})

    print(json.dumps({
        "mode": "keyword and deterministic routing",
        "answerable_queries": len(recalls),
        "recall_at_3": round(statistics.mean(recalls), 4), "mrr_at_3": round(statistics.mean(reciprocal_ranks), 4),
        "correct_abstentions": sum(abstentions), "abstention_queries": len(abstentions),
        "routing_correct": routing_correct, "routing_queries": len(chat_ms),
        "routing_accuracy": round(routing_correct / len(chat_ms), 4),
        "tasks_completed_by_expected_tool": completed_tasks,
        "tool_statuses": dict(tool_statuses),
        "knowledge_http": latency(retrieval_ms), "chat_http": latency(chat_ms),
        "reference_misses": failures,
    }, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
