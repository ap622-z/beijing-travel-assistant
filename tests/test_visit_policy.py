"""Regression checks for date-sensitive facts used across all four views."""

from datetime import date, time

import pytest

from config import settings
from src.kg.builder import load_attractions
from src.planner.route_planner import RoutePlanner, RouteRequest, is_closed_on
from src.rag.knowledge import build_knowledge_docs


@pytest.fixture(scope="module")
def places():
    return {r["id"]: r for r in load_attractions(settings.ATTRACTIONS_JSON)}


def _single(record, day, budget=200, start=9):
    request = RouteRequest(day, time(start), 480, budget, include_lunch=False)
    return RoutePlanner([record]).plan(request).attraction_stops


@pytest.mark.parametrize("key", ["shoubo", "tianwenguan", "guguanxiangtai"])
def test_tuesday_closure(places, key):
    assert not is_closed_on(places[key], date(2026, 12, 14))
    assert is_closed_on(places[key], date(2026, 12, 15))


def test_partial_closure_keeps_park_and_street_accessible(places):
    monday = date(2026, 12, 14)
    assert not is_closed_on(places["798"], monday)
    stops = _single(places["tiantan"], monday)
    assert stops[0].ticket == 10
    assert any("祈年殿" in text for text in stops[0].warnings)


def test_winter_budget_uses_off_season_before_filter(places):
    winter = date(2026, 12, 8)
    summer = date(2026, 7, 8)
    assert _single(places["gugong"], winter, 40)[0].ticket == 40
    assert not _single(places["gugong"], summer, 40)
    assert _single(places["gugong"], summer, 60)[0].ticket == 60
    assert places["gugong"]["ticket_price_cny"] == 60


def test_ticket_boundary_in_middle_of_month(places):
    assert _single(places["xiangshan"], date(2026, 11, 15))[0].ticket == 10
    assert _single(places["xiangshan"], date(2026, 11, 16))[0].ticket == 5


def test_last_admission_precedes_closing(places):
    example = dict(places["guobo"], recommended_duration_min=45)
    assert not _single(example, date(2026, 12, 8), start=16)
    assert _single(example, date(2026, 7, 8), start=16)


def test_facts_and_theme_docs_share_correct_closures(places):
    docs = {doc["doc_id"]: doc for doc in build_knowledge_docs()}
    monday = docs["theme:monday_closed"]["text"]
    assert "首都博物馆" not in monday
    assert "798艺术区" not in monday
    assert "周二" in docs["attraction:shoubo:facts"]["text"]
    assert "祈年殿" in docs["attraction:tiantan:facts"]["text"]
    assert "周一" in docs["attraction:tiantan:facts"]["text"]
    assert places["shoubo"]["reservation_required"] == "否"
    assert "首都博物馆" not in docs["theme:reservation"]["text"]
    assert "全天" not in places["tiananmen"]["open_hours"]
