"""Build RAG knowledge documents and the Chroma vector index."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config import settings
from src.rag.embedder import EmbeddingUnavailable, TextEmbedder
from src.rag.knowledge import build_knowledge_docs, write_docs
from src.rag.vector_store import VectorStore


def main() -> int:
    parser = argparse.ArgumentParser(description="构建 RAG 知识文档与向量索引")
    parser.add_argument("--skip-vector", action="store_true", help="只生成知识文档，不构建向量索引")
    args = parser.parse_args()

    docs = build_knowledge_docs()
    path = write_docs(docs)
    counts = Counter(doc["doc_type"] for doc in docs)
    print(f"知识文档已写入：{path}")
    print(f"共 {len(docs)} 条：{dict(counts)}")

    if args.skip_vector:
        print("已跳过向量索引构建。")
        return 0

    embedder = TextEmbedder(allow_download=True)
    store = VectorStore.for_documents(docs, embedder)
    print(f"正在加载嵌入模型 {settings.RAG_EMBEDDING_MODEL}（首次运行需要下载）…")
    try:
        count = store.ensure_index()
        store.prepare_search()
    except EmbeddingUnavailable as exc:
        print(f"[警告] 向量索引构建失败，检索将回退为 BM25：{exc}")
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"[警告] 向量索引构建失败，检索将回退为 BM25：{type(exc).__name__}: {exc}")
        return 1

    try:
        if embedder.prepare_cpu_cache():
            print("CPU 推理缓存已就绪。")
    except Exception as exc:
        print(f"未启用额外的 CPU 推理缓存（{type(exc).__name__}），可继续使用原模型。")

    meta = {
        "docs": len(docs),
        "vectors": count,
        "doc_types": dict(counts),
        "embedding_model": settings.RAG_EMBEDDING_MODEL,
        "collection": store.collection_name,
        "built_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "snapshot_date": settings.SNAPSHOT_DATE,
    }
    meta_path = settings.RAG_INDEX_DIR / "index_meta.json"
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"向量索引已构建：{count} 条向量，模型 {settings.RAG_EMBEDDING_MODEL}")
    print(f"索引元数据：{meta_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
