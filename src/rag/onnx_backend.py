"""Optional CPU cache for the project's exact BGE checkpoint and CLS pooling."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import numpy as np

from config import settings

MODEL = "BAAI/bge-small-zh-v1.5"


def cache_paths(model_name: str, cache_dir: Path) -> tuple[Path, Path] | None:
    if model_name != MODEL:
        return None
    folder = cache_dir / f"models--{MODEL.replace('/', '--')}"
    try:
        revision = (folder / "refs" / "main").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not revision.isalnum():
        return None
    tokenizer = folder / "snapshots" / revision / "tokenizer.json"
    if not tokenizer.is_file():
        return None
    return settings.RUNTIME_DIR / "models" / f"bge-cls-{revision}.onnx", tokenizer


class OnnxEncoder:
    def __init__(self, model: Path, tokenizer: Path):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.tokenizer = Tokenizer.from_file(str(tokenizer))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(model), sess_options=options, providers=["CPUExecutionProvider"])

    def encode(self, texts: list[str]) -> np.ndarray:
        # Match BGE's sentence_bert_config.json (do_lower_case = true).
        rows = self.tokenizer.encode_batch([s.strip().lower() for s in texts])
        inputs = {
            name: np.asarray([getattr(row, field) for row in rows], dtype=np.int64)
            for name, field in (("input_ids", "ids"), ("attention_mask", "attention_mask"), ("token_type_ids", "type_ids"))
        }
        return self.session.run(None, inputs)[0]


def export_verified(model, target: Path, tokenizer: Path) -> None:
    """Called by index preparation only. Publish only after a numerical check."""
    import torch

    class ClsEncoder(torch.nn.Module):
        def __init__(self, bert):
            super().__init__()
            self.bert = bert

        def forward(self, input_ids, attention_mask, token_type_ids):
            result = self.bert(input_ids=input_ids, attention_mask=attention_mask, token_type_ids=token_type_ids)
            return torch.nn.functional.normalize(result.last_hidden_state[:, 0], p=2, dim=1)

    examples = ["北京胡同和老街", "故宫 12 月几时开门？", "798 艺术区与 PageOne 书店"]
    expected = model.encode(examples, normalize_embeddings=True, show_progress_bar=False)
    inputs = model.tokenizer(examples[:2], padding=True, return_tensors="pt")
    names = ["input_ids", "attention_mask", "token_type_ids"]
    axes = {name: {0: "batch", 1: "sequence"} for name in names}
    axes["embeddings"] = {0: "batch"}
    target.parent.mkdir(parents=True, exist_ok=True)
    bert = model[0].auto_model
    if hasattr(bert, "set_attn_implementation"):
        bert.set_attn_implementation("eager")
    with tempfile.TemporaryDirectory(dir=target.parent) as temp, torch.no_grad():
        staged = Path(temp) / "model.onnx"
        torch.onnx.export(
            ClsEncoder(bert).eval(), tuple(inputs[name] for name in names), str(staged),
            input_names=names, output_names=["embeddings"], dynamic_axes=axes,
            opset_version=17, dynamo=False,
        )
        actual = OnnxEncoder(staged, tokenizer).encode(examples)
        if not np.allclose(expected, actual, atol=1e-5, rtol=1e-5):
            raise ValueError("向量精度校验未通过")
        os.replace(staged, target)
