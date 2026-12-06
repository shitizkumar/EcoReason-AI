import json
from threading import Lock

from ecoreason_api.knowledge import KnowledgeChunk, KnowledgeStore, KnowledgeUnavailable
from ecoreason_api.settings import Settings
from rag_faiss import LocalMultilingualEncoder

DIMENSION = 384


def _model_key(settings: Settings) -> str:
    if not settings.knowledge_model_path:
        raise KnowledgeUnavailable("No local semantic model is configured.")
    return f"{settings.knowledge_model_path.resolve()}|{settings.knowledge_model_revision}"


def _encode(encoder, texts: list[str]):
    import faiss
    import numpy as np

    matrix = np.ascontiguousarray(encoder.encode(texts), dtype=np.float32)
    if matrix.shape != (len(texts), DIMENSION) or not np.isfinite(matrix).all():
        raise KnowledgeUnavailable("Unexpected local embedding format.")
    faiss.normalize_L2(matrix)
    return matrix


def build_semantic_index(store: KnowledgeStore, settings: Settings, encoder=None) -> dict[str, int]:
    import faiss
    import numpy as np

    model = _model_key(settings)
    with store.connect() as db:
        chunks = db.execute("SELECT id, payload FROM chunks ORDER BY id").fetchall()
        if not chunks:
            raise KnowledgeUnavailable("Ingest a knowledge corpus before building semantic retrieval.")
        current = dict(db.execute("SELECT id, vector FROM embeddings WHERE model = ?", (model,)).fetchall())
        index_exists = db.execute("SELECT 1 FROM dense_index WHERE model = ?", (model,)).fetchone()
    pending = [(key, payload) for key, payload in chunks if key not in current]
    if not pending and index_exists:
        return {"chunks": len(chunks), "embedded": 0, "reused": len(chunks)}
    if pending and encoder is None:
        encoder = LocalMultilingualEncoder(settings.knowledge_model_path)
    for start in range(0, len(pending), 32):
        batch = pending[start:start + 32]
        texts = [KnowledgeChunk.model_validate_json(payload).excerpt for _, payload in batch]
        vectors = _encode(encoder, texts)
        current.update({key: vector.tobytes() for (key, _), vector in zip(batch, vectors)})
    ids = [key for key, _ in chunks]
    matrix = np.vstack([np.frombuffer(current[key], dtype=np.float32) for key in ids])
    if matrix.shape != (len(ids), DIMENSION) or not np.isfinite(matrix).all():
        raise KnowledgeUnavailable("Stored embeddings do not match the local model.")
    index = faiss.IndexFlatIP(DIMENSION)
    index.add(matrix)
    binary = faiss.serialize_index(index).tobytes()
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if [key for key, in db.execute("SELECT id FROM chunks ORDER BY id")] != ids:
            raise KnowledgeUnavailable("Knowledge changed during embedding. Rebuild the index.")
        db.executemany("INSERT OR REPLACE INTO embeddings VALUES (?, ?, ?)",
                       [(key, model, current[key]) for key, _ in pending])
        db.execute("INSERT OR REPLACE INTO dense_index VALUES (?, ?, ?)", (model, json.dumps(ids), binary))
    return {"chunks": len(ids), "embedded": len(pending), "reused": len(ids) - len(pending)}


class FaissSearch:
    def __init__(self, store: KnowledgeStore, settings: Settings, encoder=None):
        self._store, self._settings, self._encoder = store, settings, encoder
        self._lock = Lock()
        self._index = None
        self._ids = []

    def search(self, query: str, limit: int) -> list[str]:
        try:
            import faiss
            import numpy as np

            with self._lock:
                if self._index is None:
                    with self._store.connect() as db:
                        row = db.execute("SELECT ids, binary FROM dense_index WHERE model = ?",
                                         (_model_key(self._settings),)).fetchone()
                    if row is None:
                        raise KnowledgeUnavailable("The optional semantic index has not been built.")
                    ids, binary = json.loads(row[0]), row[1]
                    # FAISS reads only application-built local artifacts. Never deserialize uploads.
                    if len(ids) > 4096 or len(binary) > 7_000_000:
                        raise KnowledgeUnavailable("The semantic index exceeds its local resource limit.")
                    index = faiss.deserialize_index(np.frombuffer(binary, dtype=np.uint8))
                    if index.d != DIMENSION or index.ntotal != len(ids):
                        raise KnowledgeUnavailable("The semantic index does not match its metadata.")
                    self._index, self._ids = index, ids
                if self._encoder is None:
                    self._encoder = LocalMultilingualEncoder(self._settings.knowledge_model_path)
                distances, positions = self._index.search(_encode(self._encoder, [query]), min(limit, len(self._ids)))
                return [
                    self._ids[position] for distance, position in zip(distances[0], positions[0])
                    if position >= 0 and distance >= self._settings.knowledge_semantic_minimum
                ]
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            if isinstance(exc, KnowledgeUnavailable):
                raise
            raise KnowledgeUnavailable("Local semantic search is unavailable.") from None
