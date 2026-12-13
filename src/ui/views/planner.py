"""A day in Beijing, with a live preview and reversible, single-stop edits."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from html import escape

import streamlit as st

from config import settings
from src.planner.directions import Directions, route_directions
from src.planner.export import plan_to_csv, plan_to_markdown
from src.planner.route_planner import (
    RoutePlan, RoutePlanner, RouteStop, clock, format_distance, format_minutes, plan_to_dataframe_rows, visit_tips,
    transit_filter,
)
from src.transit import STATION_NAMES
from src.ui.itinerary import itinerary_html
from src.ui.maps import route_map
from src.ui.navigation import ask_about, navigate, show_place
from src.ui.places import booking_label, direction_link, month_day, photo_path, price_label, source_links, stop_links
from src.ui.poster import font_pair, itinerary_png
from src.ui.services import cached_attractions, cached_weather
from src.ui.views.route_editor import edit_route, initial_request, plan_notices, restore_plan, save_plan
from src.ui.views.sequence import sequence_button
from src.visits import booking_slot, booking_window, is_closed_on
from src.weather.client import WeatherDay, WeatherError, WeatherReport, day_for, fetch_weather


@st.dialog("换一站", width="medium")
def _swap_dialog(planner: RoutePlanner, plan: RoutePlan, place_id: str) -> None:
    position, current = next((i, s) for i, s in enumerate(plan.attraction_stops) if s.attraction["id"] == place_id)
    st.write(f"替换第 {position + 1} 站「{current.name}」。其他景点和顺序保留，时间会重新计算。")
    if current.attraction.get("entry_window") or place_id in dict(plan.request.visit_minutes):
        st.caption("仅为这一站指定的入场时段和停留时长会随替换一起移除。")
    choices = planner.replacements(plan, place_id)
    if not choices:
        st.info("当前日期、区域、时长和预算下，没有合适的替换景点。可以修改行程条件后再试。")
        return
    for trial in choices:
        stop = trial.attraction_stops[position]
        data = stop.attraction
        delta = trial.total_ticket - plan.total_ticket
        diff = "票价不变" if not delta else f"总票价 {delta:+d} 元"
        detail, action = st.columns([3.5, 1], vertical_alignment="center")
        with detail:
            st.html(
                f'<div class="swap"><img src="{photo_path(data["id"])}" alt="">'
                f'<div><b>{escape(stop.name)}</b>'
                f'<span>{clock(stop.arrival)} – {clock(stop.departure)} · {price_label(stop.ticket)} · '
                f'{booking_label(data["reservation_required"])}</span>'
                f'<small>{diff} · 行程 {clock(trial.stops[-1].departure)} 结束</small></div></div>'
            )
        if action.button("换成这站", key=f"replace_{data['id']}", width="stretch"):
            save_plan(trial, undo=True)
            st.session_state.route_flash = f"已把{current.name}换成{stop.name}"
            st.rerun()


def _saved_file(plan: RoutePlan, *, image: bool = False) -> bytes:
    """Read the freshest available local forecast when the file is requested."""
    try:
        report = fetch_weather(cache_only=True)
    except WeatherError:
        report = None
    day = day_for(report, plan.request.plan_date)
    stale = bool(report and report.stale)
    if image:
        return itinerary_png(plan, None if stale else day)
    return itinerary_html(plan, day, stale=stale).encode("utf-8")


def _download_card(plan: RoutePlan) -> None:
    if font_pair():
        st.download_button(
            "行程长图", key="save_image", icon=":material/image:", width="stretch",
            file_name=f"北京一日游_{plan.request.plan_date.isoformat()}.png", mime="image/png",
            data=lambda: _saved_file(plan, image=True), on_click="ignore",
            help="原始 PNG 可重新导入编辑。只保存路线与已选项目，不包含预算或聊天记录。",
        )
    st.download_button(
        "随身行程", key="save_card", icon=":material/download:", width="stretch",
        file_name=f"漫游北京_{plan.request.plan_date.isoformat()}.html", mime="text/html",
        data=lambda: _saved_file(plan), on_click="ignore",
        help="下载可离线查看的网页，含图片、时间、地址和预约提醒。原始 HTML 可重新导入编辑。",
    )


def _heading(plan: RoutePlan) -> None:
    req = plan.request
    left, right = st.columns([1.28, 1] if font_pair() else [2.5, 1.3], vertical_alignment="center")
    left.html(
        f'<div class="page-head result-head"><h1>{month_day(req.plan_date)} <i></i> 北京一日游</h1>'
        f'<p class="trip-line"><span>{clock(plan.start_dt)} 从{escape(plan.start_name)}出发</span>'
        f'<span>{req.pace}节奏</span>'
        + ("<span>室内优先</span>" if req.prefer_indoor and all(f.label != "只去室内" for f in req.filters) else "")
        + "".join(f"<span>{escape(f.label)}</span>" for f in req.filters)
        + f'<span>可用 {format_minutes(req.duration_min)}</span></p></div>'
    )
    with right, st.container(horizontal=True, key="trip_actions", vertical_alignment="center", gap="small"):
        st.button("修改条件", key="edit_trip", icon=":material/tune:", width="stretch",
                  on_click=st.session_state.update, args=({"route_edit": True, "route_reset": True},))
        _download_card(plan)
    info = [
        ("游览景点", f"{len(plan.attraction_stops)} 处", "attractions"),
        ("门票合计", f"{plan.total_ticket} 元", "price"),
        ("剩余预算", f"{plan.leftover_budget} 元", "budget"),
        ("已安排", format_minutes(plan.used_minutes), "duration"),
        (plan.finish_label, clock(plan.stops[-1].departure), "finish"),
    ]
    st.html('<div class="trip-totals">' + "".join(
        f'<div class="summary-{key}"><span>{caption}</span><strong>{amount}</strong></div>'
        for caption, amount, key in info
    ) + "</div>")
    flash = st.session_state.pop("route_flash", "")
    if st.session_state.get("prior_plan"):
        with st.container(horizontal=True, key="change_notice", vertical_alignment="center"):
            st.html(f'<span>{escape(flash or "已更新行程")}</span>')
            st.button("撤销", type="tertiary", icon=":material/undo:", on_click=restore_plan)
    elif flash:
        st.toast(flash)
    plan_notices(plan)


def _change_ticket(plan: RoutePlan, stop: RouteStop) -> None:
    updated = plan.change_ticket(stop.attraction["id"])
    name = "大门票" if stop.uses_combo else stop.attraction["combo_name"]
    save_plan(updated, undo=True)
    st.session_state.route_flash = f"{stop.name}已改按{name}估算，路线与时间不变"


@st.dialog("选择参观项目", width="small")
def _extra_dialog(plan: RoutePlan, stop: RouteStop) -> None:
    place = stop.attraction
    key = place["id"]
    items = {item["name"]: item["price"] for item in place["ticket_options"]}
    st.markdown(f"**{stop.name}**　当前 {stop.ticket} 元 / 人")
    if place.get("options_include_entry"):
        st.caption(f"仅参观展厅为 {place['ticket_price_cny']} 元。选任一剧场即含当日展厅，请另核实放映时间和余票。")
    else:
        st.caption(f"大门票 {place['ticket_price_cny']} 元。可把以下项目加进门票预算。")
    selected = st.pills("另选项目", list(items), selection_mode="multi", label_visibility="collapsed",
                        default=list(stop.extra.names) if stop.extra else [], key=f"extras_{key}",
                        format_func=lambda name: f"{name}  {items[name]} 元")
    try:
        updated = plan.change_extras(key, tuple(selected))
    except ValueError as exc:
        st.warning(str(exc))
        return
    delta = updated.total_ticket - plan.total_ticket
    st.write(f"本站 **{stop.ticket + delta} 元**　·　全程 **{updated.total_ticket} 元**　·　预算还剩 {updated.leftover_budget} 元")
    if st.button("更新行程费用", type="primary", width="stretch", disabled=updated.request == plan.request):
        save_plan(updated, undo=True)
        st.session_state.route_flash = f"{stop.name}费用已更新，原有顺序和时间不变"
        st.rerun()


def _bookings(plan: RoutePlan) -> None:
    stops = [s for s in plan.attraction_stops if s.attraction.get("booking")]
    if not stops:
        return
    names = "、".join(stop.name for stop in stops)
    summary = names if len(names) <= 15 else f"{len(stops)} 处景点"
    label = "须提前预约" if all(s.attraction["reservation_required"] == "必须" for s in stops) else "预约与购票"
    with st.expander(f"{label} · {summary}", key="booking_list", icon=":material/event:"):
        for stop in stops:
            place = stop.attraction
            guide = place["booking"]
            window = booking_window(place, plan.request.plan_date)
            slot = booking_slot(place, stop.arrival)
            st.html(
                f'<div class="booking-row"><img src="{photo_path(place["id"])}" alt="">'
                f'<div><b>{escape(stop.name)}</b><span>预计 {clock(stop.arrival)} 到达</span>'
                f'<small>{escape(window)} · {escape(guide["channel"])}</small>'
                + (f'<small class="booking-slot">{escape(slot)}</small>' if slot else "")
                + f'</div><a href="{escape(guide["url"])}" target="_blank" rel="noopener noreferrer">官方指引 ↗</a></div>'
            )
        st.caption("按个人常规预约规则推算，未查询余票。预约成功后请以回执上的日期和时段为准。")


def _tickets(plan: RoutePlan) -> None:
    choices = [s for s in plan.attraction_stops if s.attraction.get("combo_price") or s.attraction.get("ticket_options")]
    if not choices:
        return
    count = sum(stop.uses_combo or bool(stop.extra) for stop in choices)
    summary = f"已调整 {count} 处" if count else f"{len(choices)} 处可选"
    with st.expander(f"对比票型与费用 · {summary}", key="ticket_options"):
        for stop in choices:
            place = stop.attraction
            if variants := place.get("ticket_options"):
                detail = "　".join(f'{item["name"]} ¥{item["price"]}' for item in variants)
                with st.container(horizontal=True, key=f"fare_{place['id']}", vertical_alignment="center"):
                    st.html(
                        f'<div class="fare"><b>{escape(stop.name)}</b> '
                        f'<span>{escape(stop.ticket_kind or "大门票")} ¥{stop.ticket}</span>'
                        f'<small>{escape(detail)}</small></div>'
                    )
                    if st.button("选择项目", key=f"extra_{place['id']}"):
                        _extra_dialog(plan, stop)
                continue
            package = place["combo_name"]
            base, full = place["ticket_price_cny"], place["combo_price"]
            difference = full - base
            target = "大门票" if stop.uses_combo else package
            change = -difference if stop.uses_combo else difference
            note = stop.combo_unavailable
            if not note and change > plan.leftover_budget:
                note = f"超出预算 {change - plan.leftover_budget} 元，可在「修改条件」中提高门票预算"
            with st.container(horizontal=True, key=f"fare_{place['id']}", vertical_alignment="center"):
                st.html(
                    f'<div class="fare"><b>{escape(stop.name)}</b> <span>{escape(stop.ticket_kind)} ¥{stop.ticket}</span>'
                    f'<small>大门票 ¥{base}　{package} ¥{full}，{escape(place["combo_includes"])}</small>'
                    + (f'<small class="fare-hint">{escape(note)}</small>' if note else "") + '</div>'
                )
                if not note:
                    st.button(f"改计{target}　{change:+d} 元", key=f"ticket_{place['id']}",
                              on_click=_change_ticket, args=(plan, stop))
        st.caption("只调整普通成人门票估算，不改变时间和景点。实际可购票型与开放区域以官方公告为准。")


def _movement(stop: RouteStop, directions: Directions | None) -> None:
    values = []
    if stop.buffer_minutes:
        values.append(f"缓冲 {stop.buffer_minutes} 分钟")
    if stop.travel_minutes:
        values.append(f"路上约 {format_minutes(stop.travel_minutes)}")
        values.append(f"直线 {format_distance(stop.distance_km)}")
    if stop.wait_minutes:
        values.append(f"等候 {stop.wait_minutes} 分钟")
    if values:
        st.html('<div class="transfer"><i></i><span>' + " · ".join(values)
                + "</span>" + direction_link(directions) + "</div>")


def _timeline(plan: RoutePlan, planner: RoutePlanner) -> None:
    with st.container(horizontal=True, key="timeline_start", vertical_alignment="center"):
        st.html(f'<div class="journey-origin"><b></b><strong>{clock(plan.start_dt)}</strong> {escape(plan.start_name)}出发</div>')
        sequence_button(planner, plan)
    number = 0
    directions = route_directions(plan)
    for stop in plan.stops:
        _movement(stop, directions.get(stop.order))
        if stop.is_return:
            continue
        data = stop.attraction
        period = f"{clock(stop.arrival)} – {clock(stop.departure)}"
        if stop.is_meal:
            st.html(
                f'<div class="meal-break"><b>{period}</b><strong>午餐与休息</strong>'
                f'<span>{escape(data["address"])} · 餐费另计</span></div>'
            )
            continue
        number += 1
        key = data["id"]
        chosen = '<span class="gold-tag">必去</span>' if key in plan.request.must_ids else ""
        price = " ".join(filter(None, (stop.ticket_kind, price_label(stop.ticket))))
        booking = booking_label(data["reservation_required"])
        badge = "seal-tag" if data["reservation_required"] == "必须" else "plain-tag"
        tip = visit_tips(stop)
        inner = data.get("core_today", "")
        extra = f'<div class="inner-hours">{escape(inner)}</div>' if inner and not data.get("partial_today") else ""
        access = ""
        if stop.access and not (stop.entry and stop.entry.name) and "地铁" not in stop.access:
            access = f'<div class="stop-access">{escape(stop.access.rstrip("。"))}</div>'
        sights = f'<div class="stop-sights"><b>看点</b>{escape(stop.sights)}</div>' if stop.sights else ""
        transit = ""
        if stop.transit:
            ref = stop.transit_ref
            label, _, onward = stop.transit.partition("。")
            url = escape(ref["sources"][0], quote=True)
            transit = (f'<div class="stop-transit"><b>交通</b><a href="{url}" target="_blank" '
                       f'rel="noopener noreferrer">{escape(label)} ↗</a>　{escape(onward)}</div>')
        if data.get("advance_days") and plan.request.plan_date == settings.beijing_now().date():
            tip = ("今天需已持票。" if data["ticket_price_cny"] else "请先确认有效预约。") + tip
        with st.container(key=f"stop_card_{key}"):
            st.html(
                f'<div class="stop-card"><div class="stop-photo"><img src="{photo_path(key)}" alt="{escape(stop.name)}">'
                f'<b>{number}</b></div><div class="stop-content">'
                f'<div class="stop-time">{period} <span>· {format_minutes(stop.visit_minutes)}</span></div>'
                f'<h3>{escape(stop.name)}</h3>'
                f'<div class="stop-tags"><span class="wash-tag">{price}</span>'
                f'<span class="{badge}">{booking}</span>{chosen}<span>{data["district"]}</span></div>'
                + access + stop_links(stop) + '</div></div>'
                + sights + transit + extra
                + (f'<p class="stop-tip">{escape(tip)}。</p>' if tip else "")
            )
            with st.container(horizontal=True, key=f"stop_actions_{key}", vertical_alignment="center"):
                st.button("景点详情", key=f"detail_{key}", type="tertiary", icon=":material/info:",
                          on_click=show_place, args=(key,))
                st.button("问一问", key=f"question_{key}", type="tertiary", icon=":material/chat_bubble:",
                          on_click=ask_about, args=(key,))
                if st.button("换一站", key=f"swap_{key}", type="tertiary", icon=":material/swap_horiz:"):
                    _swap_dialog(planner, plan, key)
    ending = (plan.return_stop.name if plan.return_stop
              else f"在{plan.attraction_stops[-1].name}附近结束 · 未计返程")
    st.html(f'<div class="journey-end"><b></b><strong>{clock(plan.stops[-1].departure)}</strong> {escape(ending)}</div>')


def _weather(report: WeatherReport | None, error: str, day: WeatherDay | None) -> None:
    if not report or not day:
        st.caption(error or "所选日期暂无预报，出发前请再确认天气。")
        return
    badge = "wash-tag" if day.risk == "good" else "gold-tag"
    with st.expander(f"出行天气　{day.text} · {day.temperature_text}" + (" · 缓存" if report.stale else ""),
                     expanded=day.risk in {"caution", "bad"}, key="visit_forecast"):
        st.html(
            f'<div class="forecast"><span class="{badge}">{day.risk_label}</span>'
            f' 降水 {day.precipitation_text}　风速 {day.wind_text}</div>'
        )
        st.write(" ".join(day.advice))
        st.caption(f"{month_day(day.day)} · Open-Meteo · {report.fetched_at:%m-%d %H:%M} 更新"
                   + (" · 较早预报，请复核" if report.stale else ""))


def _adjust(plan: RoutePlan, weather: WeatherDay | None, planner: RoutePlanner) -> None:
    with st.expander("调整行程 · 排除景点或优先室内", key="adjust_plan"):
        names = {record["id"]: record["name"] for record in planner.attractions}
        current = [stop.attraction["id"] for stop in plan.attraction_stops]
        options = [*current, *(k for k in names if k not in current)]
        excluded = st.multiselect(
            "临时关闭、拥堵或不想去的地方", options=options, format_func=names.get,
            default=list(plan.request.exclude_ids), key="route_exclude", placeholder="选择要排除的景点",
        )
        risk = weather and weather.risk in {"bad", "caution"}
        indoor = st.toggle("优先室内景点", value=bool(risk or plan.request.prefer_indoor), key="adjust_indoor")
        if risk:
            st.caption(f"当天预报为{weather.text}，已建议室内优先。首站偏好和必去景点会优先保留。")
        if set(excluded) & set(plan.request.must_ids):
            st.caption("排除的景点将从必去列表中移除，重新规划后可撤销。")
        if st.button("按天气与排除项重新规划", width="stretch", type="primary"):
            remaining = tuple(key for key in plan.request.must_ids if key not in excluded)
            request = replace(
                plan.request, exclude_ids=tuple(excluded), prefer_indoor=indoor,
                must_ids=remaining, only_selected=bool(remaining) and plan.request.only_selected,
                keep_order=len(remaining) > 1 and plan.request.keep_order,
                visit_minutes=tuple((k, v) for k, v in plan.request.visit_minutes if k not in excluded),
                entry_windows=tuple(e for e in plan.request.entry_windows if e.place_id not in excluded),
                first_id="" if plan.request.first_id in excluded else plan.request.first_id,
            )
            candidate = planner.plan(request)
            if not candidate.attraction_stops:
                st.warning("排除后没有可行的景点，已保留原行程。请减少排除项或放宽条件。")
                return
            save_plan(candidate, undo=True)
            st.session_state.route_flash = f"已重新规划，排除 {len(excluded)} 处景点" + (" · 室内优先" if indoor else "")
            st.rerun()


def _export(plan: RoutePlan, day: WeatherDay | None, stale: bool) -> None:
    stem = f"北京行程_{plan.request.plan_date.isoformat()}"
    left, right = st.columns(2)
    left.download_button(
        "Markdown 行程", data=plan_to_markdown(plan, weather=day, stale=stale).encode("utf-8"),
        file_name=stem + ".md", mime="text/markdown", width="stretch", icon=":material/download:", on_click="ignore",
    )
    right.download_button(
        "CSV 明细", data=plan_to_csv(plan).encode("utf-8"),
        file_name=stem + ".csv", mime="text/csv", width="stretch", icon=":material/download:", on_click="ignore",
    )


def _map_card(plan: RoutePlan, *, large: bool = False) -> None:
    route_map(plan, height=510 if large else 374)
    back = "绿色虚线为返程。" if plan.return_stop and plan.return_stop.travel_minutes else ""
    gates = "棕色点线连接进出口。" if any(s.entry != s.exit for s in plan.attraction_stops) else ""
    lunch = "金色圆环表示附近午餐。" if plan.meal_stop else ""
    st.caption(f"点编号查看景点。{lunch}{gates}{back}连线仅示意顺序，走法以导航为准。")


@st.fragment(parallel=True)
def _weather_tools(plan: RoutePlan, planner: RoutePlanner | None = None) -> None:
    """The route, map and page actions need not wait on the forecast provider."""
    report, error = cached_weather(plan.request.plan_date)
    day = day_for(report, plan.request.plan_date)
    stale = bool(report and report.stale)
    if planner:
        _weather(report, error, day)
        _adjust(plan, None if stale else day, planner)
    _export(plan, day, stale)


def _details(plan: RoutePlan) -> None:
    st.dataframe(plan_to_dataframe_rows(plan), width="stretch", hide_index=True)
    st.write(
        f"游览 {format_minutes(plan.total_visit)}　·　交通 {format_minutes(plan.total_travel)}　·　"
        f"等候及缓冲 {format_minutes(plan.total_wait + plan.total_buffer)}　·　用餐 {format_minutes(plan.total_meal)}"
    )
    for stop in plan.attraction_stops:
        data = stop.attraction
        st.html(
            f'<div class="venue-details"><strong>{escape(stop.name)}</strong><span>{escape(data["address"])}</span>'
            f'<span>当日时段　{escape(data.get("visit_hours", data["open_hours"]))}</span>'
            f'<span>{" · ".join(map(escape, stop.reasons))}</span>'
            f'{source_links(data["source_urls"])}</div>'
        )


def _render_saved(planner: RoutePlanner, plan: RoutePlan) -> None:
    state = st.session_state
    if state.pop("route_reset", False):
        for key in ("route_exclude", "adjust_indoor", "plan_tab", "clear_exclusions"):
            state.pop(key, None)
    _heading(plan)
    _bookings(plan)
    _tickets(plan)
    timeline, full_map, details = st.tabs(
        ["游览时间轴", "路线地图", "行程明细"], key="plan_tab", on_change="rerun",
    )
    if timeline.open:
        with timeline:
            left, right = st.columns([1.22, 1], gap="large")
            with left, st.container(key="timeline"):
                _timeline(plan, planner)
            with right, st.container(key="trip_right"):
                _map_card(plan)
                _weather_tools(plan, planner)
                st.button("咨询沿途景点", icon=":material/chat_bubble:", width="stretch",
                          on_click=navigate, args=("智能问答",), kwargs={"qa_focus": ""})
    elif full_map.open:
        with full_map:
            st.html('<div class="path-bar">' + ' <i>→</i> '.join(
                f'<span>{index}. {escape(stop.name)}</span>' for index, stop in enumerate(plan.attraction_stops, 1)
            ) + '</div>')
            _map_card(plan, large=True)
    elif details.open:
        with details:
            _details(plan)
            _weather_tools(plan)
    with st.expander("规划规则与估算说明", key="rules"):
        for note in plan.notes:
            st.markdown(f"- {note}")
        if plan.request.entry_windows or any(s.booking for s in plan.attraction_stops):
            st.caption("对指定时段或须预约景点，按预计到达时间在入场截止前预留至多 15 分钟。")
        st.caption("自动避开常规闭馆日。餐饮、临时关闭、排队和实时路况需自行确认。")


def render_planner_page() -> None:
    state = st.session_state
    planner = RoutePlanner(cached_attractions())
    saved = state.get("route_plan")
    selected = state.pop("selected_first", None)
    picked = state.pop("route_picks", None)
    base = state.get("route_draft") or (saved.request if saved else initial_request())
    if imported := state.pop("route_import", None):
        edit_route(planner, saved, draft=imported)
        return
    if suggestion := state.pop("route_from_qa", None):
        edit_route(planner, saved, draft=suggestion)
        return
    if target_day := state.pop("preview_day", None):
        appointments = base.entry_windows if target_day == base.plan_date else ()
        if base.entry_windows and not appointments:
            state.recheck_entries = True
        edit_route(planner, saved, draft=replace(base, plan_date=target_day, entry_windows=appointments))
        return
    if picked:
        today = settings.beijing_now().date()
        visit_day = state.pop("route_picks_day", "")
        target = date.fromisoformat(visit_day) if visit_day else max(base.plan_date, today)
        if not today <= target <= today + timedelta(days=30):
            st.info("原来的日期不在未来 30 天内，请在这里选择出行日期。")
            target = max(base.plan_date, today)
        # A fresh selection defines its own destinations. Keep practical settings
        # and matching tickets but don't import a prior trip's unrelated filters.
        via = state.pop("route_picks_via", "")
        transit = transit_filter(via, planner.attractions) if via else None
        filters = (transit,) if transit and set(picked) <= transit.matches else ()
        start = base.origin_id
        if filters and not saved and "route_draft" not in state:
            start = STATION_NAMES.get(via, start)
        req = replace(base, must_ids=tuple(picked), plan_date=target, only_selected=True,
                      origin_id=start, interests=(), districts=(), filters=filters, exclude_ids=(), prefer_indoor=False,
                      keep_order=False, visit_minutes=(), first_id="",
                      combo_ids=tuple(k for k in base.combo_ids if k in picked),
                      extra_tickets=tuple(item["name"] for p in planner.attractions if p["id"] in picked
                                          for item in p.get("ticket_options", ()) if item["name"] in base.extra_tickets),
                      entry_windows=tuple(e for e in base.entry_windows
                                          if target == base.plan_date and e.place_id in picked))
        edit_route(planner, saved, draft=req)
        return
    if selected:
        record = next(r for r in planner.attractions if r["id"] == selected)
        when = max(base.plan_date, settings.beijing_now().date())
        if selected_day := state.pop("selected_day", ""):
            when = max(date.fromisoformat(selected_day), settings.beijing_now().date())
        elif not saved and "route_draft" not in state:
            when = max(when, settings.beijing_now().date() + timedelta(days=record.get("advance_days", 0)))
            if is_closed_on(record, when):
                when += timedelta(days=1)
        districts = base.districts
        if districts and record["district"] not in districts:
            districts = (*districts, record["district"])
        req = replace(base, first_id=selected, districts=districts, plan_date=when,
                      entry_windows=base.entry_windows if when == base.plan_date else (),
                      keep_order=False,
                      only_selected=base.only_selected and selected in base.must_ids,
                      exclude_ids=tuple(k for k in base.exclude_ids if k != selected))
        candidate = planner.plan(req)
        if candidate.attraction_stops and candidate.attraction_stops[0].attraction["id"] == selected:
            save_plan(candidate, undo=bool(saved))
            saved = candidate
            state.route_flash = f"已将{record['name']}设为首站，出行日期为{month_day(when)}"
        else:
            state.route_edit = True
            st.info("当前条件无法安排这个首站。请调整日期、时间或预算。" + ("原行程已保留。" if saved else ""))
            edit_route(planner, saved, draft=req)
            return
    if not saved or state.get("route_edit"):
        edit_route(planner, saved)
        return
    _render_saved(planner, saved)
