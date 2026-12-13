"""PyVis rendering for the Beijing tourism knowledge graph."""

from __future__ import annotations

import html as html_lib
import json
import math
from pathlib import Path
from typing import Iterable

import networkx as nx
import plotly.graph_objects as go
from pyvis.network import Network

from src.kg.queries import matching_attraction_ids
from src.kg.schema import NODE_TYPES, RELATIONS

PAPER = "#F3EFE6"
INK = "#1C1C1A"
INK_LIGHT = "#4A4A45"
INK_MUTED = "#7A786F"
SEAL_RED = "#A63A2B"


def _node_tooltip(data: dict) -> str:
    node_type = data.get("node_type", "")
    title = html_lib.escape(str(data.get("name", "")))
    if node_type == "attraction":
        rows = [
            f"类型：{html_lib.escape(str(data.get('category', '')))}",
            f"区域：{html_lib.escape(str(data.get('district', '')))}",
            f"门票：{html_lib.escape(str(data.get('price_text', '待核实')))}",
            f"建议游览：{data.get('recommended_duration_min', 0)} 分钟",
            f"开放：{html_lib.escape(str(data.get('open_hours', '')))}",
            f"标签：{html_lib.escape(str(data.get('tags', '')))}",
        ]
        if data.get("data_note"):
            rows.append(f"备注：{html_lib.escape(str(data['data_note']))}")
        return f"<b>{title}</b><br>" + "<br>".join(rows)
    return f"<b>{title}</b><br>节点类型：{html_lib.escape(NODE_TYPES.get(node_type, {}).get('label', node_type))}"


def _node_style(data: dict, degree: int) -> dict:
    node_type = data.get("node_type", "")
    config = NODE_TYPES.get(node_type, {"color": INK_MUTED, "shape": "dot", "size": 10})
    if node_type == "attraction":
        size = 20 + min(degree * 1.6, 18)
        font_size = 15
    elif node_type in {"district", "category"}:
        size = 16 + min(degree * 0.7, 12)
        font_size = 13
    else:
        size = 8 + min(degree * 0.4, 6)
        font_size = 11
    return {
        "color": config["color"],
        "shape": config["shape"],
        "size": size,
        "font_size": font_size,
    }


def build_pyvis_html(
    graph: nx.MultiDiGraph,
    height: str = "760px",
    width: str = "100%",
    physics: bool = True,
    show_detail_labels: bool = False,
    center_node: str | None = None,
) -> str:
    net = Network(
        height=height,
        width=width,
        directed=True,
        bgcolor=PAPER,
        cdn_resources="in_line",
    )
    options = {
        "physics": {
            "enabled": physics,
            "stabilization": {
                "enabled": True,
                "iterations": 250,
                "updateInterval": 25,
                "fit": True,
            },
            "barnesHut": {
                "gravitationalConstant": -14000,
                "centralGravity": 0.35,
                "springLength": 170,
                "springConstant": 0.035,
                "damping": 0.1,
                "avoidOverlap": 0.15,
            },
        },
        "interaction": {
            "hover": True,
            "tooltipDelay": 120,
            "navigationButtons": True,
            "keyboard": True,
            "multiselect": True,
        },
        "nodes": {
            "borderWidth": 1.5,
            "font": {
                "face": "Microsoft YaHei",
                "size": 14,
                "strokeWidth": 3,
                "strokeColor": PAPER,
            },
        },
        "edges": {
            "smooth": {"enabled": True, "type": "continuous", "roundness": 0.25},
            "selectionWidth": 2,
        },
    }
    net.set_options(json.dumps(options, ensure_ascii=False))

    for node_id, data in graph.nodes(data=True):
        node_type = data.get("node_type", "")
        style = _node_style(data, graph.degree(node_id))
        label = str(data.get("name", node_id))
        if node_type in {"tag", "suitable", "indoor"} and not show_detail_labels:
            label = ""
        border_width = 1.5
        if node_id == center_node:
            style["size"] += 12
            style["font_size"] = 17
            border_width = 3
        net.add_node(
            node_id,
            label=label,
            title=_node_tooltip(data),
            color=style["color"],
            shape=style["shape"],
            size=style["size"],
            borderWidth=border_width,
            font={
                "size": style["font_size"],
                "face": "Microsoft YaHei",
                "color": INK,
                "strokeWidth": 3,
                "strokeColor": PAPER,
            },
        )

    for source, target, key, data in graph.edges(keys=True, data=True):
        relation = data.get("relation", "")
        config = RELATIONS.get(relation, {"color": "#B9B2A4", "dashes": False, "label": relation})
        net.add_edge(
            source,
            target,
            title=config["label"],
            color=config["color"],
            dashes=config["dashes"],
            width=1.2,
            arrows="to",
            smooth={"enabled": True, "type": "continuous", "roundness": 0.25},
        )

    html = net.generate_html()
    html = html.replace("</head>", _style_block() + "</head>")
    html = html.replace("<body>", "<body>" + _legend_block(), 1)
    return html


def _style_block() -> str:
    return f"""
<style>
  html, body {{
    margin: 0;
    padding: 0;
    background: {PAPER} !important;
    font-family: "Microsoft YaHei", "PingFang SC", "Noto Sans SC", sans-serif;
  }}
  .card {{
    background: {PAPER} !important;
    border: none !important;
    box-shadow: none !important;
    margin: 0 !important;
  }}
  .card-body {{
    padding: 0 !important;
  }}
  #mynetwork {{
    background: {PAPER} !important;
  }}
  .kg-legend {{
    position: absolute;
    top: 16px;
    left: 16px;
    z-index: 20;
    padding: 12px 14px;
    background: rgba(243, 239, 230, 0.92);
    border: 1px solid rgba(28, 28, 26, 0.14);
    border-radius: 10px;
    color: {INK};
    font-size: 12px;
    line-height: 1.8;
    pointer-events: none;
    box-shadow: 0 4px 16px rgba(28, 28, 26, 0.08);
  }}
  .kg-legend-title {{
    font-size: 13px;
    font-weight: 600;
    margin-bottom: 4px;
  }}
  .kg-legend-row {{
    display: flex;
    align-items: center;
    gap: 8px;
    white-space: nowrap;
  }}
  .kg-legend-dot {{
    width: 10px;
    height: 10px;
    border-radius: 50%;
    display: inline-block;
  }}
  .kg-legend-line {{
    width: 18px;
    height: 2px;
    display: inline-block;
  }}
  .kg-legend-line.dashed {{
    background: repeating-linear-gradient(90deg, {SEAL_RED} 0 4px, transparent 4px 7px) !important;
  }}
  .kg-hint {{
    position: absolute;
    right: 16px;
    bottom: 16px;
    z-index: 20;
    padding: 6px 10px;
    background: rgba(243, 239, 230, 0.92);
    border: 1px solid rgba(28, 28, 26, 0.12);
    border-radius: 8px;
    color: {INK_MUTED};
    font-size: 12px;
    pointer-events: none;
  }}
</style>
"""


def _legend_block() -> str:
    return """
<div class="kg-legend">
  <div class="kg-legend-title">图例</div>
  <div class="kg-legend-row"><span class="kg-legend-dot" style="background:#A63A2B"></span>景点</div>
  <div class="kg-legend-row"><span class="kg-legend-dot" style="background:#1C1C1A"></span>区域</div>
  <div class="kg-legend-row"><span class="kg-legend-dot" style="background:#6E7B73"></span>类型</div>
  <div class="kg-legend-row"><span class="kg-legend-dot" style="background:#8FA6A3"></span>标签</div>
  <div class="kg-legend-row"><span class="kg-legend-dot" style="background:#B08A4F"></span>适宜人群</div>
  <div class="kg-legend-row"><span class="kg-legend-line" style="background:#8FA6A3"></span>邻近</div>
  <div class="kg-legend-row"><span class="kg-legend-line dashed"></span>推荐组合</div>
</div>
<div class="kg-hint">拖拽节点 · 滚轮缩放 · 悬停查看详情</div>
"""


DISTRICT_COLORS = {
    "东城区": "#A63A2B",
    "西城区": "#6E7B73",
    "海淀区": "#8FA6A3",
    "朝阳区": "#B08A4F",
    "延庆区": "#7A786F",
    "怀柔区": "#9B7B6A",
    "昌平区": "#5F6F65",
}


def build_global_plotly_figure(
    graph: nx.MultiDiGraph,
    districts: Iterable[str] | None = None,
    categories: Iterable[str] | None = None,
    show_labels: bool = True,
    focus_center: bool = True,
) -> go.Figure:
    """Draw a spatially meaningful global view using real WGS-84 coordinates."""
    selected = matching_attraction_ids(graph, districts, categories)
    nodes = [
        (node_id, data)
        for node_id, data in graph.nodes(data=True)
        if node_id in selected and data.get("node_type") == "attraction"
    ]
    figure = go.Figure()
    if not nodes:
        figure.update_layout(
            paper_bgcolor=PAPER,
            plot_bgcolor=PAPER,
            height=420,
            annotations=[
                dict(
                    text="当前筛选条件下没有景点",
                    x=0.5,
                    y=0.5,
                    xref="paper",
                    yref="paper",
                    showarrow=False,
                    font=dict(family="Microsoft YaHei", size=14, color=INK_MUTED),
                )
            ],
            xaxis=dict(visible=False),
            yaxis=dict(visible=False),
        )
        return figure

    mean_lat = sum(float(data["lat"]) for _, data in nodes) / len(nodes)
    cos_lat = math.cos(math.radians(mean_lat))
    positions = {
        node_id: (float(data["lng"]) * cos_lat, float(data["lat"]))
        for node_id, data in nodes
    }

    for relation, color, dash, name in (
        ("NEAR", "#8FA6A3", "dot", "邻近"),
        ("RECOMMEND_WITH", SEAL_RED, "dash", "推荐组合"),
    ):
        segment_x: list[float | None] = []
        segment_y: list[float | None] = []
        seen: set[frozenset[str]] = set()
        for source, target, data in graph.edges(data=True):
            if data.get("relation") != relation:
                continue
            if source not in selected or target not in selected:
                continue
            pair = frozenset((source, target))
            if pair in seen:
                continue
            seen.add(pair)
            x1, y1 = positions[source]
            x2, y2 = positions[target]
            segment_x.extend([x1, x2, None])
            segment_y.extend([y1, y2, None])
        if segment_x:
            figure.add_trace(
                go.Scatter(
                    x=segment_x,
                    y=segment_y,
                    mode="lines",
                    line=dict(color=color, width=1, dash=dash),
                    hoverinfo="skip",
                    name=name,
                    showlegend=True,
                )
            )

    grouped: dict[str, list[tuple[str, dict]]] = {}
    for node_id, data in nodes:
        grouped.setdefault(data.get("district", "其他"), []).append((node_id, data))

    for district, items in sorted(grouped.items()):
        figure.add_trace(
            go.Scatter(
                x=[positions[node_id][0] for node_id, _ in items],
                y=[positions[node_id][1] for node_id, _ in items],
                mode="markers+text",
                text=[data["name"] if show_labels else "" for _, data in items],
                hovertext=[data["name"] for _, data in items],
                textposition="top center",
                textfont=dict(size=10, family="Microsoft YaHei", color=INK),
                marker=dict(
                    size=[
                        9 + min(graph.degree(node_id) * 0.45, 7)
                        for node_id, _ in items
                    ],
                    color=DISTRICT_COLORS.get(district, INK_MUTED),
                    line=dict(color=PAPER, width=1.5),
                ),
                customdata=[
                    [
                        data.get("category", ""),
                        data.get("district", ""),
                        data.get("price_text", "待核实"),
                        data.get("recommended_duration_min", 0),
                        data.get("open_hours", ""),
                        data.get("tags", ""),
                    ]
                    for _, data in items
                ],
                hovertemplate=(
                    "<b>%{hovertext}</b><br>"
                    "类型：%{customdata[0]}<br>"
                    "区域：%{customdata[1]}<br>"
                    "门票：%{customdata[2]}<br>"
                    "建议游览：%{customdata[3]} 分钟<br>"
                    "开放：%{customdata[4]}<br>"
                    "标签：%{customdata[5]}<extra></extra>"
                ),
                name=district,
            )
        )

    x_range = None
    y_range = None
    if focus_center and not districts:
        central = [
            positions[node_id]
            for node_id, data in nodes
            if data.get("district") in {"东城区", "西城区", "海淀区", "朝阳区"}
        ]
        if central:
            xs = [point[0] for point in central]
            ys = [point[1] for point in central]
            x_pad = (max(xs) - min(xs)) * 0.12 + 0.01
            y_pad = (max(ys) - min(ys)) * 0.12 + 0.01
            x_range = [min(xs) - x_pad, max(xs) + x_pad]
            y_range = [min(ys) - y_pad, max(ys) + y_pad]

    figure.update_layout(
        paper_bgcolor=PAPER,
        plot_bgcolor=PAPER,
        height=640,
        margin=dict(l=10, r=10, t=8, b=10),
        font=dict(family="Microsoft YaHei", color=INK, size=11),
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.02,
            x=0,
            bgcolor="rgba(243, 239, 230, 0.82)",
            font=dict(size=10, color=INK_LIGHT),
        ),
        hoverlabel=dict(
            bgcolor=PAPER,
            bordercolor="rgba(28, 28, 26, 0.16)",
            font=dict(family="Microsoft YaHei", size=12, color=INK),
        ),
        hovermode="closest",
        dragmode="pan",
        uirevision="beijing-kg",
        xaxis=dict(
            visible=False,
            scaleanchor="y",
            scaleratio=1,
            fixedrange=False,
            range=x_range,
        ),
        yaxis=dict(visible=False, fixedrange=False, range=y_range),
    )
    return figure


def write_pyvis_html(
    graph: nx.MultiDiGraph,
    path: Path,
    height: str = "760px",
    physics: bool = True,
    show_detail_labels: bool = False,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        build_pyvis_html(
            graph,
            height=height,
            physics=physics,
            show_detail_labels=show_detail_labels,
        ),
        encoding="utf-8",
    )
    return path