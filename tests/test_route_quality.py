"""End-to-end scheduling invariants across the options in the route form."""

from datetime import date, time
from itertools import product

import pytest

from src.planner.route_planner import RoutePlanner, RouteRequest


@pytest.fixture(scope="module")
def planner():
    return RoutePlanner()


def itinerary(planner, **options):
    params = dict(plan_date=date(2026, 12, 8), start_time=time(9), duration_min=480, budget_cny=200)
    return planner.plan(RouteRequest(**{**params, **options}))


def test_all_day_routes_reserve_lunch_even_if_long_visit_overlaps(planner):
    for start in (8, 9, 10, 11):
        for key in ("gugong", "yiheyuan", "badaling", "guobo"):
            plan = itinerary(planner, first_id=key, duration_min=600, start_time=time(start))
            assert plan.attraction_stops[0].attraction["id"] == key
            assert plan.meal_stop is not None, (start, key)
            assert time(11, 30) <= plan.meal_stop.arrival.time() <= time(13, 30)
            assert plan.meal_stop.visit_minutes == plan.total_meal == 60


def test_short_morning_does_not_claim_60_minute_lunch(planner):
    plan = itinerary(planner, start_time=time(8), duration_min=240)
    assert plan.meal_stop is None
    assert any("午餐" in note for note in plan.notes)
    assert not itinerary(planner, include_lunch=False).meal_stop


def test_same_start_has_no_phantom_trip(planner):
    first = itinerary(planner, first_id="tiananmen").stops[0]
    assert first.name == "天安门广场"
    assert first.distance_km < 0.05 and first.travel_minutes == 0


def test_far_trip_has_a_real_visit_and_no_unrelated_city_detour(planner):
    plan = itinerary(planner, first_id="badaling", interests=("长城郊游",),
                     districts=("延庆区",), start_time=time(8), duration_min=600)
    assert len(plan.attraction_stops) == 1
    assert plan.attraction_stops[0].visit_minutes >= 165
    assert 90 <= plan.total_travel <= 165
    assert plan.meal_stop


def test_indoor_preference_works_without_breaking_pinned_stop(planner):
    for topic in ("亲子出游", "博物馆展馆", "历史人文"):
        plan = itinerary(planner, interests=(topic,), prefer_indoor=True)
        assert plan.attraction_stops[0].attraction["indoor"] == "室内"
        assert all(s.attraction["indoor"] != "室外" for s in plan.attraction_stops)
    pinned = itinerary(planner, prefer_indoor=True, first_id="tiantan")
    assert pinned.attraction_stops[0].attraction["id"] == "tiantan"


def test_unavailable_first_stop_explains_specific_constraint(planner):
    closed = itinerary(planner, first_id="shoubo")
    assert "首都博物馆" in "".join(closed.notes) and "周二" in "".join(closed.notes)
    over = itinerary(planner, first_id="gugong", budget_cny=0)
    assert "故宫" in "".join(over.notes) and "40 元" in "".join(over.notes)
    empty = itinerary(planner, first_id="badaling", districts=("延庆区",), duration_min=240, budget_cny=0)
    assert not empty.stops and "八达岭" in "".join(empty.notes)


def test_no_affordable_preference_is_reported(planner):
    plan = itinerary(planner, interests=("长城郊游",), budget_cny=0)
    assert not plan.total_ticket and plan.attraction_stops
    assert any("长城郊游" in note for note in plan.notes)


def test_full_schedule_invariants(planner):
    for day, start, hours, pace, lunch, budget in product(
        [date(2026, 7, 9), date(2026, 12, 14), date(2026, 12, 15)],
        [time(8), time(9, 30), time(11)], [4, 6, 8, 10],
        ["轻松", "标准", "紧凑"], [True, False], [0, 40, 200],
    ):
        plan = itinerary(planner, plan_date=day, start_time=start, duration_min=hours * 60,
                         pace=pace, budget_cny=budget, include_lunch=lunch, interests=("摄影打卡", "亲子出游"))
        assert plan.stops and plan.used_minutes <= plan.request.duration_min
        assert sum(s.ticket for s in plan.stops) == plan.total_ticket <= budget
        assert plan.used_minutes * 60 == (plan.stops[-1].departure - plan.start_dt).total_seconds()
        assert len({s.attraction["id"] for s in plan.stops}) == len(plan.stops)
        assert sum(s.travel_minutes for s in plan.stops) == plan.total_travel
        assert sum(s.wait_minutes for s in plan.stops) == plan.total_wait
        assert [s.order for s in plan.stops] == list(range(1, len(plan.stops) + 1))
        if plan.stops[-1].departure.hour >= 14 and lunch:
            assert plan.meal_stop
        if not lunch:
            assert not plan.meal_stop
        for prev, stop in zip(plan.stops, plan.stops[1:]):
            assert prev.departure <= stop.arrival
        for stop in plan.attraction_stops:
            enter = stop.arrival.hour * 60 + stop.arrival.minute
            start_min, end_min = stop.attraction["visit_window"]
            assert start_min <= enter < stop.attraction["last_entry"] <= end_min
            assert enter + stop.visit_minutes <= end_min
            assert stop.visit_minutes >= .65 * stop.attraction["recommended_duration_min"]


def test_requested_places_fit_together_or_report_the_conflict(planner):
    chosen = ("gugong", "jingshan")
    plan = itinerary(planner, must_ids=chosen)
    assert set(chosen) <= {s.attraction["id"] for s in plan.attraction_stops}
    assert plan.meal_stop and plan.used_minutes * 60 == (plan.stops[-1].departure - plan.start_dt).total_seconds()
    closed = itinerary(planner, must_ids=chosen, plan_date=date(2026, 12, 14))
    assert not closed.stops and "故宫" in "".join(closed.notes)
    expensive = itinerary(planner, must_ids=chosen, budget_cny=40)
    assert not expensive.stops and "42 元" in "".join(expensive.notes)


def test_landmark_start_and_return_are_timed(planner):
    plan = itinerary(planner, must_ids=("guobo", "gugong"), origin_id="qianmen", include_return=True)
    assert plan.return_stop and "前门" in plan.start_name
    assert plan.return_stop.arrival <= plan.end_dt
    assert plan.used_minutes == (plan.return_stop.arrival - plan.start_dt).total_seconds() / 60
    assert len(plan.attraction_stops) >= 2
    assert all(stop.kind == "attraction" for stop in plan.attraction_stops)
