from pathlib import Path
import json
from threading import Lock

MINILM_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"


class LocalMultilingualEncoder:
    """Load an operator-provisioned model on CPU without contacting a model hub."""

    def __init__(self, directory: Path):
        if not directory.is_dir():
            raise ValueError("A local sentence-transformer model directory is required.")
        from sentence_transformers import SentenceTransformer

        self.model = SentenceTransformer(
            str(directory.resolve()), device="cpu", local_files_only=True, trust_remote_code=False,
        )
        self._lock = Lock()

    def encode(self, texts: list[str]):
        with self._lock:
            return self.model.encode(texts, normalize_embeddings=True, show_progress_bar=False)


class FAISSRetriever:
    MODEL_NAME = MINILM_MODEL

    def __init__(self):
        import faiss
        from sentence_transformers import SentenceTransformer

        base = Path(__file__).parent
        index_dir = base / "knowledge" / "index"

        index_path = index_dir / "knowledge.faiss"
        metadata_path = index_dir / "metadata.json"

        if not index_path.exists() or not metadata_path.exists():
            raise RuntimeError(
                "FAISS index not found. Run: python build_index.py"
            )

        self.index = faiss.read_index(str(index_path))
        self.documents = json.loads(
            metadata_path.read_text(encoding="utf-8")
        )
        if self.index.ntotal != len(self.documents) or self.index.d != 384:
            raise RuntimeError("Legacy FAISS index does not match its metadata or embedding dimension.")

        self.model = SentenceTransformer(self.MODEL_NAME)

    def search(self, query: str, top_k: int = 3) -> list[dict]:
        if not query.strip():
            return []

        vector = self.model.encode(
            [query],
            normalize_embeddings=True,
        )

        scores, ids = self.index.search(
            vector,
            min(top_k, len(self.documents)),
        )

        results = []

        for score, idx in zip(scores[0], ids[0]):
            if idx < 0:
                continue

            results.append({
                **self.documents[idx],
                "score": round(float(score), 4),
            })

        return results
