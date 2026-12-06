from pathlib import Path
import argparse
import json

from rag_faiss import MINILM_MODEL

BASE = Path(__file__).parent
SOURCE_DIR = BASE / "knowledge"
INDEX_DIR = SOURCE_DIR / "index"


def load_documents():
    documents = []

    for path in sorted(SOURCE_DIR.glob("*.txt")):
        documents.append({
            "id": path.stem,
            "text": path.read_text(encoding="utf-8"),
        })

    if not documents:
        raise RuntimeError("No knowledge documents found.")

    return documents


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--knowledge", action="store_true", help="Ingest local API knowledge summaries and keyword index.")
    mode.add_argument("--hybrid", action="store_true", help="Build the API index from a local model only.")
    args = parser.parse_args()
    if args.knowledge or args.hybrid:
        from ecoreason_api.knowledge import create_knowledge
        from ecoreason_api.settings import Settings

        settings = Settings.from_environment()
        store = create_knowledge(settings).store
        if args.hybrid:
            from ecoreason_api.knowledge_semantic import build_semantic_index

            print(build_semantic_index(store, settings))
        else:
            with store.connect() as connection:
                print(f"Indexed {connection.execute('SELECT COUNT(*) FROM chunks').fetchone()[0]} knowledge chunks.")
        return

    import faiss
    import numpy as np
    from sentence_transformers import SentenceTransformer

    INDEX_DIR.mkdir(parents=True, exist_ok=True)
    documents = load_documents()

    model = SentenceTransformer(MINILM_MODEL)

    embeddings = model.encode(
        [doc["text"] for doc in documents],
        normalize_embeddings=True,
        show_progress_bar=True,
    )

    embeddings = np.asarray(embeddings, dtype="float32")

    index = faiss.IndexFlatIP(embeddings.shape[1])
    index.add(embeddings)

    faiss.write_index(
        index,
        str(INDEX_DIR / "knowledge.faiss"),
    )

    (INDEX_DIR / "metadata.json").write_text(
        json.dumps(documents, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    print(f"Indexed {len(documents)} documents")
    print(f"FAISS index: {INDEX_DIR / 'knowledge.faiss'}")


if __name__ == "__main__":
    main()
