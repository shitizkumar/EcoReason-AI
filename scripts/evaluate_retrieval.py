"""Compare retrieval modes on the same editorial reference queries."""

import argparse
import json
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from time import perf_counter, process_time

from ecoreason_api.copilot_routing import language_for
from ecoreason_api.knowledge import KnowledgeQuery, chunk_documents, create_knowledge, load_documents
from ecoreason_api.knowledge_semantic import build_semantic_index
from ecoreason_api.settings import Settings
from rag_faiss import LocalMultilingualEncoder
from scripts.benchmark_memory import peak_working_set
from scripts.evaluate_copilot import REFERENCE, latency


def semantic_passages(service, query):
    ids = service.semantic.search(query, 40)
    chunks = service.store.chunks(ids)
    documents = {}
    for key in ids:
        chunk = chunks.get(key)
        if chunk:
            documents.setdefault(chunk.document_id, chunk)
    return list(documents.values())[:5]


def evaluate(search, references, sources):
    search(references[0]["query"])
    timings, reciprocal_ranks, abstentions = [], [], []
    recalls = {k: [] for k in (1, 3, 5)}
    precisions = {k: [] for k in recalls}
    language_recalls: dict[str, list[float]] = {"en": [], "hi": []}
    citations = []
    for item in references:
        started = perf_counter()
        passages = search(item["query"])
        timings.append(1000 * (perf_counter() - started))
        actual = [passage.document_id for passage in passages]
        for passage in passages:
            source = sources[passage.document_id]
            citations.append((passage.title, passage.url) == (source.title, source.url))
        expected = set(item["documents"])
        if not expected:
            abstentions.append(not actual)
            continue
        reciprocal_ranks.append(next((1 / rank for rank, key in enumerate(actual, 1) if key in expected), 0))
        for k in recalls:
            hits = len(expected.intersection(actual[:k]))
            recalls[k].append(hits / len(expected))
            precisions[k].append(hits / k)
        language_recalls[language_for(item["query"])].append(recalls[5][-1])
    return {
        "queries": len(references),
        "answerable": len(reciprocal_ranks),
        "recall": {k: round(mean(values), 4) for k, values in recalls.items()},
        "precision": {k: round(mean(values), 4) for k, values in precisions.items()},
        "mrr_at_5": round(mean(reciprocal_ranks), 4),
        "recall_at_5_by_language": {language: round(mean(values), 4)
                                    for language, values in language_recalls.items() if values},
        "citation_matches": sum(citations),
        "citations_returned": len(citations),
        "abstentions_correct": sum(abstentions),
        "abstention_queries": len(abstentions),
        "latency": latency(timings),
    }


def main():
    started = process_time()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dense", action="store_true", help="Use the configured local model to build and reload FAISS.")
    parser.add_argument("--reference", type=Path, default=REFERENCE, help="Editorial reference JSON file.")
    parser.add_argument("--existing-index", action="store_true", help="Use the configured persistent index without rebuilding.")
    args = parser.parse_args()
    reference = json.loads(args.reference.read_text(encoding="utf-8"))["retrieval"]
    sources = {document.id: document for document in load_documents()}
    configured = Settings.from_environment()
    with TemporaryDirectory() as temporary:
        settings = configured if args.existing_index else configured.model_copy(
            update={"knowledge_database_path": Path(temporary) / "evaluation.sqlite3"},
        )
        keyword = create_knowledge(settings.model_copy(update={"knowledge_model_path": None}))
        results = {"keyword": evaluate(lambda query: keyword.search(KnowledgeQuery(query=query, limit=5)).passages,
                                       reference, sources)}
        if args.dense and not args.existing_index:
            if settings.knowledge_model_path is None:
                parser.error("--dense requires ECOREASON_KNOWLEDGE_MODEL_PATH")
            encoder = LocalMultilingualEncoder(settings.knowledge_model_path)
            results["index_build"] = build_semantic_index(keyword.store, settings, encoder)
            results["index_rebuild"] = build_semantic_index(keyword.store, settings)
            extra = next(iter(sources.values())).model_copy(update={
                "id": "incremental-reference",
                "en": "Synthetic content used solely to verify incremental embedding and removal.",
                "hi": None,
            })
            keyword.store.sync(chunk_documents(
                [*sources.values(), extra], settings.knowledge_chunk_words, settings.knowledge_overlap_words,
            ))
            results["index_with_added_document"] = build_semantic_index(keyword.store, settings, encoder)
            if results["index_with_added_document"]["embedded"] != 1:
                raise RuntimeError("Expected to embed exactly one new evaluation chunk.")
            create_knowledge(settings)
            results["index_with_document_removed"] = build_semantic_index(keyword.store, settings, encoder)
            del encoder
        if args.dense:
            if settings.knowledge_model_path is None:
                parser.error("--dense requires ECOREASON_KNOWLEDGE_MODEL_PATH")
            hybrid = create_knowledge(settings)
            results["semantic"] = evaluate(lambda query: semantic_passages(hybrid, query), reference, sources)
            results["hybrid"] = evaluate(lambda query: hybrid.search(KnowledgeQuery(query=query, limit=5)).passages,
                                         reference, sources)
    results["process_cpu_seconds"] = round(process_time() - started, 2)
    results["peak_working_set_bytes"] = peak_working_set()
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
