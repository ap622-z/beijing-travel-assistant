"""Tests for the deterministic route planner."""

from __future__ import annotations

import sys
from datetime import date, time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config import settings
from src.kg.builder import load_attractions
from src.planner.route_planner import (
    RoutePlanner,
    RouteRequest,
    format_minutes,
    interest_match,
    is_closed_on,
    parse_open_hours,
)

WEEKDAY = date(2026, 12, 8)  # Tuesday
MONDAY = date(2026, 12, 7)


@pytest.fixture(scope="module")
def planner():
    return RoutePlanner(load_attractions(settings.ATTRACTIONS_JSON))


def _request(**overrides):
    params = dict(
        plan_date=WEEKDAY,
        start_time=time(9, 0),
        duration_min=480,
        budget_cny=200,
        interests=("历史人文", "皇家建筑"),
        pace="标准",
    )
    params.update(overrides)
    return RouteRequest(**params)


def test_parse_seasonal_hours():
    text = "08:30-17:00（4-10月）；08:30-16:30（11-3月）"
    assert parse_open_hours(text, 7) == (8 * 60 + 30, 17 * 60)
    assert parse_open_hours(text, 12) == (8 * 60 + 30, 16 * 60 + 30)
    assert parse_open_hours("全天开放", 12) == (0, 24 * 60)
    assert parse_open_hours("09:00-17:00（16:00停止入馆）", 12) == (9 * 60, 17 * 60)
    assert parse_open_hours("08:00-18:00", None) == (8 * 60, 18 * 60)
    assert parse_open_hours("", 12) is None


def test_core_sight_hours_are_conservative():
    text = "06:00-21:00（4-10月）；06:30-21:00（11-3月）；核心景点08:00-17:00"
    assert parse_open_hours(text, 12) == (8 * 60, 17 * 60)


def test_closed_on_monday():
    record = {"closed_days": "周一"}
    assert is_closed_on(record, MONDAY)
    assert not is_closed_on(record, WEEKDAY)
    assert not is_closed_on({"closed_days": ""}, MONDAY)


def test_interest_match():
    gugong = {"name": "故宫博物院", "tags": "皇家建筑;世界遗产", "suitable_for": "历史爱好者"}
    score, matched = interest_match(gugong, ("历史人文", "皇家建筑"))
    assert score == 1.0
    assert set(matched) == {"历史人文", "皇家建筑"}
    score, matched = interest_match(gugong, ("亲子出游",))
    assert score < 0.5
    assert matched == []


def test_plan_respects_time_budget_and_order(planner):
    request = _request()
    plan = planner.plan(request)

    assert plan.attraction_stops
    assert plan.total_ticket <= request.budget_cny
    assert plan.used_minutes <= request.duration_min
    assert plan.stops[0].name == "故宫博物院"
    assert plan.meal_stop is not None

    for stop in plan.stops:
        assert stop.departure <= plan.end_dt
    for left, right in zip(plan.stops, plan.stops[1:]):
        assert left.departure <= right.arrival
    for stop in plan.attraction_stops:
        assert stop.visit_minutes >= settings.ROUTE_MIN_VISIT_MINUTES
        assert set(stop.score_detail) == {
            "interest",
            "time_fit",
            "travel",
            "diversity",
            "cost",
            "synergy",
        }


def test_monday_closed_attractions_are_skipped(planner):
    plan = planner.plan(_request(plan_date=MONDAY))
    assert plan.attraction_stops
    for stop in plan.attraction_stops:
        assert not is_closed_on(stop.attraction, MONDAY)
    names = {stop.name for stop in plan.attraction_stops}
    assert "故宫博物院" not in names
    assert "中国国家博物馆" not in names


def test_zero_budget_only_selects_free_attractions(planner):
    plan = planner.plan(_request(budget_cny=0, interests=()))
    assert plan.attraction_stops
    assert plan.total_ticket == 0
    for stop in plan.attraction_stops:
        assert stop.ticket == 0


def test_district_filter(planner):
    plan = planner.plan(_request(districts=("海淀区",), interests=()))
    assert plan.attraction_stops
    for stop in plan.attraction_stops:
        assert stop.attraction["district"] == "海淀区"


def test_impossible_filter_returns_empty_plan(planner):
    plan = planner.plan(_request(districts=("不存在区",)))
    assert plan.stops == []
    assert plan.notes


def test_pace_limits_stop_count(planner):
    relaxed = planner.plan(_request(pace="轻松", duration_min=600, budget_cny=600))
    assert len(relaxed.attraction_stops) <= 3
    compact = planner.plan(_request(pace="紧凑", duration_min=600, budget_cny=600))
    assert len(compact.attraction_stops) <= 5


def test_warnings_include_reservation(planner):
    plan = planner.plan(_request())
    gugong = next(stop for stop in plan.attraction_stops if stop.name == "故宫博物院")
    assert any("预约" in warning for warning in gugong.warnings)
    assert gugong.ticket == 40  # December is off-season.


def test_exclude_ids_removes_attractions(planner):
    baseline = planner.plan(_request())
    assert baseline.attraction_stops
    excluded = baseline.attraction_stops[0].attraction["id"]
    excluded_name = baseline.attraction_stops[0].name

    plan = planner.plan(_request(exclude_ids=(excluded,)))
    names = {stop.name for stop in plan.attraction_stops}
    assert excluded_name not in names
    assert any("排除" in note for note in plan.notes)


def test_format_minutes():
    assert format_minutes(0) == "0 分钟"
    assert format_minutes(90) == "1 小时 30 分钟"
    assert format_minutes(120) == "2 小时"

def test_first_stop_respects_constraints(planner):
    plan = planner.plan(_request(first_id="yiheyuan"))
    assert plan.attraction_stops[0].attraction["id"] == "yiheyuan"
    alternative = planner.plan(_request(first_id="yiheyuan", exclude_ids=("yiheyuan",)))
    assert alternative.attraction_stops
    assert all(stop.attraction["id"] != "yiheyuan" for stop in alternative.attraction_stops)


def test_no_buffer_after_final_visit(planner):
    plan = RoutePlanner(planner.attractions[:1]).plan(_request(include_lunch=False))
    assert plan.total_buffer == 0
    assert plan.used_minutes == (plan.stops[-1].departure - plan.start_dt).seconds // 60
    assert not RoutePlanner([]).plan(_request()).stops
