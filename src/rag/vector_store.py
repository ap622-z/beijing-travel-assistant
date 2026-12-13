"""Chroma persistent vector store for knowledge documents."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import zipfile
from pathlib import Path

import numpy as np

from config import settings
from src.rag.embedder import TextEmbedder
from src.rag.knowledge import load_docs


class VectorStoreError(RuntimeError):
    """Raised when the vector index cannot be opened or queried."""


class VectorStore:
    def __init__(
        self,
        index_dir: Path = settings.RAG_INDEX_DIR,
        collection_name: str = settings.RAG_COLLECTION_NAME,
    ) -> None:
        self.index_dir = Path(index_dir)
        self.collection_name = collection_name
        self._client = None
        self._collection = None
        self._pending: tuple[list[dict], TextEmbedder] | None = None
        self._size = None
        self._ids: tuple[str, ...] = ()
        self._matrix: np.ndarray | None = None

    @classmethod
    def for_documents(cls, docs: list[dict], embedder: TextEmbedder, index_dir: Path = settings.RAG_INDEX_DIR):
        """Prepare a new collection only when passages or the embedding model change."""
        fingerprint = hashlib.sha256(embedder.model_name.encode())
        for doc in docs:
            fingerprint.update(json.dumps([doc["doc_id"], doc["text"]], ensure_ascii=False).encode())
        name = f"{settings.RAG_COLLECTION_NAME}-{fingerprint.hexdigest()[:16]}"
        store = cls(index_dir=index_dir, collection_name=name)
        store._pending = (docs, embedder)
        if len(docs) <= 2048:
            store._ids = tuple(doc["doc_id"] for doc in docs)
        return store

    def ensure_index(self) -> int:
        if self._pending:
            docs, embedder = self._pending
            if self._get_collection().count() != len(docs):
                self.build(docs, embedder)
            self._size = len(docs)
            self._pending = None
        if self._size is None:
            self._size = int(self._get_collection().count())
        return self._size

    def _get_collection(self):
        if self._collection is not None:
            return self._collection
        try:
            import chromadb
            from chromadb.config import Settings

            self.index_dir.mkdir(parents=True, exist_ok=True)
            self._client = chromadb.PersistentClient(
                path=str(self.index_dir), settings=Settings(anonymized_telemetry=False),
            )
            self._collection = self._client.get_or_create_collection(
                name=self.collection_name,
                metadata={"hnsw:space": "cosine"},
            )
        except Exception as exc:  # noqa: BLE001
            raise VectorStoreError(f"向量库不可用：{type(exc).__name__}: {exc}") from exc
        return self._collection

    def count(self) -> int:
        try:
            return int(self._get_collection().count())
        except Exception:  # noqa: BLE001
            return 0

    def build(self, docs: list[dict], embedder: TextEmbedder, batch_size: int = 32) -> int:
        if not docs:
            raise VectorStoreError("知识文档为空，无法构建向量索引。")
        collection = self._get_collection()
        for start in range(0, len(docs), batch_size):
            batch = docs[start : start + batch_size]
            vectors = embedder.encode([doc["text"].split("数据来源：")[0] for doc in batch])
            collection.upsert(
                ids=[doc["doc_id"] for doc in batch],
                embeddings=[vector.tolist() for vector in vectors],
                documents=[doc["text"] for doc in batch],
                metadatas=[_metadata(doc) for doc in batch],
            )
        self._size = int(collection.count())
        if self._size != len(docs):
            raise VectorStoreError("向量数与文档数不一致")
        return self._size

    def prepare_search(self) -> None:
        """Load a tiny, exact cosine index for the current document fingerprint.

        Chroma is the persistent store. Its native client need not start on every
        fresh app process to search a few hundred vectors.
        """
        if not self._ids or self._matrix is not None:
            return
        path = self.index_dir / f"{self.collection_name}.npz"
        try:
            with np.load(path, allow_pickle=False) as saved:
                if tuple(saved["ids"]) == self._ids:
                    vectors = saved["vectors"]
                    if (vectors.ndim == 2 and vectors.shape[0] == len(self._ids)
                            and vectors.shape[1] > 0 and vectors.dtype == np.float32
                            and np.allclose(np.linalg.norm(vectors, axis=1), 1, atol=1e-5)):
                        self._matrix = vectors
                        return
        except (OSError, KeyError, ValueError, EOFError, zipfile.BadZipFile):
            pass
        self.ensure_index()
        records = self._get_collection().get(include=["embeddings"])
        row_index = {key: i for i, key in enumerate(records["ids"])}
        if set(row_index) != set(self._ids):
            raise VectorStoreError("向量索引中的文档与当前资料不一致")
        ordered = [row_index[key] for key in self._ids]
        matrix = np.asarray(records["embeddings"], dtype=np.float32)[ordered]
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        if not np.isfinite(norms).all() or np.any(norms == 0):
            raise VectorStoreError("存在无效向量")
        self._matrix = matrix / norms
        try:
            with tempfile.TemporaryDirectory(dir=self.index_dir) as folder:
                staged = Path(folder) / "vectors.npz"
                np.savez(staged, ids=self._ids, vectors=self._matrix)
                os.replace(staged, path)
        except OSError:
            pass  # Still usable for the lifetime of this process.

    def query(self, query_vector: np.ndarray, top_k: int = 20) -> list[str]:
        if top_k <= 0:
            return []
        self.prepare_search()
        if self._matrix is not None:
            # All rows have unit norm. The query norm cannot change the ranking.
            scores = np.einsum("ij,j->i", self._matrix, np.asarray(query_vector, dtype=np.float32))
            return [self._ids[i] for i in np.argsort(-scores, kind="stable")[:top_k]]
        count = self.ensure_index()
        if not count:
            return []
        result = self._get_collection().query(
            query_embeddings=[np.asarray(query_vector, dtype=np.float32).tolist()],
            n_results=min(top_k, count),
            include=[],
        )
        return list(result.get("ids", [[]])[0])


def _metadata(doc: dict) -> dict:
    keep = {
        "doc_type": doc.get("doc_type", ""),
        "title": doc.get("title", ""),
        "attraction_id": doc.get("attraction_id", ""),
        "district": doc.get("district", ""),
        "category": doc.get("category", ""),
        "data_type": doc.get("data_type", ""),
        "source": doc.get("source", ""),
        "source_urls": doc.get("source_urls", ""),
        "updated_at": doc.get("updated_at", ""),
    }
    return {key: str(value) for key, value in keep.items()}


def index_stats(index_dir: Path = settings.RAG_INDEX_DIR, collection_name: str = settings.RAG_COLLECTION_NAME) -> dict:
    stats_path = Path(index_dir) / "index_meta.json"
    meta = {}
    if stats_path.exists():
        try:
            meta = json.loads(stats_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            meta = {}
    store = VectorStore(index_dir=index_dir, collection_name=meta.get("collection", collection_name))
    return {**meta, "vectors": store.count()}


def load_docs_for_index(path: Path = settings.KNOWLEDGE_DOCS_JSONL) -> list[dict]:
    return load_docs(path)
