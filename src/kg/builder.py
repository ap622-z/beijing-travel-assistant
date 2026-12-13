"""Build a Beijing tourism knowledge graph with NetworkX."""

from __future__ import annotations

import json
import math
from datetime import date
from itertools import combinations
from pathlib import Path
from typing import Iterable

import networkx as nx

from src.transit import arrival_choices
from src.visits import booking_guide, load_attractions
from src.kg.schema import (
    RECOMMENDED_PAIRS,
    RELATIONS,
    attraction_node_id,
    relation_node_id,
)

DEFAULT_NEAR_THRESHOLD_KM = 3.0
DEFAULT_NEAR_NEIGHBORS = 2


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(dlon / 2) ** 2
    )
    return 2 * radius * math.asin(math.sqrt(a))


def _split(value: str) -> list[str]:
    return [item.strip() for item in value.split(";") if item.strip()]


def _add_relation_node(
    graph: nx.MultiDiGraph,
    attraction_id: str,
    node_type: str,
    value: str,
    relation: str,
) -> None:
    node_id = relation_node_id(node_type, value)
    if node_id not in graph:
        graph.add_node(
            node_id,
            node_type=node_type,
            label=value,
            name=value,
        )
    graph.add_edge(
        attraction_node_id(attraction_id),
        node_id,
        relation=relation,
        label=RELATIONS[relation]["label"],
    )


def build_graph(
    attractions: list[dict],
    near_threshold_km: float = DEFAULT_NEAR_THRESHOLD_KM,
    near_neighbors: int = DEFAULT_NEAR_NEIGHBORS,
) -> nx.MultiDiGraph:
    graph = nx.MultiDiGraph()
    graph.graph.update(
        {
            "name": "北京旅游知识图谱",
            "created_at": date.today().isoformat(),
            "attraction_count": len(attractions),
            "coordinate_system": "WGS-84",
        }
    )

    for attraction in attractions:
        aid = attraction["id"]
        node_id = attraction_node_id(aid)
        graph.add_node(
            node_id,
            node_type="attraction",
            label=attraction["name"],
            name=attraction["name"],
            attraction_id=aid,
            category=attraction["category"],
            district=attraction["district"],
            address=attraction["address"],
            osm_element=attraction.get("osm_element", ""),
            access_note=attraction.get("access_note", ""),
            route_sights=attraction.get("route_sights", ""),
            booking_guide=booking_guide(attraction),
            lat=float(attraction["lat"]),
            lng=float(attraction["lng"]),
            ticket_price_cny=int(attraction["ticket_price_cny"]),
            ticket_note=attraction["ticket_note"],
            price_text=attraction.get("price_text", f"{attraction['ticket_price_cny']} 元"),
            visit_note=attraction.get("visit_note", ""),
            aliases=attraction.get("aliases", ""),
            snapshot_date=attraction.get("snapshot_date", ""),
            confidence=attraction.get("confidence", ""),
            recommended_duration_min=int(attraction["recommended_duration_min"]),
            open_hours=attraction["open_hours"],
            closed_days=attraction["closed_days"],
            reservation_required=attraction["reservation_required"],
            indoor=attraction["indoor"],
            tags=attraction["tags"],
            suitable_for=attraction["suitable_for"],
            source_urls=attraction["source_urls"],
            data_note=attraction.get("data_note", ""),
        )
        _add_relation_node(graph, aid, "district", attraction["district"], "LOCATED_IN")
        _add_relation_node(graph, aid, "category", attraction["category"], "HAS_CATEGORY")
        for tag in _split(attraction["tags"]):
            _add_relation_node(graph, aid, "tag", tag, "HAS_TAG")
        for suitable in _split(attraction["suitable_for"]):
            _add_relation_node(graph, aid, "suitable", suitable, "SUITABLE_FOR")
        _add_relation_node(graph, aid, "indoor", attraction["indoor"], "INDOOR_TYPE")
        for via in arrival_choices(attraction):
            station_id = relation_node_id("station", via["station"])
            graph.add_node(station_id, name=via["station"], label=via["station"], node_type="station")
            graph.add_edge(node_id, station_id, relation="ARRIVE_VIA", label=RELATIONS["ARRIVE_VIA"]["label"],
                           lines=";".join(via["lines"]), gate=via.get("gate", ""),
                           note=via["note"], source_urls=";".join(via["sources"]))

    _add_near_edges(graph, attractions, near_threshold_km, near_neighbors)
    _add_recommend_edges(graph)
    return graph


def _add_near_edges(
    graph: nx.MultiDiGraph,
    attractions: list[dict],
    threshold_km: float,
    neighbor_count: int,
) -> None:
    distances: dict[str, list[tuple[float, str]]] = {item["id"]: [] for item in attractions}
    for left, right in combinations(attractions, 2):
        distance = haversine_km(
            float(left["lat"]),
            float(left["lng"]),
            float(right["lat"]),
            float(right["lng"]),
        )
        if distance <= threshold_km:
            distances[left["id"]].append((distance, right["id"]))
            distances[right["id"]].append((distance, left["id"]))

    added: set[frozenset[str]] = set()
    for attraction_id, neighbors in distances.items():
        for distance, other_id in sorted(neighbors)[:neighbor_count]:
            pair = frozenset((attraction_id, other_id))
            if pair in added:
                continue
            added.add(pair)
            left = attraction_node_id(attraction_id)
            right = attraction_node_id(other_id)
            rounded = round(distance, 2)
            graph.add_edge(
                left,
                right,
                relation="NEAR",
                label=RELATIONS["NEAR"]["label"],
                distance_km=rounded,
            )
            graph.add_edge(
                right,
                left,
                relation="NEAR",
                label=RELATIONS["NEAR"]["label"],
                distance_km=rounded,
            )


def _add_recommend_edges(graph: nx.MultiDiGraph) -> None:
    for left_id, right_id, reason in RECOMMENDED_PAIRS:
        left = attraction_node_id(left_id)
        right = attraction_node_id(right_id)
        if left not in graph or right not in graph:
            continue
        graph.add_edge(
            left,
            right,
            relation="RECOMMEND_WITH",
            label=RELATIONS["RECOMMEND_WITH"]["label"],
            reason=reason,
        )
        graph.add_edge(
            right,
            left,
            relation="RECOMMEND_WITH",
            label=RELATIONS["RECOMMEND_WITH"]["label"],
            reason=reason,
        )


def graph_stats(graph: nx.MultiDiGraph) -> dict:
    node_type_counts: dict[str, int] = {}
    for _, data in graph.nodes(data=True):
        node_type = data.get("node_type", "unknown")
        node_type_counts[node_type] = node_type_counts.get(node_type, 0) + 1

    relation_counts: dict[str, int] = {}
    for _, _, data in graph.edges(data=True):
        relation = data.get("relation", "unknown")
        relation_counts[relation] = relation_counts.get(relation, 0) + 1

    attraction_nodes = [
        (node_id, data)
        for node_id, data in graph.nodes(data=True)
        if data.get("node_type") == "attraction"
    ]
    degree_ranking = sorted(
        ((data["name"], graph.degree(node_id)) for node_id, data in attraction_nodes),
        key=lambda item: item[1],
        reverse=True,
    )
    return {
        "nodes": graph.number_of_nodes(),
        "edges": graph.number_of_edges(),
        "node_types": node_type_counts,
        "relations": relation_counts,
        "attractions": len(attraction_nodes),
        "top_degree": degree_ranking[:10],
    }


def save_graph(graph: nx.MultiDiGraph, graphml_path: Path, json_path: Path) -> None:
    graphml_path.parent.mkdir(parents=True, exist_ok=True)
    nx.write_graphml(graph, graphml_path)
    payload = nx.node_link_data(graph, edges="links")
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def build_graph_from_file(
    attractions_path: Path,
    near_threshold_km: float = DEFAULT_NEAR_THRESHOLD_KM,
    near_neighbors: int = DEFAULT_NEAR_NEIGHBORS,
) -> nx.MultiDiGraph:
    return build_graph(
        load_attractions(attractions_path),
        near_threshold_km=near_threshold_km,
        near_neighbors=near_neighbors,
    )


def iter_attraction_nodes(graph: nx.MultiDiGraph) -> Iterable[tuple[str, dict]]:
    for node_id, data in graph.nodes(data=True):
        if data.get("node_type") == "attraction":
            yield node_id, data
