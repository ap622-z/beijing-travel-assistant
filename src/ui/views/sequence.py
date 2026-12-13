"""Small edits to a saved route, with a complete preview before applying."""

from __future__ import annotations

from dataclasses import replace
from html import escape

import streamlit as st

from src.planner.route_planner import RoutePlan, RoutePlanner, clock, format_minutes
from src.ui.places import photo_path
from src.ui.views.route_editor import save_plan

OPTIONS = [0, 45, *range(60, 361, 30)]


def _time_label(minutes: int) -> str:
    return format_minutes(minutes) if minutes else "自动"


def _move(index: int, step: int) -> None:
    order = list(st.session_state.seq_order)
    target = index + step
    if 0 <= target < len(order):
        order[target], order[index] = order[index], order[target]
        st.session_state.seq_order = tuple(order)


def _delta(old: int, new: int) -> str:
    if old == new:
        return "与原行程相同"
    return ("减少 " if new < old else "增加 ") + format_minutes(abs(new - old))


def _compact(minutes: int) -> str:
    return format_minutes(minutes).replace(" ", "").replace("分钟", "分")


def _summary(plan: RoutePlan, trial: RoutePlan) -> None:
    end = trial.finish_label
    extra = "含午餐" if trial.meal_stop else "未计午餐"
    st.html(
        '<section class="seq-values">'
        f'<div>景点停留<b>{_compact(trial.total_visit)}</b><span>{_delta(plan.total_visit, trial.total_visit)}</span></div>'
        f'<div>路上预计<b>{_compact(trial.total_travel)}</b><span>{_delta(plan.total_travel, trial.total_travel)}</span></div>'
        f'<div>{end}<b>{clock(trial.stops[-1].departure)}</b><span>{extra}</span></div></section>'
    )


@st.dialog("调整顺序与停留", width="medium")
def _dialog(planner: RoutePlanner, plan: RoutePlan) -> None:
    state = st.session_state
    order = state.seq_order
    before = {s.attraction["id"]: s for s in plan.attraction_stops}
    times = {key: state[f"dwell_{key}"] for key in order if state.get(f"dwell_{key}")}
    changed = tuple(before) != order or times != dict(plan.request.visit_minutes)
    trial = plan
    if changed:
        req = replace(plan.request, must_ids=order, first_id="", only_selected=True,
                      keep_order=len(order) > 1, visit_minutes=tuple(times.items()))
        trial = planner.plan(req)
    after = {s.attraction["id"]: s for s in trial.attraction_stops}
    tip = "上下移动景点，" if len(order) > 1 else ""
    st.caption(tip + "选定的停留时长会保留，标为「自动」的站点可随行程调整。")
    with st.container(key="seq_list"):
        for index, key in enumerate(order):
            name = before[key].name
            stop = after.get(key)
            info = (f"{clock(stop.arrival)} – {clock(stop.departure)} · {format_minutes(stop.visit_minutes)}"
                    if stop else "建议停留 " + format_minutes(before[key].attraction["recommended_duration_min"]))
            with st.container(horizontal=True, key=f"seq_row_{key}", vertical_alignment="center"):
                st.html(
                    f'<div class="seq-place"><img src="{photo_path(key)}" alt="">'
                    f'<div><b>{index + 1}　{escape(name)}</b><small>{info}</small></div></div>'
                )
                choices = sorted({*OPTIONS, dict(plan.request.visit_minutes).get(key, 0)})
                st.selectbox(f"{name}停留时长", choices, key=f"dwell_{key}", label_visibility="collapsed",
                             format_func=_time_label)
                if len(order) > 1:
                    st.button(f"上移{name}", key=f"earlier_{key}", icon=":material/arrow_upward:", help=f"提前游览{name}",
                              disabled=index == 0, on_click=_move, args=(index, -1))
                    st.button(f"下移{name}", key=f"later_{key}", icon=":material/arrow_downward:", help=f"推迟游览{name}",
                              disabled=index == len(order) - 1, on_click=_move, args=(index, 1))
    valid = len(after) == len(order)
    if not valid:
        st.warning(" ".join(n for n in trial.notes if not n.startswith("已排除")))
    else:
        _summary(plan, trial)
        if trial.total_ticket != plan.total_ticket:
            st.warning(" ".join(n for n in trial.notes if "大门票估算" in n) + " 请先在行程中调整票型。")
            valid = False
        elif plan.meal_stop and not trial.meal_stop:
            st.info("新安排不再覆盖午餐时段，午餐需自行安排。")
        if meal := trial.meal_stop:
            st.caption(f"{clock(meal.arrival)} 在{meal.attraction['address']}休息用餐。")
    st.caption("应用后保留所选景点和顺序。可在「修改条件」中恢复自动安排。")
    if st.button("应用到行程", key="seq_apply", type="primary", width="stretch", disabled=not (valid and changed)):
        save_plan(trial, undo=True)
        st.session_state.route_flash = "已调整行程并重算时间"
        st.rerun()


def sequence_button(planner: RoutePlanner, plan: RoutePlan) -> None:
    label = "顺序与停留" if len(plan.attraction_stops) > 1 else "调整停留"
    if st.button(label, key="retime_trip", type="tertiary", icon=":material/low_priority:"):
        st.session_state.seq_order = tuple(s.attraction["id"] for s in plan.attraction_stops)
        durations = dict(plan.request.visit_minutes)
        for key in st.session_state.seq_order:
            st.session_state[f"dwell_{key}"] = durations.get(key, 0)
        _dialog(planner, plan)
