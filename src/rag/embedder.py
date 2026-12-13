"""Sentence-embedding wrapper for the RAG index.

The model is loaded lazily so the rest of the app (and BM25 retrieval) keeps
working when the model cannot be downloaded.
"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np

from config import settings
from src.rag.onnx_backend import OnnxEncoder, cache_paths, export_verified

QUERY_INSTRUCTION = "为这个句子生成表示以用于检索相关文章："


class EmbeddingUnavailable(RuntimeError):
    """Raised when the embedding model cannot be loaded."""


class TextEmbedder:
    def __init__(
        self,
        model_name: str = settings.RAG_EMBEDDING_MODEL,
        cache_dir: Path = settings.RAG_MODEL_CACHE_DIR,
        *,
        allow_download: bool = False,
    ) -> None:
        self.model_name = model_name
        self.cache_dir = Path(cache_dir)
        self.allow_download = allow_download
        self._model = None
        self._error: str | None = None

    @property
    def loaded(self) -> bool:
        return self._model is not None

    @property
    def error(self) -> str:
        return self._error or ""

    def _load(self):
        if self._model is not None:
            return self._model
        if self._error:
            raise EmbeddingUnavailable(self._error)
        if self.cache_dir == settings.RAG_MODEL_CACHE_DIR:
            # Reuse the supplied BGE weights without downloading to the source tree.
            pattern = f"models--{self.model_name.replace('/', '--')}/snapshots/*/config.json"
            if not any(self.cache_dir.glob(pattern)) and any(settings.SNAPSHOT_MODEL_CACHE.glob(pattern)):
                self.cache_dir = settings.SNAPSHOT_MODEL_CACHE
        cached = cache_paths(self.model_name, self.cache_dir)
        if cached and cached[0].is_file():
            try:
                self._model = OnnxEncoder(*cached)
                return self._model
            except Exception:  # Cache may have been produced by a newer runtime.
                pass
        try:
            folder = self.cache_dir / f"models--{self.model_name.replace('/', '--')}" / "snapshots"
            local = Path(self.model_name).is_dir() or any(folder.glob("*/config.json"))
            if not local:
                if not self.allow_download:
                    raise FileNotFoundError("未找到本地嵌入模型")
                if self.cache_dir == settings.SNAPSHOT_MODEL_CACHE:
                    self.cache_dir = settings.RAG_MODEL_CACHE_DIR
                os.environ.setdefault("HF_ENDPOINT", settings.RAG_HF_ENDPOINT)
                self.cache_dir.mkdir(parents=True, exist_ok=True)
            from sentence_transformers import SentenceTransformer

            self._model = SentenceTransformer(
                self.model_name,
                cache_folder=str(self.cache_dir),
                device="cpu",
                local_files_only=local,
            )
        except Exception as exc:  # noqa: BLE001 - surface a readable reason to the UI
            self._error = f"嵌入模型不可用：{type(exc).__name__}: {exc}"
            raise EmbeddingUnavailable(self._error) from exc
        return self._model

    def prepare_cpu_cache(self) -> bool:
        model = self._load()
        if isinstance(model, OnnxEncoder):
            return True
        paths = cache_paths(self.model_name, self.cache_dir)
        if not paths:
            return False
        export_verified(model, *paths)
        return True

    def encode(self, texts: list[str], is_query: bool = False) -> np.ndarray:
        model = self._load()
        if is_query:
            texts = [QUERY_INSTRUCTION + text for text in texts]
        if isinstance(model, OnnxEncoder):
            return model.encode(texts)
        vectors = model.encode(
            texts,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        return np.asarray(vectors, dtype=np.float32)
