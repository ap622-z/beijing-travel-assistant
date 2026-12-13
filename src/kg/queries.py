"""Read-only queries over the Beijing tourism knowledge graph."""

from __future__ import annotations

from typing import Iterable

import networkx as nx

from src.kg.builder import haversine_km
from src.kg.schema import RELATIONS


def attraction_records(graph: nx.MultiDiGraph) -> list[dict]:
    records = []
    for node_id, data in graph.nodes(data=True):
        if data.get("node_type") != "attraction":
            continue
        records.append({"node_id": node_id, **data})
    return sorted(records, key=lambda item: item["name"])


def arrival_options(graph: nx.MultiDiGraph) -> dict[str, set[str]]:
    """Places reached via a documented alighting stop or line."""
    result = {}
    for node, station, edge in graph.edges(data=True):
        if edge["relation"] != "ARRIVE_VIA":
            continue
        via = graph.nodes[station]["name"]
        for key in (via, *edge["lines"].split(";")):
            result.setdefault(key, set()).add(node)
    return result


def matching_attraction_ids(
    graph: nx.MultiDiGraph,
    districts: Iterable[str] | None = None,
    categories: Iterable[str] | None = None,
) -> set[str]:
    district_set = set(districts or [])
    category_set = set(categories or [])
    result = set()
    for node_id, data in graph.nodes(data=True):
        if data.get("node_type") != "attraction":
            continue
        if district_set and data.get("district") not in district_set:
            continue
        if category_set and data.get("category") not in category_set:
            continue
        result.add(node_id)
    return result


def subgraph_for_view(
    graph: nx.MultiDiGraph,
    districts: Iterable[str] | None = None,
    categories: Iterable[str] | None = None,
    relation_node_types: Iterable[str] | None = None,
) -> nx.MultiDiGraph:
    """Return a filtered subgraph that keeps attraction relations readable."""
    selected = matching_attraction_ids(graph, districts, categories)
    allowed_types = set(relation_node_types or [])
    if not selected:
        return nx.MultiDiGraph()

    view = nx.MultiDiGraph()
    for node_id in selected:
        view.add_node(node_id, **graph.nodes[node_id])

    for node_id in selected:
        for _, target, key, data in graph.out_edges(node_id, keys=True, data=True):
            if data.get("relation") in {"NEAR", "RECOMMEND_WITH"}:
                continue
            target_type = graph.nodes[target].get("node_type", "")
            if allowed_types and target_type not in allowed_types:
                continue
            view.add_node(target, **graph.nodes[target])
            view.add_edge(node_id, target, key=key, **data)

    for source, target, key, data in graph.edges(keys=True, data=True):
        if data.get("relation") not in {"NEAR", "RECOMMEND_WITH"}:
            continue
        if source in selected and target in selected:
            view.add_edge(source, target, key=key, **data)

    return view


def ego_subgraph(graph: nx.MultiDiGraph, center_node: str) -> nx.MultiDiGraph:
    """Return one attraction, its relation nodes and its nearby/recommended peers."""
    if center_node not in graph:
        return nx.MultiDiGraph()
    keep = {center_node}
    for _, target, _, _ in graph.out_edges(center_node, keys=True, data=True):
        keep.add(target)
    view = nx.MultiDiGraph()
    for node_id in keep:
        view.add_node(node_id, **graph.nodes[node_id])
    for source, target, key, data in graph.edges(keys=True, data=True):
        if source in keep and target in keep:
            view.add_edge(source, target, key=key, **data)
    return view


def node_detail(graph: nx.MultiDiGraph, node_id: str) -> dict:
    if node_id not in graph:
        raise KeyError(f"Unknown node: {node_id}")
    data = dict(graph.nodes[node_id])
    neighbors = []
    for _, target, key, edge_data in graph.out_edges(node_id, keys=True, data=True):
        target_data = graph.nodes[target]
        neighbors.append(
            {
                "node_id": target,
                "name": target_data.get("name", target),
                "node_type": target_data.get("node_type", ""),
                "relation": edge_data.get("relation", ""),
                "relation_label": RELATIONS.get(edge_data.get("relation", ""), {}).get("label", ""),
                "edge": edge_data,
            }
        )
    return {
        "node_id": node_id,
        "data": data,
        "neighbors": neighbors,
    }


def nearby_attractions(
    graph: nx.MultiDiGraph,
    attraction_node: str,
    limit: int = 5,
) -> list[dict]:
    if attraction_node not in graph:
        return []
    origin = graph.nodes[attraction_node]
    by_target = {}
    for _, target, _, edge in graph.out_edges(attraction_node, keys=True, data=True):
        kind = edge.get("relation")
        if kind not in {"NEAR", "RECOMMEND_WITH"}:
            continue
        data = graph.nodes[target]
        if data.get("node_type") != "attraction":
            continue
        if target not in by_target:
            distance = haversine_km(origin["lat"], origin["lng"], data["lat"], data["lng"])
            by_target[target] = {
                "node_id": target, "name": data["name"], "distance_km": round(distance, 2),
                "relation": kind, "relation_label": RELATIONS[kind]["label"], "reason": "",
                "relations": [],
            }
        item = by_target[target]
        item["relations"].append(kind)
        if kind == "RECOMMEND_WITH":
            item.update(relation=kind, relation_label=RELATIONS[kind]["label"], reason=edge.get("reason", ""))
    return sorted(by_target.values(), key=lambda x: (x["distance_km"], x["name"]))[:limit]


def search_attractions(graph: nx.MultiDiGraph, keyword: str) -> list[dict]:
    keyword = keyword.strip().lower()
    if not keyword:
        return attraction_records(graph)
    matches = []
    for record in attraction_records(graph):
        haystack = " ".join(
            str(record.get(field, ""))
            for field in ("name", "aliases", "tags", "category", "district", "suitable_for")
        ).lower()
        if keyword in haystack:
            matches.append(record)
    return matches


def available_filters(graph: nx.MultiDiGraph) -> dict[str, list[str]]:
    districts = set()
    categories = set()
    for _, data in graph.nodes(data=True):
        if data.get("node_type") == "attraction":
            districts.add(data.get("district", ""))
            categories.add(data.get("category", ""))
    return {
        "districts": sorted(item for item in districts if item),
        "categories": sorted(item for item in categories if item),
    }
