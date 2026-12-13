"""Shared cached data loaders used by multiple UI pages."""

from __future__ import annotations

import json
from datetime import date

import streamlit as st

from config import settings
from src.kg.builder import load_attractions
from src.weather.client import WeatherError, WeatherReport, fetch_weather


@st.cache_data(show_spinner=False)
def cached_attractions() -> list[dict]:
    return load_attractions(settings.ATTRACTIONS_JSON)


@st.cache_data(ttl=120, show_spinner=False)
def _forecast(today: date) -> tuple[WeatherReport | None, str]:
    try:
        return fetch_weather(), ""
    except WeatherError as exc:
        return None, str(exc)


def cached_weather(target: date | None = None) -> tuple[WeatherReport | None, str]:
    today = settings.beijing_now().date()
    if target is not None and not 0 <= (target - today).days < 7:
        return None, "所选日期暂不在未来 7 天的预报范围内。"
    return _forecast(today)


@st.cache_data(show_spinner=False)
def load_kg_overview() -> dict:
    path = settings.KG_OUTPUT_DIR / "kg_stats.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


@st.cache_data(show_spinner=False)
def load_rag_doc_count() -> int:
    try:
        with settings.KNOWLEDGE_DOCS_JSONL.open(encoding="utf-8") as handle:
            return sum(1 for line in handle if line.strip())
    except OSError:
        return 0
