"""Validate the tracked data and rebuild derived files without changing data/."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser(description="校验数据，导出知识图谱和 RAG 文档")
    parser.add_argument("--vectors", action="store_true", help="额外构建向量索引，首次可能下载 BGE 模型")
    args = parser.parse_args()
    steps = [
        ("validate_dataset.py", []),
        ("build_kg.py", []),
        ("build_rag_index.py", [] if args.vectors else ["--skip-vector"]),
    ]
    for script, flags in steps:
        print(f"\n== {script} ==", flush=True)
        result = subprocess.run(
            [sys.executable, "-X", "utf8", str(ROOT / "scripts" / script), *flags],
            cwd=ROOT,
        )
        if result.returncode:
            print(f"构建中断，请查看 {script} 的输出。", file=sys.stderr)
            return result.returncode
    print("\n构建完成，输出目录为 .runtime/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
