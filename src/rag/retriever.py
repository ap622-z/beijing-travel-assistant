"""Hybrid BM25 + vector retrieval with reciprocal-rank fusion."""

from __future__ import annotations

from dataclasses import dataclass, field

from datetime import date
from threading import Lock
from typing import TYPE_CHECKING

from config import settings
from src.rag.embedder import TextEmbedder
from src.rag.selection import PlaceCatalog
from src.rag.vector_store import VectorStore

if TYPE_CHECKING:
    from src.rag.day_trip import DayAdvice

STOPWORDS = {
    "的", "了", "是", "在", "和", "与", "及", "或", "有", "我", "你", "他", "她", "它",
    "想", "要", "去", "请问", "一下", "怎么", "什么", "哪些", "哪个", "如何", "可以",
    "吗", "呢", "吧", "啊", "这", "那", "个", "些", "怎么走", "推荐",
    "北京", "北京市", "旅游", "景点", "适合", "地方", "我想", "介绍", "比较", "感觉", "感受",
    "了解", "参观", "游览", "这里", "怎样", "哪里", "哪儿", "有没有", "今天", "明天", "还有",
}


def tokenize(text: str) -> list[str]:
    import jieba

    tokens = []
    for token in jieba.lcut(str(text)):
        token = token.strip().lower()
        if not token or token in STOPWORDS:
            continue
        if len(token) == 1 and not token.isascii():
            continue
        if all(ch in "，。；：！？、（）()【】[]“”\"'·-—… " for ch in token):
            continue
        tokens.append(token)
        if len(token) >= 3 and not token.endswith(("大学", "学院", "医院", "中学")) and all("\u4e00" <= char <= "\u9fff" for char in token):
            # Example: jieba groups "看球幕", while the guide mentions "球幕天象厅".
            tokens.extend(
                token[i:i + 2] for i in range(len(token) - 1) if token[i:i + 2] not in STOPWORDS
            )
    return tokens


@dataclass
class RetrievalHit:
    doc: dict
    score: float = 0.0
    bm25_rank: int | None = None
    vector_rank: int | None = None
    bm25_score: float = 0.0

    @property
    def doc_id(self) -> str:
        return self.doc.get("doc_id", "")

    @property
    def title(self) -> str:
        return self.doc.get("title", "")

    @property
    def text(self) -> str:
        return self.doc.get("text", "")


@dataclass
class RetrievalResult:
    hits: list[RetrievalHit] = field(default_factory=list)
    vector_available: bool = False
    vector_error: str = ""
    named_facts: set[str] = field(default_factory=set)
    structured: bool = False
    reason: str = ""
    day_advice: DayAdvice | None = None
    resolved_question: str = ""

    @property
    def mode_label(self) -> str:
        if self.structured:
            return "景点资料匹配" if self.hits else "暂无匹配"
        if self.vector_available:
            return "BM25 + 向量混合检索"
        return "BM25 检索（向量索引不可用）"


class HybridRetriever:
    def __init__(
        self,
        docs: list[dict],
        vector_store: VectorStore | None = None,
        embedder: TextEmbedder | None = None,
        rrf_k: int = settings.RAG_RRF_K,
    ) -> None:
        if not docs:
            raise ValueError("知识文档为空，无法初始化检索器。")
        self.docs = docs
        self.doc_map = {doc["doc_id"]: doc for doc in docs}
        self.catalog = PlaceCatalog(docs)
        self._bm25_lock = Lock()
        self._vector_lock = Lock()
        self.rrf_k = rrf_k
        self.vector_store = vector_store
        self.embedder = embedder
        self._bm25 = None

    def _ensure_bm25(self):
        if self._bm25 is not None:
            return self._bm25
        from rank_bm25 import BM25Okapi

        with self._bm25_lock:
            if self._bm25 is None:
                token_lists = [
                    tokenize(f"{doc.get('title', '')} {doc.get('text', '').split('数据来源：')[0]}")
                    for doc in self.docs
                ]
                self._bm25 = BM25Okapi(token_lists)
            return self._bm25

    @property
    def vector_enabled(self) -> bool:
        return self.vector_store is not None and self.embedder is not None

    def _bm25_candidates(self, query: str, top_n: int) -> dict[str, tuple[int, float]]:
        bm25 = self._ensure_bm25()
        tokens = tokenize(query)
        if not tokens:
            return {}
        scores = bm25.get_scores(tokens)
        ranked = sorted(range(len(scores)), key=lambda index: scores[index], reverse=True)
        results = {}
        for index in ranked[:top_n]:
            if scores[index] <= 0:
                continue
            results[self.docs[index]["doc_id"]] = (len(results) + 1, float(scores[index]))
        return results

    def _vector_candidates(self, query: str, top_n: int) -> tuple[dict[str, int], str]:
        if not self.vector_enabled:
            return {}, ""
        try:
            with self._vector_lock:
                query_vector = self.embedder.encode([query], is_query=True)[0]
                ids = self.vector_store.query(query_vector, top_k=top_n)
        except Exception as exc:  # BM25 should still work if local model loading fails.
            return {}, f"向量检索不可用（{type(exc).__name__}）"
        return {doc_id: rank for rank, doc_id in enumerate(ids, 1) if doc_id in self.doc_map}, ""

    def retrieve(
        self,
        query: str,
        top_k: int = settings.RAG_TOP_K,
        *,
        history: list[dict] | None = None,
        today: date | None = None,
    ) -> RetrievalResult:
        query = str(query or "").strip()
        if not query or top_k <= 0:
            return RetrievalResult()
        selected = self.catalog.select(query, history or [], today)
        if selected is not None:
            hits = [RetrievalHit(doc=doc) for doc in selected.documents[:top_k]]
            return RetrievalResult(
                hits=hits,
                named_facts=selected.named,
                structured=True,
                reason=selected.reason,
            )

        pool = max(top_k * 4, 20)
        bm25_hits = self._bm25_candidates(query, pool)
        if not bm25_hits:
            return RetrievalResult()
        vector_hits, error = self._vector_candidates(query, pool)
        fused: dict[str, float] = {}
        for doc_id, (rank, _) in bm25_hits.items():
            fused[doc_id] = 1.0 / (self.rrf_k + rank)
        for doc_id, rank in vector_hits.items():
            if doc_id in fused:
                fused[doc_id] += 1.0 / (self.rrf_k + rank)

        # A vector index always returns k neighbours. Avoid using a distant
        # passage simply because a response still has room for more citations.
        best_score = max(score for _, score in bm25_hits.values())
        ordered = sorted(
            ((key, score) for key, score in fused.items() if bm25_hits[key][1] >= 0.28 * best_score),
            key=lambda item: item[1],
            reverse=True,
        )[:top_k]
        hits = []
        for doc_id, score in ordered:
            bm25_rank, bm25_score = bm25_hits.get(doc_id, (None, 0.0))
            hits.append(
                RetrievalHit(
                    doc=self.doc_map[doc_id],
                    score=round(score, 5),
                    bm25_rank=bm25_rank,
                    vector_rank=vector_hits.get(doc_id),
                    bm25_score=round(bm25_score, 3),
                )
            )
        return RetrievalResult(
            hits=hits,
            vector_available=bool(vector_hits),
            vector_error=error,
        )
