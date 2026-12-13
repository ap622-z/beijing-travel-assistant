"""Explore the same set of places as an interactive map or a compact list."""

from __future__ import annotations

from datetime import date
from html import escape

import streamlit as st

from src.kg.queries import arrival_options, available_filters, matching_attraction_ids
from src.planner.route_planner import format_minutes
from src.transit import arrival_choices, transit_label
from src.ui.maps import graph_map
from src.ui.navigation import PICK_LIMIT, show_place, toggle_pick
from src.ui.places import booking_label, photo_path, price_label
from src.visits import is_closed_on, visit_on

CENTRAL = ("东城区", "西城区", "海淀区", "朝阳区")
OPTIONS = ("当日开放", "免费", "免预约", "室内", "亲子", "拍照", "中轴线")
PAGE_SIZE = 9


def _matches(day: dict, wants: list[str]) -> bool:
    if "当日开放" in wants and day["closed"]:
        return False
    if "免费" in wants and day["ticket_price_cny"] != 0:
        return False
    if "免预约" in wants and day["reservation_required"] != "否":
        return False
    if "室内" in wants and day["indoor"] != "室内":
        return False
    if "中轴线" in wants and "中轴线" not in day["tags"].split(";"):
        return False
    audience = set(day["suitable_for"].split(";"))
    if "亲子" in wants and not audience.intersection({"亲子", "家庭"}):
        return False
    if "拍照" in wants and not (audience | set(day["tags"].split(";"))).intersection({"拍照", "摄影"}):
        return False
    return True


def _card(day: dict) -> None:
    key = day["id"]
    picks = st.session_state.get("place_picks", ())
    chosen = key in picks
    hours = day["main_hours"].split("（")[0].replace("-", " – ")
    if day["closed"]:
        hours = "通常闭馆"
    elif day["partial_today"]:
        hours += " · 部分关闭"
    duration = format_minutes(day["recommended_duration_min"])
    with st.container(key=f"browse_card_{key}"):
        st.html(
            f'<div class="listing"><img loading="lazy" src="{photo_path(key)}" alt="">'
            f'<div><small>{escape(day["district"])} · {escape(day["category"])}</small>'
            f'<h3>{escape(day["name"])}</h3><span class="{"alert" if day["closed"] else ""}">'
            f'{hours}</span></div></div>'
            f'<div class="listing-facts"><strong>{price_label(day["ticket_price_cny"])}</strong>'
            f'<span>{booking_label(day["reservation_required"])}</span><span>建议 {duration}</span></div>'
            f'<div class="listing-stop">{escape(transit_label(day))}</div>'
        )
        with st.container(key=f"browse_buttons_{key}", horizontal=True, vertical_alignment="center"):
            st.button("景点详情", key=f"geo_{key}", on_click=show_place, args=(key,), type="tertiary",
                      icon=":material/arrow_forward:", icon_position="right")
            st.button("已选" if chosen else "想去", key=f"wish_{key}", on_click=toggle_pick, args=(key,),
                      disabled=not chosen and len(picks) >= PICK_LIMIT, type="primary" if chosen else "secondary",
                      icon=":material/check:" if chosen else ":material/bookmark_add:")


def _more() -> None:
    st.session_state.browse_limit += PAGE_SIZE


def _list(days: dict[str, dict]) -> None:
    state = st.session_state
    places = sorted(days.values(), key=lambda d: (d["closed"], d["district"], d["ticket_price_cny"], d["name"]))
    result = tuple(d["id"] for d in places)
    if state.get("browse_ids") != result:
        state.browse_limit = PAGE_SIZE
        state.browse_ids = result
    visible = places[:state.browse_limit]
    with st.container(key="browse_results"):
        for pos in range(0, len(visible), 3):
            for item, cell in zip(visible[pos:pos + 3], st.columns(3)):
                with cell:
                    _card(item)
        if count := len(places) - len(visible):
            st.button(f"再看 {min(count, PAGE_SIZE)} 处 · 还有 {count} 处", key="browse_more",
                      width="stretch", on_click=_more, icon=":material/expand_more:")


def _clear_filters() -> None:
    st.session_state.update(map_districts=[], map_categories=[], kg_wants=[], kg_via=None, kg_global_range="全部北京")


def _transit_sort(key: str) -> tuple:
    if key.startswith("地铁") and key.endswith("号线"):
        return 0, int(key[2:-2])
    return (2 if key.endswith("站") else 1), key


def browse_places(graph, records: dict, target: date) -> None:
    filters = available_filters(graph)
    state = st.session_state
    # Native widgets are removed when the visitor inspects a place in detail.
    # Restore their values when returning to the map or to the list.
    for key, value in state.get("geo_settings", {}).items():
        state.setdefault(key, value)
    state.setdefault("kg_global_range", "中心城区")
    state.setdefault("kg_presentation", "地图")
    with st.container(key="geo_filters"):
        area, category, window, view = st.columns([1.14, 1.14, 1.15, .85], vertical_alignment="center")
        districts = area.multiselect("区域", filters["districts"], placeholder="全部区域", key="map_districts",
                                     label_visibility="collapsed")
        categories = category.multiselect("景点类型", filters["categories"], placeholder="全部类型", key="map_categories",
                                          label_visibility="collapsed")
        mode = window.segmented_control(
            "显示范围", ["中心城区", "全部北京"], required=True, width="stretch",
            key="kg_global_range", label_visibility="collapsed", disabled=bool(districts),
        )
        display = view.segmented_control(
            "浏览方式", ["地图", "列表"], required=True, width="stretch",
            key="kg_presentation", label_visibility="collapsed",
        )
    arrivals = arrival_options(graph)
    with st.container(key="geo_options"):
        choices, transport = st.columns([2.7, 1], vertical_alignment="center")
        wants = choices.pills("按参观条件筛选", OPTIONS, selection_mode="multi", key="kg_wants", label_visibility="collapsed")
        via = transport.selectbox(
            "按公共交通筛选", sorted(arrivals, key=_transit_sort), index=None, key="kg_via",
            placeholder="线路或下车站", icon=":material/train:", label_visibility="collapsed",
        )
    state.geo_settings = dict(map_districts=districts, map_categories=categories, kg_global_range=mode,
                              kg_wants=wants, kg_presentation=display, kg_via=via)
    areas = districts or (CENTRAL if mode == "中心城区" else [])
    days = {}
    for node in matching_attraction_ids(graph, areas, categories):
        if via and node not in arrivals[via]:
            continue
        record = records[graph.nodes[node]["attraction_id"]]
        day = {**visit_on(record, target), "closed": is_closed_on(record, target)}
        if via:
            day["transit"] = next(ref for ref in arrival_choices(record) if via in (ref["station"], *ref["lines"]))
        if _matches(day, wants):
            days[node] = day
    if not days:
        st.info("没有同时符合这些条件的景点。可以取消一项要求，或扩大区域。")
        st.button("查看全部景点", key="clear_geo", on_click=_clear_filters, icon=":material/filter_alt_off:")
        return
    if display == "列表":
        st.html(f'<div class="network-title"><strong>共 {len(days)} 处景点</strong>'
                '<span>普通成人门票 · 优先显示当日开放的景点</span></div>')
        _list(days)
        return
    with st.container(key="geo_legend", horizontal=True, vertical_alignment="center"):
        st.html(f'<div class="network-title"><strong>共 {len(days)} 处景点</strong>'
                '<span><i class="legend-red"></i>推荐搭配<i class="legend-jade"></i>地理邻近</span></div>')
        labels = st.toggle("显示名称", value=True, key="kg_global_labels")
    graph_map(graph, days, labels)
    st.caption("点击地标查看当天开放时间和票价，点数字展开附近的景点。开放安排以场馆公告为准。")
