"""Reactive route editing. Preview changes without replacing the last good plan."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, time, timedelta
from html import escape

import streamlit as st

from config import settings
from src.planner.alternatives import describe_changes, shortened_places, suggest_request
from src.planner.route_planner import INTEREST_OPTIONS, RoutePlan, RoutePlanner, RouteRequest, clock, format_minutes
from src.planner.timing import RAIL_RESERVES, STARTS, EntryWindow, durations, valid_trip_window
from src.planner.trip_file import PREFIX_LIMIT, read_trip
from src.transit import trip_stations
from src.ui.forecast import preview_forecast
from src.ui.places import month_day, photo_path, price_label
from src.ui.theme import render_page_header
from src.visits import advance_notice, is_closed_on, minutes, period_on


def initial_request() -> RouteRequest:
    now = settings.beijing_now()
    return RouteRequest(
        now.date() + timedelta(days=int(now.hour >= 9)), time(9), 480, 200,
        ("历史人文", "皇家建筑"),
    )


def save_plan(plan: RoutePlan, *, undo: bool = False) -> None:
    state = st.session_state
    if undo and state.get("route_plan"):
        state.prior_plan = state.route_plan
    else:
        state.pop("prior_plan", None)
    state.pop("route_draft", None)
    state.pop("browse_on", None)
    state.route_plan = plan
    state.route_edit = False
    state.route_reset = True


def restore_plan() -> None:
    prior = st.session_state.pop("prior_plan", None)
    if prior:
        save_plan(prior)
        st.session_state.route_flash = "已恢复上一版行程"


def _clear_entry_widgets() -> None:
    for key in list(st.session_state):
        if key.startswith(("entry_choice_", "entry_after_", "entry_before_")):
            del st.session_state[key]


def _on_date_change() -> None:
    """Tickets are date-specific. Leave the saved itinerary untouched until Apply."""
    if st.session_state.get("route_arrivals"):
        _clear_entry_widgets()
        st.session_state.route_arrivals = {}
        st.session_state.recheck_entries = True


def _populate(req: RouteRequest) -> None:
    _clear_entry_widgets()
    st.session_state.update(
        route_date=max(settings.beijing_now().date(), req.plan_date),
        route_start=req.start_time.strftime("%H:%M"),
        route_duration=req.duration_min,
        route_budget=req.budget_cny,
        route_interests=list(req.interests),
        route_districts=list(req.districts),
        route_pace=req.pace,
        route_first=req.first_id,
        route_origin=req.origin_id,
        route_return=req.include_return or bool(req.destination_id),
        route_destination=req.destination_id if req.separate_destination else "",
        route_reserve=req.station_reserve,
        route_must=list(req.must_ids),
        route_combo=list(req.combo_ids),
        route_extras=list(req.extra_tickets),
        route_filter_options=req.filters,
        route_filter_labels=[f.label for f in req.filters],
        route_keep_order=req.keep_order,
        route_manual_times=req.visit_minutes,
        route_keep_times=bool(req.visit_minutes),
        route_arrivals={e.place_id: e for e in req.entry_windows},
        route_only=req.only_selected,
        draft_excluded=req.exclude_ids,
        clear_exclusions=False,
        route_indoor=req.prefer_indoor,
        route_lunch=req.include_lunch,
    )


def plan_notices(plan: RoutePlan, *, preview: bool = False) -> None:
    for note in plan.notes[:-2]:
        if note == plan.station_note and plan.request.rail_end and plan.return_stop:
            left = plan.remaining_minutes
            label = f"还剩 {format_minutes(left)}" if left else "没有余量"
            destination = plan.return_stop.attraction["address"].removesuffix("附近")
            st.html(
                f'<div class="station-note{" tight" if left < 30 else ""}">'
                f'<b>预计 {clock(plan.return_stop.arrival)} 到{escape(destination)}附近</b>'
                f'<span>距 {clock(plan.end_dt)} {label}</span>'
                f'<small>{escape(plan.request.station_note)}</small></div>'
            )
        elif preview or not note.startswith("已排除"):
            st.caption(note)


def _preview(plan: RoutePlan) -> None:
    stops = plan.attraction_stops
    if not stops:
        st.warning(" ".join(plan.notes))
        return
    first = stops[0]
    photo = photo_path(first.attraction["id"])
    lines = []
    for stop in plan.stops:
        cost = "休息" if stop.is_meal else ("返程" if stop.is_return else price_label(stop.ticket))
        kind = " is-lunch" if stop.is_meal else ""
        pin = "<em>必去</em>" if stop.attraction.get("id") in plan.request.must_ids else ""
        lines.append(
            f'<div class="preview-stop{kind}"><time>{clock(stop.arrival)}</time><i></i>'
            f'<strong>{escape(stop.name)}{pin}</strong><span>{cost}</span></div>'
        )
    end_hint = "未计返程"
    if plan.return_stop:
        end_hint = f"含返程 {format_minutes(plan.return_stop.travel_minutes)}" if plan.return_stop.travel_minutes else "在起点结束"
    st.html(
        f'<div class="preview-card"><div class="preview-cover"><img src="{photo}" alt="{escape(first.name)}">'
        f'<div><small>{month_day(plan.request.plan_date)}</small><h2>行程预览</h2></div></div>'
        f'<div class="preview-content"><div class="preview-metrics">'
        f'<div><b>{len(stops)} 处</b>景点</div><div><b>{price_label(plan.total_ticket)}</b>门票合计</div>'
        f'<div><b>{clock(plan.stops[-1].departure)}</b>预计结束</div></div>'
        f'{"".join(lines)}<div class="preview-base">已安排 {format_minutes(plan.used_minutes)}，{end_hint}。</div>'
        '</div></div>'
    )
    plan_notices(plan, preview=True)


def _suggest(planner: RoutePlanner, plan: RoutePlan) -> None:
    if not plan.request.must_ids:
        return
    shorter = shortened_places(plan)
    if shorter:
        st.caption("、".join(shorter) + "的停留时间短于建议时长。")
    trial = suggest_request(planner, plan, settings.beijing_now().date() + timedelta(days=30))
    if trial:
        with st.container(key="improve_plan"):
            label = "留足建议游览时间" if shorter else "可以这样排下全部景点"
            st.html(f'<b>{label}</b><span>{escape(describe_changes(plan.request, trial))}</span>')
            if trial.plan_date != plan.request.plan_date and trial.entry_windows:
                st.caption("本次按相同时段试排，改期后请重新确认预约。")
            st.button("试用这些条件", key="try_suggestion", type="tertiary", icon=":material/auto_fix_high:",
                      on_click=_populate, args=(trial,))


def _cancel_edit() -> None:
    st.session_state.pop("route_draft", None)
    st.session_state.update(route_edit=False, route_reset=True)


def _entry_times(must: list[str], planner: RoutePlanner, when: date) -> tuple[EntryWindow, ...]:
    """Offer official times where known and otherwise respect the visitor's own ticket."""
    records = {r["id"]: r for r in planner.attractions}
    state = st.session_state
    saved = state.get("route_arrivals", {})
    windows = []
    with st.expander("限定入场时段", icon=":material/event_available:", key="entry_editor"):
        st.caption("按回执选择入场时间，离开时间可晚于该时段。为防路上延误，会在截止前留出至多 15 分钟。")
        for key in must:
            record = records[key]
            previous = saved.get(key)
            slots = record.get("booking", {}).get("slots")
            if slots:
                ends = [*slots[1:], period_on(record["periods"], when)["last_entry"]]
                choices = [EntryWindow(key, minutes(a), minutes(b)) for a, b in zip(slots, ends)]
                if previous and previous.label in {"上午", "下午"}:
                    choices.append(previous)
            else:
                choices = [EntryWindow(key, 0, 720), EntryWindow(key, 720, 1440)]
            labels = {e.label: e for e in choices}
            control = f"entry_choice_{key}"
            options = ["不限制", *labels, "自定时段"]
            initial = previous.label if previous in choices else ("自定时段" if previous else "不限制")
            if state.get(control) not in options:
                state[control] = initial
            selected = st.selectbox(record["name"], options, key=control)
            if selected in labels:
                windows.append(labels[selected])
            elif selected == "自定时段":
                start, end = (previous.start, previous.end) if previous and previous not in choices else (9 * 60, 11 * 60)
                cols = st.columns(2)
                early = cols[0].time_input("最早入场", time(start // 60, start % 60), key=f"entry_after_{key}", step=900)
                late = cols[1].time_input("入场截止", time(end // 60, end % 60), key=f"entry_before_{key}", step=900)
                if early is not None and late is not None:
                    windows.append(EntryWindow(key, early.hour * 60 + early.minute, late.hour * 60 + late.minute))
                else:
                    st.caption("填写两个时间后才会限制入场时段。")
    if windows:
        st.caption("指定入场　" + " · ".join(f"{records[e.place_id]['name']} {e.label}" for e in windows))
    state.route_arrivals = {e.place_id: e for e in windows}
    return tuple(windows)


@st.dialog("从文件继续", width="small")
def _open_trip(planner: RoutePlanner) -> None:
    st.write("选择之前下载的「行程长图」或「随身行程」，可继续调整日期、景点和票型。")
    item = st.file_uploader("打开原始行程文件", type=["png", "html"], max_upload_size=8,
                            label_visibility="collapsed", key="trip_file")
    if not item:
        st.caption("使用原始 PNG 或 HTML 文件。截图和压缩图可能缺少行程信息。")
        return
    try:
        item.seek(0)
        request = read_trip(item.read(PREFIX_LIMIT), planner.attractions)
    except ValueError as exc:
        st.warning(str(exc))
        return
    names = {p["id"]: p["name"] for p in planner.attractions}
    today = settings.beijing_now().date()
    last = today + timedelta(days=30)
    original = request.plan_date
    target = original if today <= original <= last else today + timedelta(days=1)
    route = " → ".join(names[k] for k in request.must_ids)
    st.html(f'<div class="file-preview"><b>{escape(route)}</b>'
            f'<span>原行程　{original:%Y/%m/%d}　{request.start_time:%H:%M} 出发</span></div>')
    day = st.date_input("本次出行日期", value=target, min_value=today, max_value=last, format="YYYY/MM/DD")
    if day != original and request.entry_windows:
        st.warning("日期已变更，原预约时段不会沿用。请按新的预约回执填写。")
    st.caption("保留景点顺序、停留时长和已选票型，按所选日期重新估算。文件没有保存预算，本次预览默认每人 200 元，可修改。")
    if st.button("打开行程预览", key="open_trip_preview", type="primary", width="stretch", disabled=not day):
        req = replace(request, plan_date=day, entry_windows=request.entry_windows if day == original else ())
        st.session_state.update(route_import=req, route_edit=True)
        st.rerun()


def edit_route(planner: RoutePlanner, previous: RoutePlan | None, draft: RouteRequest | None = None) -> None:
    state = st.session_state
    today = settings.beijing_now().date()
    reset = state.pop("route_reset", False)
    if reset or "route_date" not in state or draft:
        resumed = None if reset else state.get("route_draft")
        _populate(draft or resumed or (previous.request if previous else initial_request()))
    with st.container(horizontal=True, key="editor_heading", vertical_alignment="center"):
        render_page_header("规划北京一日游", "选好出发位置和想去的地方，预览时间与花费。")
        if st.button("从文件继续", key="open_trip", icon=":material/file_open:", type="tertiary"):
            _open_trip(planner)
    names = {r["id"]: r["name"] for r in planner.attractions}
    districts = sorted({r["district"] for r in planner.attractions})
    editor, preview = st.columns([1.46, 1], gap="large")
    with editor, st.container(key="plan_fields"):
        first, second = st.columns(2)
        when = first.date_input("出行日期", min_value=today, max_value=today + timedelta(days=30),
                                key="route_date", format="YYYY/MM/DD", value=None, on_change=_on_date_change)
        when = when or today
        times = [f"{value // 60:02d}:{value % 60:02d}" for value in STARTS]
        if state.route_start not in times:
            times = sorted([*times, state.route_start])
        start = second.selectbox("出发时间", times, key="route_start")
        third, fourth = st.columns(2)
        start_at = minutes(start)
        choices = list(durations(start_at))
        if valid_trip_window(start_at, state.route_duration):
            choices = sorted({*choices, state.route_duration})
        else:
            state.route_duration = choices[-1]
        end_at = start_at + state.route_duration
        length = third.selectbox(f"可用时长 · {end_at // 60:02d}:{end_at % 60:02d}止", choices, key="route_duration",
                                 format_func=format_minutes)
        budget = fourth.number_input("门票预算 (元/人)", min_value=0, max_value=1000, step=10, key="route_budget",
                                     help="按普通成人入场估算。填 0 只安排免门票景点。")
        fifth, sixth = st.columns(2)
        stations = {key: station["name"] for key, station in trip_stations().items()}
        rail = {k: v for k, v in stations.items() if trip_stations()[k]["kind"] == "rail"}
        starts = {"": "天安门广场", **rail, **{k: v for k, v in names.items() if k != "tiananmen"}, **stations}
        origin = fifth.selectbox(
            "出发位置", list(starts), format_func=lambda k: f"{starts[k]}附近",
            key="route_origin", help="输入名称查找地标、火车站或常用下车站。选择车站时，请填写出站后的时间。",
        )
        first_id = sixth.selectbox(
            "首站偏好", ["", *names], format_func=lambda k: names.get(k, "自动选择"),
            key="route_first", help="在时间和预算允许时优先安排，闭馆时会说明原因并推荐替代景点。",
        )
        with st.container(key="editor_focus"):
            topics, limits = st.columns([1.3, 1])
            interests = topics.multiselect("兴趣偏好", list(INTEREST_OPTIONS), key="route_interests",
                                          placeholder="不限制兴趣")
            areas = limits.multiselect("区域限制", districts, placeholder="全部区域", key="route_districts")
        filters = state.get("route_filter_options", ())
        if filters:
            keep = st.multiselect("随行程带入的要求", [f.label for f in filters], key="route_filter_labels",
                                  placeholder="已放宽要求", help="行程中每处景点都需符合勾选项，移除后重新计算。")
            filters = tuple(f for f in filters if f.label in keep)
        must = st.multiselect(
            "必去景点（可选）", list(names), format_func=names.get, key="route_must", max_selections=5,
            placeholder="想一起逛的地方，自动安排顺序",
            help="按开放时间和距离自动排序。室内优先不会取消必去景点。",
        )
        only = ordered = False
        if must:
            with st.container(horizontal=True, key="must_options"):
                only = st.checkbox("只安排必去景点", key="route_only",
                                   help="把剩余时间留给自己。取消勾选后，会按兴趣补充沿途景点。")
                if len(must) > 1:
                    ordered = st.checkbox("按选择顺序游览", key="route_keep_order",
                                          help="按上面的顺序依次游览。取消勾选后，结合交通与开放时间自动排序。")
        manual_times = tuple((k, v) for k, v in state.get("route_manual_times", ()) if k in must)
        if manual_times:
            summary = "、".join(names[k] + " " + format_minutes(v) for k, v in manual_times)
            if not st.checkbox("保留手动停留时间 · " + summary, key="route_keep_times"):
                manual_times = ()
        if ordered and first_id and first_id != must[0]:
            st.caption(f"按指定顺序从{names[must[0]]}开始，暂不采用首站偏好。")
            first_id = ""
        if only and first_id and first_id not in must:
            st.caption(f"「{names[first_id]}」不在必去景点中，本次只安排已选景点。")
            first_id = ""
        if state.pop("recheck_entries", False):
            st.caption("已更改日期，原入场时段已清除。请按新日期的预约回执重新填写。")
        windows = _entry_times(must, planner, when) if must else ()
        if not must:
            state.route_arrivals = {}
        combos = []
        ticket_choices = {r["id"]: r["name"] + r["combo_name"] for r in planner.attractions if r.get("combo_includes")
                          and (r["id"] in must or r["id"] in state.get("route_combo", ()))}
        if ticket_choices:
            combos = st.multiselect("联票与通票", list(ticket_choices), key="route_combo", format_func=ticket_choices.get,
                                    placeholder="默认按大门票估算", help="选中后按联票或通票估算，可在生成后查看包含的项目。")
        extras = []
        add_ons = {opt["name"]: f'{opt["name"]} {opt["price"]} 元' for r in planner.attractions
                   for opt in r.get("ticket_options", ()) if r["id"] in must or opt["name"] in state.get("route_extras", ())}
        if add_ons:
            extras = st.multiselect("另选参观项目", list(add_ons), key="route_extras", format_func=add_ons.get,
                                    placeholder="选择要计入预算的项目", help="故宫两馆单独收费。天文馆剧场已含当日展厅，场次和余票请另行确认。")
        pace = st.segmented_control("游览节奏", list(settings.ROUTE_PACE), key="route_pace", width="stretch", required=True,
                                    format_func=lambda label: f'{label} · 最多 {settings.ROUTE_PACE[label]["max_stops"]} 站')
        with st.container(horizontal=True, key="editor_options", vertical_alignment="center"):
            indoor = st.toggle("室内优先", key="route_indoor")
            lunch = st.toggle("午餐 60 分钟", key="route_lunch")
            back = st.toggle("计入返程", key="route_return", help="返回起点或前往指定车站。关闭时在末站结束。")
        destination = ""
        reserve = 0
        if back:
            endings = {"": f"返回起点 · {starts[origin]}附近", **{k: v for k, v in stations.items() if k != origin}}
            if state.get("route_destination") not in endings:
                state.route_destination = ""
            destination = st.selectbox("返程目的地", list(endings), format_func=endings.get, key="route_destination",
                                       help="输入站名搜索。按抵达车站附近估算，乘火车请另留安检和候车时间。")
            if (destination or origin) in rail:
                reserve = st.selectbox(
                    "进站与候车预留", RAIL_RESERVES, key="route_reserve",
                    format_func=lambda m: (f"预留 {m} 分钟 · {(end_at-m)//60:02d}:{(end_at-m)%60:02d} 前到站" if m
                                           else "不预留 · 截止时间前到站"),
                    help="从可用时长中扣除。实际进站、安检和检票耗时请按车站要求核实。",
                )

        req = RouteRequest(
            when, time.fromisoformat(start), length, int(budget), tuple(interests), tuple(areas),
            pace=pace or "标准", prefer_indoor=indoor, include_lunch=lunch, first_id=first_id,
            must_ids=tuple(must), origin_id=origin, include_return=back, destination_id=destination, only_selected=only,
            keep_order=ordered, visit_minutes=manual_times, entry_windows=windows, station_reserve=reserve,
            exclude_ids=state.get("draft_excluded", ()), combo_ids=tuple(combos), extra_tickets=tuple(extras), filters=filters,
        )
        if req.exclude_ids:
            if st.checkbox("清除原行程的排除项", key="clear_exclusions",
                           help="、".join(names.get(k, k) for k in req.exclude_ids)):
                req = replace(req, exclude_ids=())
        state.route_draft = req
        plan = planner.plan(req)
        ticketed = [s.name + advance_notice(s.attraction) for s in plan.attraction_stops
                    if s.attraction.get("advance_days") and when == today]
        if ticketed:
            st.warning("。".join(ticketed) + "。")
        if plan.start_dt < settings.beijing_now():
            st.caption("所选时间已过。若要实际出行，记得调整日期或出发时间。")
        if previous:
            go, cancel = st.columns([2.5, 1])
            cancel.button("取消修改", key="cancel_edit", width="stretch", on_click=_cancel_edit)
        else:
            go = st
        go.button("应用更改" if previous else "生成路线", key="apply_plan", type="primary",
                  icon=":material/route:", width="stretch", disabled=not plan.attraction_stops,
                  on_click=save_plan, args=(plan,), kwargs={"undo": previous is not None})
    with preview:
        _preview(plan)
        _suggest(planner, plan)
        preview_forecast(when)
        closed = [r["name"] for r in planner.attractions if is_closed_on(r, when)]
        if closed:
            with st.expander(f"{len(closed)} 处景点当日通常闭馆"):
                st.caption("、".join(closed) + "。节假日和临时开放以各馆公告为准。")
        st.caption("预览按常规开放时间和成人门票估算。餐费、交通及未选项目另计。")
