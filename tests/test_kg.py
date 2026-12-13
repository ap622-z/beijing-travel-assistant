"""Tests for the knowledge-graph builder and queries."""

from __future__ import annotations

import sys
from pathlib import Path

import networkx as nx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.kg.builder import build_graph_from_file, graph_stats, save_graph
from src.kg.queries import (
    matching_attraction_ids,
    nearby_attractions,
    node_detail,
    subgraph_for_view,
)
from src.kg.schema import attraction_node_id


@pytest.fixture(scope="module")
def graph():
    return build_graph_from_file(ROOT / "data" / "processed" / "attractions.json")


def test_attraction_count(graph):
    attractions = [
        data for _, data in graph.nodes(data=True) if data.get("node_type") == "attraction"
    ]
    assert len(attractions) == 40


def test_every_attraction_has_district(graph):
    for node_id, data in graph.nodes(data=True):
        if data.get("node_type") != "attraction":
            continue
        relations = {
            edge.get("relation")
            for _, _, edge in graph.out_edges(node_id, data=True)
        }
        assert "LOCATED_IN" in relations
        assert "HAS_CATEGORY" in relations


def test_recommend_edges_exist(graph):
    left = attraction_node_id("gugong")
    right = attraction_node_id("jingshan")
    relations = {
        edge.get("relation")
        for _, _, edge in graph.out_edges(left, data=True)
        if _ == right
    }
    assert "RECOMMEND_WITH" in relations


def test_near_edges_have_distance(graph):
    for _, _, data in graph.edges(data=True):
        if data.get("relation") == "NEAR":
            assert data.get("distance_km") is not None
            assert data["distance_km"] > 0


def test_subgraph_filter_by_district(graph):
    selected = matching_attraction_ids(graph, districts=["东城区"])
    assert selected
    view = subgraph_for_view(graph, districts=["东城区"], relation_node_types=["district", "category"])
    for node_id in selected:
        assert node_id in view
    for node_id, data in view.nodes(data=True):
        if data.get("node_type") == "attraction":
            assert data.get("district") == "东城区"


def test_node_detail_and_nearby(graph):
    detail = node_detail(graph, attraction_node_id("gugong"))
    assert detail["data"]["name"] == "故宫博物院"
    nearby = nearby_attractions(graph, attraction_node_id("gugong"), limit=5)
    assert nearby
    assert any(item["name"] in {"景山公园", "北海公园"} for item in nearby)


def test_graph_stats(graph):
    stats = graph_stats(graph)
    assert stats["attractions"] == 40
    assert stats["nodes"] > 100
    assert stats["edges"] > 400
    assert "RECOMMEND_WITH" in stats["relations"]


def test_graphml_roundtrip(graph, tmp_path):
    graphml_path = tmp_path / "kg.graphml"
    json_path = tmp_path / "kg.json"
    save_graph(graph, graphml_path, json_path)
    loaded = nx.read_graphml(graphml_path)
    assert loaded.number_of_nodes() == graph.number_of_nodes()
    assert json_path.exists()