"""Explore the knowledge graph through a selected place or a geographic view."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from html import escape
from pathlib import Path

import streamlit as st

from config import settings
from src.kg.builder import build_graph, graph_stats
from src.kg.queries import nearby_attractions, node_detail
from src.kg.schema import RELATIONS, attraction_node_id
from src.planner.route_planner import format_distance, format_minutes
from src.rag.knowledge import load_intros, reviewed_intro
from src.transit import transit_options
from src.ui.navigation import PICK_LIMIT, ask_about, plan_together, show_place, start_here, toggle_pick
from src.ui.places import booking_label, month_day, photo_path, price_label, source_links
from src.ui.services import cached_attractions
from src.ui.theme import render_page_header
from src.ui.views.browse import browse_places
from src.visits import booking_guide, is_closed_on, visit_on

COMPONENTS = Path(__file__).resolve().parents[1] / "components"
LOCAL = "景点局部图"
GLOBAL = "全局关系图"
_diagram = st.components.v2.component(
    "beijing_relationships",
    html=(COMPONENTS / "graph.html").read_text(encoding="utf-8"),
    css=(COMPONENTS / "graph.css").read_text(encoding="utf-8"),
    js=(COMPONENTS / "graph.js").read_text(encoding="utf-8"),
)


@st.cache_resource(show_spinner=False)
def _load_graph():
    attractions = cached_attractions()
    graph = build_graph(attractions)
    return graph, graph_stats(graph), {r["id"]: r for r in attractions}, load_intros()


def _picked_places(records: dict, target: date) -> None:
    picks = st.session_state.get("place_picks", ())
    if not picks:
        return
    via = (st.session_state.get("kg_via") or "") if st.session_state.kg_view_mode == GLOBAL else ""
    with st.container(key="picked_strip", horizontal=True, vertical_alignment="center"):
        st.html(f'<span class="picked-title">想去 · {len(picks)} / {PICK_LIMIT}</span>')
        for key in picks:
            st.button(records[key]["name"], key=f"unpick_{key}", icon=":material/close:", icon_position="right",
                      on_click=toggle_pick, args=(key,))
        st.button("一起规划", type="primary", key="plan_picks", icon=":material/route:",
                  on_click=plan_together, args=(picks, target.isoformat(), via))


def _venue(record: dict, intro: dict, target: date) -> None:
    key = record["id"]
    day = visit_on(record, target)
    closed = is_closed_on(record, target)
    hours = "通常闭馆" if closed else day["main_hours"]
    inner = day.get("core_today", "")
    inner_line = f'<div class="inner-hours">{escape(inner)}</div>' if inner and not closed else ""
    price = price_label(day["ticket_price_cny"])
    ticket_label = record.get("ticket_label") or ("成人大门票" if day.get("combo_price") else "成人门票")
    summary = reviewed_intro(record, intro)
    description = summary["intro"]
    highlights = " · ".join(summary["highlights"].split(";")[:4])
    if day.get("partial_today") and record.get("route_sights"):
        highlights = record["route_sights"].replace(";", " · ")
    with st.container(key="venue"):
        picks = st.session_state.get("place_picks", ())
        chosen = key in picks
        with st.container(key="venue_cover"):
            st.html(
                f'<div class="venue-photo"><img src="{photo_path(key)}" alt="{escape(record["name"])}">'
                f'<div><span>{record["district"]}　·　{record["category"]}　·　{record["indoor"]}</span>'
                f'<h2>{escape(record["name"])}</h2></div></div>'
            )
            st.button("已选" if chosen else "想去", key="pick_venue",
                      icon=":material/check:" if chosen else ":material/bookmark_add:",
                      type="primary" if chosen else "secondary", disabled=not chosen and len(picks) >= PICK_LIMIT,
                      on_click=toggle_pick, args=(key,))
        st.html(
            f'<div class="venue-copy"><p>{escape(description)}</p>'
            f'<div class="highlights">{escape(highlights)}</div>'
            '<div class="visit-row">'
            f'<div><small>{escape(ticket_label)}</small><strong>{price}</strong></div>'
            f'<div><small>建议停留</small><strong>{format_minutes(record["recommended_duration_min"])}</strong></div>'
            f'<div><small>入场要求</small><strong>{booking_label(record["reservation_required"])}</strong></div></div>'
            f'<div class="venue-line"><b>{month_day(target)}</b> <span class="{"holiday" if closed else ""}">{hours}</span></div>'
            f'{inner_line}<div class="venue-line"><b>地址</b><span>{escape(record["address"])}</span></div>'
            + (f'<div class="venue-line"><b>交通</b><span>{"<br>".join(map(escape, transit_options(record)))}</span></div>'
               if record.get("transit") else "")
            + (f'<div class="venue-line"><b>到访</b><span>{escape(record["access_note"])}</span></div>'
               if record.get("access_note") and "地铁" not in record["access_note"] else "")
            + (f'<p class="venue-note">{escape(day["visit_note"])}</p>' if day.get("visit_note") else "")
            + '</div>'
        )
        with st.container(horizontal=True, key="venue_actions"):
            st.button("设为行程首站", type="primary", icon=":material/flag:",
                      on_click=start_here, args=(key, target.isoformat()))
            st.button("问一问", icon=":material/chat_bubble:", on_click=ask_about, args=(key, target))
        with st.expander("全年时段、票价与资料来源"):
            st.write(record["open_hours"])
            st.write(record["price_text"])
            if (guide := record.get("booking")) and not closed:
                st.markdown(f"{booking_guide(record, target)}。[官方预约指引 ↗]({guide['url']})")
            if record.get("visit_note") and record["visit_note"] != day.get("visit_note"):
                st.caption(record["visit_note"])
            if record["closed_days"]:
                st.caption(f'{record["closed_days"]}通常闭馆，节假日安排请查看场馆公告。')
            st.caption(f'常规参观规则核对至 {record["snapshot_date"]}。简介和看点由项目组整理。')
            if record["data_note"]:
                st.caption(record["data_note"])
            st.html(source_links(record["source_urls"], limit=6))


def _select_view(key: str) -> None:
    st.session_state.kg_view_mode = st.session_state[key]


def _diagram_selected(choices: set[str], stations: list[str]) -> None:
    event = st.session_state.get("relations")
    value = event.get("pick") if event else None
    if value in choices:
        show_place(value)
    elif value in {f"via:{name}" for name in stations}:
        station = value[4:]
        st.session_state.kg_view_mode = GLOBAL
        st.session_state.geo_settings = dict(map_districts=[], map_categories=[], kg_wants=[], kg_via=station,
                                             kg_presentation="列表", kg_global_range="全部北京")


def _local_view(graph, records, intros, visit_day: date) -> None:
    state = st.session_state
    focus = state.pop("graph_focus", None)
    if focus in records:
        state.kg_ego_center = focus
    if state.get("kg_ego_center") not in records:
        state.kg_ego_center = state.get("last_place", "gugong")
    names = {}
    for key, record in records.items():
        extras = [a for a in record["aliases"].split(";") if a not in record["name"]]
        names[key] = f"{record['name']} · {record['district']}" + (" · " + " / ".join(extras) if extras else "")
    with st.container(key="graph_selector"):
        select, labels = st.columns([3, 1], vertical_alignment="center")
        key = select.selectbox(
            "选择中心景点", names.keys(), format_func=names.get, key="kg_ego_center",
            icon=":material/search:", label_visibility="collapsed",
        )
        show_labels = labels.toggle("显示关系标签", key="graph_labels", value=True)
    state.last_place = key
    node_id = attraction_node_id(key)
    record = records[key]
    properties = defaultdict(list)
    for n in node_detail(graph, node_id)["neighbors"]:
        if n["node_type"] != "attraction":
            properties[n["node_type"]].append(n["name"])
    peers = []
    for neighbor in nearby_attractions(graph, node_id, limit=8):
        target = graph.nodes[neighbor["node_id"]]
        place_id = target["attraction_id"]
        on_day = visit_on(records[place_id], visit_day)
        status = "通常闭馆" if is_closed_on(on_day, visit_day) else on_day["main_hours"]
        peers.append({
            "name": target["name"], "id": place_id, "photo": photo_path(place_id),
            "distance": format_distance(neighbor["distance_km"]),
            "why": neighbor["reason"], "details": f'{month_day(visit_day)} · {price_label(on_day["ticket_price_cny"])} · {status}',
            "suggested": "RECOMMEND_WITH" in neighbor["relations"],
        })

    info, visual = st.columns([1, 1.45], gap="medium")
    with info:
        _venue(record, intros.get(key, {}), visit_day)
    with visual, st.container(key="network"):
        st.html(
            '<div class="network-title"><strong>景点关系</strong><span>'
            '<i class="legend-red"></i>推荐搭配<i class="legend-jade"></i>地理邻近</span></div>'
        )
        _diagram(
            key="relations",
            data={"name": record["name"], "id": key, "photo": photo_path(key),
                  "properties": dict(properties), "peers": peers, "labels": show_labels},
            on_pick_change=lambda: _diagram_selected({p["id"] for p in peers}, properties.get("station", [])),
            height="content",
        )
        if peers:
            st.caption("点击景点切换中心，点下车站查看同站可达的景点。这里按景点位置估算直线距离，行程优先按出入口计算。")
        else:
            st.caption("当前资料中没有相邻或推荐组合，可通过全局关系图查看其他景点。")


def _stats(stats: dict) -> None:
    with st.expander(
        f'图谱统计 · {stats["nodes"]} 个节点，{stats["edges"]} 条关系', on_change="rerun", key="graph_stats",
    ) as panel:
        if not panel.open:
            return
        left, right = st.columns(2, gap="large")
        relations = sorted(stats["relations"].items(), key=lambda item: item[1], reverse=True)
        with left:
            st.markdown("**关系类型分布**")
            st.dataframe([{"关系": RELATIONS[k]["label"], "边数": v} for k, v in relations],
                         width="stretch", hide_index=True)
        with right:
            st.markdown("**连接最多的 10 个景点**")
            st.dataframe([{"景点": name, "度数": degree} for name, degree in stats["top_degree"]],
                         width="stretch", hide_index=True)
        st.caption("度数为入边和出边之和。双向邻近和推荐关系分别计入两个方向。")


def render_graph_page() -> None:
    graph, stats, records, intros = _load_graph()
    state = st.session_state
    today = settings.beijing_now().date()
    latest = today + timedelta(days=30)
    saved = state.get("route_plan")
    request = state.get("route_draft") or (saved.request if saved else None)
    default_day = request.plan_date if request else today
    if not state.get("kg_visit") or not today <= state.kg_visit <= latest:
        state.kg_visit = max(today, min(latest, state.get("browse_on") or default_day))
    with st.container(key="graph_heading"):
        title, calendar, view = st.columns([2, .86, 1.25], vertical_alignment="center")
        target = calendar.date_input(
            "参观日期", value=None, min_value=today, max_value=latest, key="kg_visit",
            format="YYYY/MM/DD", label_visibility="collapsed",
        ) or today
        if target != default_day or state.get("browse_on"):
            state.browse_on = target
        with title:
            render_page_header("景点图谱", f"{month_day(target)} · 探索 {len(records)} 处景点，选出想去的地方。")
        mode = state.setdefault("kg_view_mode", LOCAL)
        key = "graph_view_local" if mode == LOCAL else "graph_view_global"
        view.segmented_control(
            "图谱视图", [LOCAL, GLOBAL], key=key, default=mode, required=True,
            label_visibility="collapsed", width="stretch", on_change=_select_view, args=(key,),
        )
    _picked_places(records, target)
    if mode == GLOBAL:
        browse_places(graph, records, target)
    else:
        _local_view(graph, records, intros, target)
    _stats(stats)
