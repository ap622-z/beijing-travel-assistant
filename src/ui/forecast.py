"""One view of the Beijing forecast for date selection, the masthead and direct questions."""

from __future__ import annotations

from datetime import date, timedelta
from html import escape

import streamlit as st

from config import settings
from src.ui.places import month_day, weekday
from src.ui.services import cached_weather
from src.weather.client import (
    FOG_CODES, RAIN_CODES, SNOW_CODES, STORM_CODES, WeatherDay, WeatherError, WeatherReport, day_for, fetch_weather,
)
from src.weather.questions import forecast_dates


def weather_icon(day: WeatherDay | None) -> str:
    if not day or day.code == -1:
        return ":material/cloud_off:"
    if day.code in SNOW_CODES:
        return ":material/weather_snowy:"
    if day.code in STORM_CODES:
        return ":material/thunderstorm:"
    if day.code in FOG_CODES:
        return ":material/foggy:"
    if day.code in RAIN_CODES:
        return ":material/rainy:"
    return {0: ":material/sunny:", 3: ":material/cloud:"}.get(day.code, ":material/partly_cloudy_day:")


def _source(report: WeatherReport) -> str:
    note = " · 较早缓存，出发前请复核" if report.stale else ""
    return f"Open-Meteo · 北京市区 · {report.fetched_at:%m-%d %H:%M} 更新{note}"


def upcoming_days(report: WeatherReport) -> None:
    today = settings.beijing_now().date()
    rows = []
    for day in report.days:
        if today < day.day <= today + timedelta(days=6):
            label = f"{day.day.month}/{day.day.day} {weekday(day.day)}"
            rows.append(
                f'<div><span>{label}</span><b>{escape(day.text)}</b>'
                f'<span>{day.temperature_text}</span><span>{day.precipitation_text}</span></div>'
            )
    if rows:
        st.html('<section class="next-weather"><p>未来几天<span>降水概率</span></p>' + "".join(rows) + "</section>")
    st.caption(_source(report))


@st.fragment(parallel=True)
def preview_forecast(target: date) -> None:
    report, error = cached_weather(target)
    weather = day_for(report, target)
    if not weather or not report:
        st.caption(error or "所选日期暂无天气预报。")
        return
    label = "缓存预报" if report.stale else "出行天气"
    with st.container(key="preview_weather"):
        st.html(
            f'<div class="weather-strip {weather.risk}"><span>{label}</span>'
            f'<b>{escape(weather.text)}　{weather.temperature_text}</b>'
            f'<span>降水 {weather.precipitation_text}</span></div>'
        )
        if report.stale:
            st.caption(_source(report))
        elif weather.risk != "good":
            st.caption(" ".join(weather.advice))


def forecast_reply(question: str, *, trip: date | None, followup: bool, local_only: bool,
                   planning: bool = False) -> dict | None:
    """No user text or selected attraction is passed to a weather service or LLM."""
    today = settings.beijing_now().date()
    targets = forecast_dates(question, today, trip=trip, followup=followup, planning=planning)
    if targets is None:
        return None
    response = {"role": "assistant", "mode": "北京天气", "local_only": local_only, "forecast": True}
    if not targets or not any(0 <= (day - today).days < 7 for day in targets):
        response["content"] = (
            f"目前能查北京城区 {month_day(today)} 至 {month_day(today + timedelta(days=6))} 的逐日预报。"
            "其他日期、城市或具体小时的天气暂时无法确认。"
        )
        return response
    if local_only:
        try:
            report, error = fetch_weather(cache_only=True), ""
        except WeatherError as exc:
            report, error = None, str(exc)
    else:
        report, error = cached_weather()
    entries = [(target, day_for(report, target)) for target in targets if 0 <= (target - today).days < 7]
    if not report or not any(day for _, day in entries):
        response["content"] = error or "当前预报没有覆盖提到的日期，出发前请再确认。"
        return response
    if len(targets) == 1:
        target, current = entries[0]
        response["content"] = (
            f"**北京 · {month_day(target)}**　{current.text}，{current.temperature_text}。  \n"
            f"降水概率 {current.precipitation_text}，最大风速 {current.wind_text}。"
            f"\n\n{' '.join(current.advice)}"
        )
        response["day"] = target
        response["prefer_indoor"] = current.risk in ("caution", "bad")
    else:
        rows = [
            f"| {month_day(target)} | {value.text} | {value.temperature_text} | {value.precipitation_text} |"
            if value else f"| {month_day(target)} | 暂无预报 | — | — |" for target, value in entries
        ]
        response["content"] = "**北京逐日预报**\n\n| 日期 | 天气 | 气温 | 降水概率 |\n|---|---|---|---|\n" + "\n".join(rows)
        if len(entries) < len(targets):
            response["content"] += "\n\n仅列出预报范围内的日期。"
    response["forecast_source"] = _source(report)
    return response
