"""Typography, page structure and navigation for the Beijing travel guide."""

from __future__ import annotations

from functools import lru_cache
from html import escape
from pathlib import Path

import streamlit as st

from config import settings
from src.ui.forecast import upcoming_days, weather_icon
from src.ui.places import month_day
from src.ui.services import cached_weather
from src.weather.client import day_for

STYLES = Path(__file__).with_name("styles")
PAGES = {"总览": "发现北京", "路线规划": "路线规划", "知识图谱": "景点图谱", "智能问答": "智能问答"}


@lru_cache(maxsize=1)
def _stylesheet() -> str:
    css = "\n".join(path.read_text(encoding="utf-8") for path in sorted(STYLES.glob("*.css")))
    return f"<style>{css}</style>"


def inject_theme() -> None:
    st.html(_stylesheet())


@st.fragment(parallel=True)
def _today() -> None:
    today = settings.beijing_now().date()
    report, error = cached_weather(today)
    weather = day_for(report, today)
    title = month_day(today)
    if weather:
        title += f" · {weather.text} {weather.temperature_text}"
    with st.popover(title, key="today_weather", icon=weather_icon(weather), type="tertiary"):
        st.markdown("**北京今日天气**")
        if not weather:
            st.caption(error or "预报暂时不可用，请出发前再次确认。")
            return
        st.write(f"{weather.text} · {weather.temperature_text}")
        st.caption(f"降水概率 {weather.precipitation_text}　最大风速 {weather.wind_text}")
        st.write(" ".join(weather.advice))
        upcoming_days(report)


def _change_page(key: str) -> None:
    if (value := st.session_state.get(key)) in PAGES:
        st.session_state.nav_page = value


def masthead() -> str:
    # The page belongs to the app. A stale browser selection must not undo
    # navigation from a suggestion, a place card or a route on the next click.
    page = st.session_state.setdefault("nav_page", "总览")
    key = f"nav_choice_{list(PAGES).index(page)}"
    with st.container(key="masthead"):
        brand, menu, weather = st.columns([0.92, 2.2, 1.24], vertical_alignment="center")
        brand.html(
            '<div class="brand"><b>京</b><span>漫游北京<small>BEIJING TRAVEL</small></span></div>'
        )
        with menu.container(key="nav_page"):
            st.segmented_control(
                "功能导航", list(PAGES), format_func=PAGES.get, required=True, default=page,
                key=key, on_change=_change_page, args=(key,), label_visibility="collapsed", width="stretch",
            )
        with weather:
            _today()
    return page


def render_page_header(title: str, subtitle: str, seal: str = "") -> None:
    st.html(f'<header class="page-head"><h1>{escape(title)}</h1><p>{escape(subtitle)}</p></header>')


def tag_html(text: str, kind: str = "seal") -> str:
    css_class = "seal-tag" if kind == "seal" else "wash-tag"
    return f'<span class="{css_class}">{escape(text)}</span>'
