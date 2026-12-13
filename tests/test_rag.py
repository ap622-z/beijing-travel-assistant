"""Tests for knowledge-document generation and hybrid retrieval."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.rag.knowledge import build_knowledge_docs, load_docs
from src.rag.qa import build_context, offline_answer
from src.rag.retriever import HybridRetriever, tokenize

REQUIRED_KEYS = {
    "doc_id",
    "doc_type",
    "title",
    "text",
    "data_type",
    "source",
    "updated_at",
}


@pytest.fixture(scope="module")
def docs():
    return build_knowledge_docs()


@pytest.fixture(scope="module")
def retriever(docs):
    # BM25-only on purpose: tests must not download the embedding model.
    return HybridRetriever(docs, vector_store=None, embedder=None)


def test_docs_have_required_fields(docs):
    assert len(docs) >= 80
    ids = set()
    for doc in docs:
        assert REQUIRED_KEYS.issubset(doc.keys()), doc.get("doc_id")
        assert doc["doc_id"] not in ids
        assert doc["text"].strip()
        assert doc["updated_at"]
        ids.add(doc["doc_id"])


def test_every_attraction_has_facts_and_intro(docs):
    by_type = {}
    for doc in docs:
        by_type.setdefault(doc["doc_type"], set()).add(doc.get("attraction_id"))
    assert len([item for item in by_type["attraction_facts"] if item]) == 40
    assert len([item for item in by_type["attraction_intro"] if item]) == 40


def test_facts_doc_contains_practical_info(docs):
    facts = next(doc for doc in docs if doc["doc_id"] == "attraction:gugong:facts")
    assert "故宫博物院" in facts["text"]
    assert "周一" in facts["text"]
    assert "60" in facts["text"]
    assert "openstreetmap" in facts["text"].lower() or "dpm.org.cn" in facts["text"]


def test_district_and_theme_docs_exist(docs):
    ids = {doc["doc_id"] for doc in docs}
    assert "district:东城区" in ids
    assert "theme:free" in ids
    assert "theme:monday_closed" in ids
    assert "advice:reservation" in ids
    district = next(doc for doc in docs if doc["doc_id"] == "district:东城区")
    assert "故宫博物院" in district["text"]


def test_tokenize_keeps_chinese_keywords():
    tokens = tokenize("故宫周一开放吗？")
    assert "故宫" in tokens
    assert "周一" in tokens


def test_bm25_retrieval_monday_closed(retriever):
    result = retriever.retrieve("周一闭馆的景点有哪些", top_k=5)
    assert result.hits
    ids = [hit.doc_id for hit in result.hits]
    assert "theme:monday_closed" in ids or any("周一" in hit.text for hit in result.hits)


def test_bm25_retrieval_free_attractions(retriever):
    result = retriever.retrieve("北京有哪些免费景点", top_k=5)
    assert "theme:free" in [hit.doc_id for hit in result.hits]


def test_bm25_retrieval_great_wall(retriever):
    result = retriever.retrieve("八达岭长城和慕田峪长城有什么区别", top_k=5)
    titles = "".join(hit.title for hit in result.hits)
    assert "八达岭" in titles or "慕田峪" in titles


def test_context_block_has_numbered_sources(retriever):
    result = retriever.retrieve("故宫门票多少钱", top_k=3)
    context = build_context(result.hits)
    assert context.startswith("[1]")
    assert "数据类型" in context


def test_offline_answer_cites_knowledge(retriever):
    result = retriever.retrieve("故宫周一开放吗", top_k=3)
    answer = offline_answer("故宫周一开放吗", result)
    assert "故宫" in answer
    assert "离线摘录" in answer
    assert "[1]" in answer


def test_committed_docs_file_matches_builder():
    path = ROOT / "data" / "processed" / "knowledge_docs.jsonl"
    if not path.exists():
        pytest.skip("knowledge_docs.jsonl 尚未生成，先运行 scripts/build_rag_index.py")
    docs = load_docs(path)
    assert len(docs) >= 80
    assert {doc["doc_id"] for doc in docs if doc["doc_type"] == "attraction_facts"} >= {
        f"attraction:gugong:facts"
    }


def test_no_match_does_not_cite_arbitrary_docs(retriever):
    result = retriever.retrieve("zzzeroresultxyz")
    assert not result.hits
    assert "暂未检索到" in offline_answer("zzzeroresultxyz", result)


def test_named_ticket_question_prioritizes_facts(retriever):
    question = "故宫周一开放吗？门票多少钱？"
    result = retriever.retrieve(question)
    assert result.hits[0].doc_id == "attraction:gugong:facts"
    answer = offline_answer(question, result)
    assert "闭馆日：周一" in answer
    assert "门票：" in answer
