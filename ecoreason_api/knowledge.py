import hashlib
import json
import math
import sqlite3
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from typing import Literal, Protocol
from urllib.parse import urlsplit

from pydantic import Field, ValidationError, field_validator

from ecoreason_api.farms import FarmContract
from ecoreason_api.knowledge_graph import KnowledgeGraph
from ecoreason_api.settings import Settings

ROOT = Path(__file__).resolve().parent.parent / "knowledge"
TRUSTED_SUFFIXES = ("fao.org", "ipcc.ch", "agritech.tnau.ac.in", "icar.gov.in",
                    "icar-crida.res.in", "data.gov.in", "copernicus.eu", "pau.edu", "nhb.gov.in")
LEGACY_SOURCES = {
    "agroforestry": ("FAO", "https://www.fao.org/4/xii/ms20-e.htm"),
    "ipcc_land": ("IPCC", "https://www.ipcc.ch/srccl/chapter/summary-for-policymakers/"),
    "soil_organic_matter": ("FAO", "https://www.fao.org/fileadmin/user_upload/GSP/docs/Unlocking_SOC.pdf"),
    "soil_water": ("FAO", "https://www.fao.org/4/i2672e/i2672e.pdf"),
}
STOP_WORDS = set(
    "a an are as at be by can could do does for from how in is it of on or should than that the to us used was what when where which who why will with would के का की में है हैं से और या को लिए पर क्या कैसे कब कहाँ किस कौन बताएं बताइए".split()
)


class KnowledgeUnavailable(RuntimeError):
    pass


class Source(FarmContract):
    title: str = Field(min_length=1, max_length=180)
    publisher: str = Field(min_length=1, max_length=120)
    url: str = Field(max_length=500)
    region: str | None = Field(default=None, max_length=120)

    @field_validator("url")
    @classmethod
    def verify_origin(cls, value: str) -> str:
        parsed = urlsplit(value)
        hostname = parsed.hostname or ""
        if (
            parsed.scheme != "https" or parsed.netloc != hostname
            or not any(hostname == domain or hostname.endswith("." + domain) for domain in TRUSTED_SUFFIXES)
        ):
            raise ValueError("Use HTTPS and an approved source domain.")
        return value


class KnowledgeDocument(Source):
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,79}$")
    en: str = Field(min_length=1, max_length=50_000)
    hi: str | None = Field(default=None, min_length=1, max_length=50_000)


class Citation(Source):
    document_id: str
    chunk_id: str
    language: Literal["en", "hi"]


class KnowledgeChunk(Citation):
    excerpt: str


class KnowledgeQuery(FarmContract):
    query: str = Field(min_length=1, max_length=1000)
    limit: int = Field(default=5, ge=1, le=10)


class GraphEvidence(FarmContract):
    subject: str
    relation: str
    target: str
    citation: Citation


class KnowledgeResult(FarmContract):
    status: Literal["found", "insufficient_evidence"]
    mode: Literal["keyword", "hybrid"]
    passages: list[KnowledgeChunk]
    relationships: list[GraphEvidence]
    processing_latency_ms: float
    provenance: str = "Curated source summaries in the local knowledge index."
    uncertainty: str = "Retrieval relevance alone cannot establish applicability to a particular farm."


class SemanticSearch(Protocol):
    def search(self, query: str, limit: int) -> list[str]: ...


def tokenize(text: str) -> list[str]:
    tokens, current = [], []
    for character in unicodedata.normalize("NFKC", text).casefold():
        if unicodedata.category(character)[0] in "LMN":
            current.append(character)
        elif current:
            tokens.append("".join(current))
            current.clear()
    if current:
        tokens.append("".join(current))
    return tokens


def _terms(text: str) -> set[str]:
    return {word for word in tokenize(text) if word not in STOP_WORDS and len(word) > 1}


def _fts_token(word: str) -> str:
    # Encoding keeps Devanagari combining marks together in SQLite FTS5.
    return "k" + word.encode("utf-8").hex()


def load_documents() -> list[KnowledgeDocument]:
    curated = json.loads((ROOT / "agriculture.json").read_text(encoding="utf-8"))
    curated.extend(json.loads((ROOT / "regional_knowledge.json").read_text(encoding="utf-8")))
    documents = [KnowledgeDocument.model_validate(item) for item in curated]
    for identifier, (publisher, url) in LEGACY_SOURCES.items():
        original = (ROOT / f"{identifier}.txt").read_text(encoding="utf-8").splitlines()
        text = "\n".join(line for line in original[1:] if not line.startswith("https://"))
        documents.append(KnowledgeDocument(id=identifier, title=original[0], publisher=publisher, url=url, en=text))
    return documents


def chunk_documents(documents: list[KnowledgeDocument], words: int, overlap: int) -> dict[str, KnowledgeChunk]:
    if not 0 <= overlap < words:
        raise ValueError("Invalid knowledge chunking configuration.")
    chunks = {}
    seen_documents = set()
    for doc in documents:
        if doc.id in seen_documents:
            raise ValueError("Duplicate knowledge document identifier.")
        seen_documents.add(doc.id)
        for language, section in (("en", doc.en), ("hi", doc.hi)):
            if not section:
                continue
            contents = section.split()
            for start in range(0, len(contents), words - overlap):
                excerpt = " ".join(contents[start:start + words])
                digest = hashlib.sha256(unicodedata.normalize("NFKC", excerpt).casefold().encode("utf-8")).hexdigest()
                chunks.setdefault(digest, KnowledgeChunk(
                    document_id=doc.id, chunk_id=digest, language=language, excerpt=excerpt,
                    title=doc.title, publisher=doc.publisher, url=doc.url, region=doc.region,
                ))
                if len(chunks) > 4096:
                    raise ValueError("Knowledge corpus exceeds the local chunk limit.")
                if start + words >= len(contents):
                    break
    return chunks


class KnowledgeStore:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def connect(self):
        try:
            connection = sqlite3.connect(self.path, timeout=2)
            try:
                with connection:
                    yield connection
            finally:
                connection.close()
        except sqlite3.Error:
            raise KnowledgeUnavailable("Local knowledge storage is unavailable.") from None

    def sync(self, chunks: dict[str, KnowledgeChunk]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS chunks (id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
            db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS keywords USING fts5(id UNINDEXED, terms)")
            db.execute("CREATE TABLE IF NOT EXISTS embeddings (id TEXT, model TEXT, vector BLOB, PRIMARY KEY (id, model))")
            db.execute("CREATE TABLE IF NOT EXISTS dense_index (model TEXT PRIMARY KEY, ids TEXT NOT NULL, binary BLOB NOT NULL)")
            db.execute("BEGIN IMMEDIATE")
            previous = dict(db.execute("SELECT id, payload FROM chunks").fetchall())
            removed = previous.keys() - chunks.keys()
            db.executemany("DELETE FROM keywords WHERE id = ?", [(key,) for key in removed])
            db.executemany("DELETE FROM embeddings WHERE id = ?", [(key,) for key in removed])
            db.executemany("DELETE FROM chunks WHERE id = ?", [(key,) for key in removed])
            for key, chunk in chunks.items():
                payload = chunk.model_dump_json()
                if previous.get(key) == payload:
                    continue
                db.execute("INSERT OR REPLACE INTO chunks (id, payload) VALUES (?, ?)", (key, payload))
                db.execute("DELETE FROM keywords WHERE id = ?", (key,))
                index_words = tokenize(f"{chunk.title} {chunk.excerpt}")
                db.execute("INSERT INTO keywords (id, terms) VALUES (?, ?)",
                           (key, " ".join(_fts_token(word) for word in index_words if word not in STOP_WORDS)))
            if removed or chunks.keys() - previous.keys():
                db.execute("DELETE FROM dense_index")

    def keyword_ids(self, terms: set[str]) -> list[str]:
        expression = " OR ".join(_fts_token(word) for word in sorted(terms))
        with self.connect() as db:
            return [key for key, in db.execute(
                "SELECT id FROM keywords WHERE terms MATCH ? ORDER BY rank, id LIMIT 60", (expression,)
            )]

    def chunks(self, ids: list[str]) -> dict[str, KnowledgeChunk]:
        if not ids:
            return {}
        with self.connect() as db:
            placeholders = ",".join("?" for _ in ids)
            rows = db.execute(f"SELECT id, payload FROM chunks WHERE id IN ({placeholders})", ids).fetchall()
        try:
            return {key: KnowledgeChunk.model_validate_json(payload) for key, payload in rows}
        except ValidationError:
            raise KnowledgeUnavailable("Local knowledge metadata is invalid.") from None


class KnowledgeService:
    def __init__(self, store: KnowledgeStore, semantic: SemanticSearch | None = None):
        self.store = store
        self.semantic = semantic
        self.graph = KnowledgeGraph()

    def search(self, request: KnowledgeQuery) -> KnowledgeResult:
        started = time.perf_counter()
        terms = _terms(request.query)
        key_ids = self.store.keyword_ids(terms) if terms else []
        rows = self.store.chunks(key_ids)
        minimum_overlap = max(1, math.ceil(len(terms) * 0.28))
        scores = {
            key: 1 / (40 + position)
            for position, key in enumerate(key_ids, start=1)
            if key in rows and len(terms & _terms(f"{rows[key].title} {rows[key].excerpt}")) >= minimum_overlap
        }
        semantic_ids = []
        if self.semantic and scores:
            try:
                semantic_ids = self.semantic.search(request.query, 12)
            except KnowledgeUnavailable:
                pass
        rows.update(self.store.chunks([key for key in semantic_ids if key not in rows]))
        related = self.graph.traverse(set(tokenize(request.query)), tokenize)
        graph_docs = {edge.document_id for edge in related}
        for position, key in enumerate(semantic_ids, start=1):
            if key in rows:
                scores[key] = scores.get(key, 0) + 0.25 / (40 + position)
        passages, seen = [], set()
        for key in sorted(scores, key=lambda item: (-(scores[item] + (0.001 if rows[item].document_id in graph_docs else 0)), item)):
            chunk = rows[key]
            if chunk.document_id in seen:
                continue
            seen.add(chunk.document_id)
            passages.append(chunk)
            if len(passages) >= request.limit:
                break
        citations = {chunk.document_id: Citation.model_validate(chunk.model_dump(exclude={"excerpt"})) for chunk in passages}
        relationships = [
            GraphEvidence(subject=edge.subject, relation=edge.relation, target=edge.target, citation=citations[edge.document_id])
            for edge in related if edge.document_id in citations
        ]
        return KnowledgeResult(
            status="found" if passages else "insufficient_evidence",
            mode="hybrid" if semantic_ids else "keyword", passages=passages, relationships=relationships,
            processing_latency_ms=round((time.perf_counter() - started) * 1000, 2),
        )


def create_knowledge(settings: Settings, *, hybrid: bool = True) -> KnowledgeService:
    path = settings.knowledge_database_path or settings.database_path.with_name("knowledge.sqlite3")
    store = KnowledgeStore(path)
    store.sync(chunk_documents(load_documents(), settings.knowledge_chunk_words, settings.knowledge_overlap_words))
    semantic = None
    if hybrid and settings.knowledge_model_path:
        from ecoreason_api.knowledge_semantic import FaissSearch

        semantic = FaissSearch(store, settings)
    return KnowledgeService(store, semantic)
