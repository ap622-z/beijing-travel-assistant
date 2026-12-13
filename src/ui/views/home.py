"""The route cards preview actual schedules for the displayed date."""

from datetime import time, timedelta
from html import escape

import streamlit as st

from config import settings
from src.planner.route_planner import RoutePlanner, RouteRequest, clock
from src.ui.navigation import navigate
from src.ui.places import month_day, photo_credit, photo_path, photos, price_label
from src.ui.services import cached_attractions

TRIPS = (
    (("tiantan", "qianmen"), "天坛与老城", ("皇家建筑", "胡同街区"), 9, 6, "东城区"),
    (("yiheyuan", "yuanmingyuan"), "皇家园林一日", ("公园自然", "摄影打卡"), 8, 10, "海淀区"),
    (("badaling",), "登临八达岭", ("长城郊游", "摄影打卡"), 7, 10, "延庆区"),
)


def _use_plan(plan) -> None:
    from src.ui.views.route_editor import save_plan

    save_plan(plan, undo=True)
    navigate("路线规划")


def _credits() -> None:
    with st.expander("资料与图片来源", key="credits", on_change="rerun") as panel:
        if not panel.open:
            return
        st.write(
            f"40 处景点的常规参观规则核对至 {settings.SNAPSHOT_DATE}。景点简介由项目组整理，"
            "参观时段和票价可在各景点详情中核实。节假日与临时安排以官方公告为准。"
        )
        st.markdown(
            "地图和坐标由 [OpenStreetMap 贡献者](https://www.openstreetmap.org/copyright) 提供。"
            "本地简图取自 [Geofabrik 北京数据](https://download.geofabrik.de/asia/china/beijing.html)，"
            "道路、水系和绿地经简化，沿用 [ODbL 许可](https://opendatacommons.org/licenses/odbl/1-0/)。"
            "天气来自 [Open-Meteo](https://open-meteo.com/)。"
            "实景照片来自 Wikimedia Commons，按版面裁切显示。封面为故宫角楼，问答页的全景图与故宫博物院卡片同源。"
        )
        rows = [photo_credit(key) for key in sorted(photos(), key=lambda k: photos()[k]["place"])]
        st.html('<ul class="credits">' + "".join(rows) + "</ul>")


def render_home_page() -> None:
    now = settings.beijing_now()
    day = now.date() + timedelta(days=int(now.hour >= 7))
    planner = RoutePlanner(cached_attractions())
    stored = st.session_state.get("route_plan")
    with st.container(key="cover"):
        st.html(
            '<div class="hero-copy">'
            '<div class="hero-kicker"><span></span>北京一日游</div>'
            '<h1>在北京，慢游一天</h1>'
            '<p>按你的时间和预算，串起想去的地方。</p>'
            '</div><div class="hero-location" aria-label="照片拍摄地">故宫角楼 · 东城区</div>'
        )
        with st.container(horizontal=True, key="hero_actions", gap="small"):
            st.button("规划我的一天", key="home_plan", type="primary", icon=":material/near_me:",
                      on_click=navigate, args=("路线规划",), kwargs={"route_edit": True, "route_reset": True})
            st.button("探索景点", key="home_guide", icon=":material/explore:",
                      on_click=navigate, args=("知识图谱",))
    if stored and stored.attraction_stops:
        path = " → ".join(stop.name for stop in stored.attraction_stops)
        with st.container(key="resume", horizontal=True, vertical_alignment="center"):
            st.html(
                f'<div class="resume-text"><b>我的行程</b><span>{month_day(stored.request.plan_date)}</span>'
                f'<strong>{escape(path)}</strong><span>门票 {price_label(stored.total_ticket)}</span></div>'
            )
            st.button("继续查看", key="resume_plan", type="tertiary", on_click=navigate, args=("路线规划",),
                      kwargs={"route_edit": False})
    st.html(
        '<div class="section-title"><h2>从一处风景出发</h2>'
        f'<span>{month_day(day)} 出行 · 可调整</span></div>'
    )
    with st.container(key="picks"):
        for col, (chosen, title, interests, start, hours, district) in zip(st.columns(3, gap="medium"), TRIPS):
            first = chosen[0]
            request = RouteRequest(
                day, time(start), hours * 60, 200, must_ids=chosen, only_selected=True,
                interests=interests, districts=(district,), first_id=first,
                include_return=first == "badaling",
            )
            plan = planner.plan(request)
            places = [stop.name for stop in plan.attraction_stops]
            itinerary = " → ".join(places) if not plan.return_stop else "市中心 ⇄ " + "、".join(places)
            slot = f"{clock(plan.start_dt)} – {clock(plan.stops[-1].departure)}" if places else "当天暂不可用"
            closed = any(s.attraction.get("partial_today") for s in plan.attraction_stops)
            label = "含往返" if plan.return_stop else ("部分区域关闭" if closed else f"预留 {hours} 小时")
            kind = next((s.ticket_kind for s in plan.attraction_stops if s.ticket_kind), "门票")
            amount = price_label(plan.total_ticket)
            with col, st.container(key=f"pick_{first}"):
                st.html(
                    f'<div class="trip-image"><img src="{photo_path(first)}" alt="{escape(title)}" loading="eager">'
                    f'<span>{slot}</span></div>'
                    f'<div class="trip-text"><div class="trip-meta">{district}<i></i>{interests[0]}<i></i>{label}</div>'
                    f'<h3>{title}</h3><div class="trip-path">{escape(itinerary)}</div>'
                    f'<div class="trip-price">{kind} <strong>{amount}</strong><span> / 人</span></div></div>'
                )
                st.button("查看路线", key=f"trip_{first}", icon=":material/arrow_forward:", icon_position="right",
                          on_click=_use_plan, args=(plan,), disabled=not places)
    _credits()
