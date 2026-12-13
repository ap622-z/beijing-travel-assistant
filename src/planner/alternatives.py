"""Find an actionable change when a visitor's chosen places do not fit."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, time, timedelta

from config import settings
from src.planner.route_planner import RoutePlan, RoutePlanner, RouteRequest, format_minutes
from src.planner.timing import durations
from src.tickets import price_for
from src.visits import WEEKDAYS, is_closed_on, visit_on


def describe_changes(req: RouteRequest, trial: RouteRequest) -> str:
    changes = []
    if trial.plan_date != req.plan_date:
        day = trial.plan_date
        changes.append(f"{day.month}月{day.day}日 {WEEKDAYS[day.weekday()]}")
    if trial.start_time != req.start_time:
        changes.append(trial.start_time.strftime("%H:%M") + " 出发")
    if trial.duration_min != req.duration_min:
        changes.append(f"时长 {format_minutes(trial.duration_min)}")
    if trial.budget_cny != req.budget_cny:
        changes.append(f"预算 {trial.budget_cny} 元")
    if trial.districts != req.districts:
        changes.append("加入" + "、".join(d for d in trial.districts if d not in req.districts))
    if trial.pace != req.pace:
        changes.append(trial.pace + "节奏")
    if trial.exclude_ids != req.exclude_ids:
        changes.append("解除必去景点的排除项")
    return " · ".join(changes)


def shortened_places(plan: RoutePlan) -> list[str]:
    manual = dict(plan.request.visit_minutes)
    return [stop.name for stop in plan.attraction_stops
            if stop.attraction["id"] in plan.request.must_ids
            and stop.attraction["id"] not in manual
            and stop.visit_minutes < stop.attraction.get("recommended_duration_min", 0)]


def suggest_request(planner: RoutePlanner, plan: RoutePlan, latest: date) -> RouteRequest | None:
    """Return a feasible draft for review, never change a visitor's saved plan."""
    request = plan.request
    chosen = [p for p in planner.attractions if p["id"] in request.must_ids]
    crowded = shortened_places(plan)
    if not chosen or (plan.stops and not crowded):
        return None
    if len(chosen) != len(request.must_ids) or len(chosen) > 5:
        return None

    new = request
    if not plan.stops:
        # Leave unrelated choices untouched. Do not silently cancel lunch or drop a place.
        required = set(request.must_ids)
        areas = list(request.districts)
        if areas:
            areas.extend(p["district"] for p in chosen if p["district"] not in areas)
        pace = request.pace
        if len(chosen) > settings.ROUTE_PACE[pace]["max_stops"]:
            pace = next(p for p, opts in settings.ROUTE_PACE.items() if opts["max_stops"] >= len(chosen))
        day = request.plan_date
        while day <= min(latest, request.plan_date + timedelta(days=7)) and any(
            is_closed_on(p, day) or (p["id"] in request.combo_ids and not visit_on(p, day).get("combo_note"))
            for p in chosen
        ):
            day += timedelta(days=1)
        if day > min(latest, request.plan_date + timedelta(days=7)):
            return None
        if (request.rail_start or request.rail_end) and day != request.plan_date:
            return None
        visits = [visit_on(p, day) for p in chosen]
        cost = sum(v["combo_price"] if v["id"] in request.combo_ids and v.get("combo_note")
                   else price_for(v, v["ticket_price_cny"], request.extra_tickets) for v in visits)
        new = replace(request, plan_date=day, pace=pace, budget_cny=max(request.budget_cny, cost),
                      districts=tuple(areas), exclude_ids=tuple(k for k in request.exclude_ids if k not in required))

    starts = [new.start_time]
    if new.start_time > time(8) and not new.rail_start:
        starts.append(time(8))
    fallback = None
    for start in starts:
        start_at = start.hour * 60 + start.minute
        latest_end = plan.end_dt.hour * 60 + plan.end_dt.minute
        for length in sorted({request.duration_min, *durations(start_at)}):
            if length < request.duration_min:
                continue
            if request.rail_end and start_at + length > latest_end:
                continue
            adjusted = replace(new, duration_min=length, start_time=start)
            if adjusted == request:
                continue
            candidate = planner.plan(adjusted)
            if not candidate.stops or (crowded and shortened_places(candidate)):
                continue
            # A little earlier can put a whole visit inside the separate inner courtyard window.
            late = any(
                s.attraction.get("core_window") and s.attraction["id"] in adjusted.must_ids
                and s.departure.hour * 60 + s.departure.minute > s.attraction["core_window"][2]
                for s in candidate.attraction_stops
            )
            if not late:
                return adjusted
            fallback = fallback or adjusted
    return fallback
