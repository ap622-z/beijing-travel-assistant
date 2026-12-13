"""Tests for Markdown / CSV itinerary export."""

from __future__ import annotations

import sys
import csv
import io
from datetime import date, time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config import settings
from src.kg.builder import load_attractions
from src.planner.export import plan_to_csv, plan_to_markdown
from src.planner.route_planner import RoutePlanner, RouteRequest
from src.weather.client import WeatherDay

PLAN_DATE = date(2026, 12, 8)


@pytest.fixture(scope="module")
def plan():
    planner = RoutePlanner(load_attractions(settings.ATTRACTIONS_JSON))
    request = RouteRequest(
        plan_date=PLAN_DATE,
        start_time=time(9, 0),
        duration_min=480,
        budget_cny=200,
        interests=("历史人文", "皇家建筑"),
        pace="标准",
    )
    return planner.plan(request)


def test_markdown_contains_summary_and_timeline(plan):
    weather = WeatherDay(
        day=PLAN_DATE,
        code=61,
        text="小雨",
        temp_max=6.0,
        temp_min=-3.0,
        precipitation_probability=65,
        wind_speed_max=18.0,
        risk="caution",
        advice=("有降水可能，请携带雨具。",),
    )
    text = plan_to_markdown(plan, weather=weather)

    assert "# 北京一日游行程" in text
    assert "2026-12-08" in text
    assert "小雨" in text
    assert "雨具" in text
    assert "## 时间轴" in text
    for stop in plan.attraction_stops:
        assert stop.name in text
    assert "Open-Meteo" in text


def test_markdown_without_weather(plan):
    text = plan_to_markdown(plan)
    assert "天气（" not in text
    assert "## 时间轴" in text


def test_csv_has_bom_header_and_rows(plan):
    text = plan_to_csv(plan)
    assert text.startswith("\ufeff")
    lines = [line for line in text.splitlines() if line.strip()]
    assert lines[0].lstrip("\ufeff").split(",")[0] == "顺序"
    assert len(lines) == len(plan.stops) + 1
    assert plan.attraction_stops[0].name in text

def test_exported_itinerary_accounts_for_transfers_and_venue_constraints(plan):
    rows = list(csv.DictReader(io.StringIO(plan_to_csv(plan).lstrip("\ufeff"))))
    assert sum(int(r[col]) for r in rows for col in ("游览/用餐(分)", "交通(分)", "等候(分)", "缓冲(分)")) == plan.used_minutes
    assert all(r["日期"] == plan.request.plan_date.isoformat() for r in rows)
    assert "15:30" in rows[0]["当日时段"]
    assert "不售当日票" in rows[0]["参观提醒"]
    assert "景山前街" in rows[0]["地点"]
    assert rows[1]["地点"].endswith("附近")
    md = plan_to_markdown(plan)
    assert "不售当日票" in md and "15:30" in md and "dpm.org.cn" in md
    assert "未计返程" in md


def test_weather_not_exported_for_a_different_visit_date(plan):
    weather = WeatherDay(
        day=date(2026, 12, 10), code=61, text="小雨", temp_max=6.0, temp_min=2.0,
        precipitation_probability=65, wind_speed_max=18.0, risk="caution", advice=("雨具",),
    )
    text = plan_to_markdown(plan, weather=weather)
    assert "小雨" not in text and "2026-12-10" not in text
