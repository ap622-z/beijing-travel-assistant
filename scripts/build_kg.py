"""Build and export the Beijing tourism knowledge graph."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config import settings
from src.kg.builder import build_graph_from_file, graph_stats, save_graph
from src.kg.visualize import write_pyvis_html

ATTRACTIONS_PATH = settings.ATTRACTIONS_JSON
GRAPHML_PATH = settings.KG_OUTPUT_DIR / "kg.graphml"
GRAPH_JSON_PATH = settings.KG_OUTPUT_DIR / "kg.json"
PREVIEW_HTML_PATH = settings.KG_OUTPUT_DIR / "kg_preview.html"
STATS_PATH = settings.KG_OUTPUT_DIR / "kg_stats.json"


def main() -> None:
    graph = build_graph_from_file(ATTRACTIONS_PATH)
    save_graph(graph, GRAPHML_PATH, GRAPH_JSON_PATH)
    write_pyvis_html(graph, PREVIEW_HTML_PATH)
    stats = graph_stats(graph)
    STATS_PATH.write_text(
        json.dumps(stats, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(f"Nodes: {stats['nodes']}")
    print(f"Edges: {stats['edges']}")
    print(f"Attractions: {stats['attractions']}")
    print(f"Node types: {stats['node_types']}")
    print(f"Relations: {stats['relations']}")
    print("Top degree:")
    for name, degree in stats["top_degree"]:
        print(f"  {name}: {degree}")
    print(f"Saved {GRAPHML_PATH}")
    print(f"Saved {GRAPH_JSON_PATH}")
    print(f"Saved {PREVIEW_HTML_PATH}")
    print(f"Saved {STATS_PATH}")


if __name__ == "__main__":
    main()
