"""Minute-level transfer estimates, visiting windows and day sequence selection."""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from functools import lru_cache
from itertools import permutations

from config import settings
from src.kg.builder import haversine_km

STARTS = range(7 * 60, 17 * 60, 30)
RAIL_RESERVES = (0, 30, 45, 60, 90)


def durations(start: int) -> range:
    """Half-hour choices with a same-day finish, shared by the editor and chat."""
    return range(120, min(600, 23 * 60 + 30 - start) + 1, 30)


def valid_trip_window(start: int, duration: int) -> bool:
    """Chat may contain exact clock times between the editor's half-hour suggestions."""
    return STARTS[0] <= start <= STARTS[-1] and 120 <= duration <= 600 and start + duration <= 23 * 60 + 30


@dataclass(frozen=True, slots=True)
class EntryWindow:
    """A visitor's admission interval. Leaving after this interval is allowed."""

    place_id: str
    start: int
    end: int

    @property
    def label(self) -> str:
        if (self.start, self.end) == (0, 720):
            return "上午"
        if (self.start, self.end) == (720, 1440):
            return "下午"
        return f"{self.start // 60:02d}:{self.start % 60:02d}–{self.end // 60:02d}:{self.end % 60:02d}"


def transfer_estimates(distance_km: float) -> tuple[float, float]:
    """Return walking and riding estimates in minutes for the same pair of points."""
    city = min(settings.ROUTE_CITY_DISTANCE_KM, distance_km)
    outside = distance_km - city
    walking = distance_km * 1.2 * 60 / settings.ROUTE_WALK_SPEED_KMH
    moving = city / settings.ROUTE_AVERAGE_SPEED_KMH + outside / settings.ROUTE_SUBURBAN_SPEED_KMH
    riding = settings.ROUTE_TRANSFER_MINUTES + moving * settings.ROUTE_ROAD_FACTOR * 60
    return walking, riding


def _travel_minutes(distance_km: float) -> int:
    if distance_km < 0.05:
        return 0
    return math.ceil(min(transfer_estimates(distance_km)) / 5) * 5


@lru_cache(maxsize=4096)
def transfer(lat: float, lng: float, to_lat: float, to_lng: float) -> tuple[float, int]:
    km = haversine_km(lat, lng, to_lat, to_lng)
    return round(km, 2), _travel_minutes(km)


@dataclass(frozen=True, slots=True)
class Point:
    lat: float
    lng: float
    name: str = ""
    use: str = "both"

    @property
    def coords(self) -> tuple[float, float]:
        return self.lat, self.lng


def access_points(place: dict) -> tuple[Point, ...]:
    """Use verified visitor access points without changing KG centroids."""
    if points := place.get("access_points"):
        return tuple(Point(p["lat"], p["lng"], p["name"], p.get("use", "both")) for p in points)
    lat, lng = place.get("coordinates") or (place["lat"], place["lng"])
    return (Point(float(lat), float(lng)),)


@dataclass(frozen=True, slots=True)
class Leg:
    start: Point
    end: Point
    km: float
    minutes: int


@lru_cache(maxsize=4096)
def connect(exits: tuple[Point, ...], entries: tuple[Point, ...]) -> Leg:
    """Time inside the grounds belongs to the visit. Only count travel between sites."""
    if not exits or not entries:
        raise ValueError("缺少可用的入口或出口")
    return min(
        (Leg(start, end, *transfer(*start.coords, *end.coords)) for start in exits for end in entries),
        key=lambda leg: (leg.minutes, leg.km),
    )


@dataclass(slots=True)
class Option:
    place: dict
    open_min: int
    last_entry: int
    close_min: int
    recommended: int
    price: int
    interest: float
    matched: list[str]
    fixed_minutes: int = 0
    entries: tuple[Point, ...] = field(init=False)
    exits: tuple[Point, ...] = field(init=False)

    def __post_init__(self):
        points = access_points(self.place)
        allowed = self.place.get("entry_gates")
        self.entries = tuple(p for p in points if p.use != "out" and (not allowed or p.name in allowed))
        self.exits = tuple(p for p in points if p.use != "in")

    @property
    def target(self) -> int:
        return self.fixed_minutes or self.recommended

    def minimum(self, percent: int) -> int:
        return self.fixed_minutes or _minimum(self.recommended, percent)

    @property
    def latest_arrival(self) -> int:
        """Leave room for ordinary transfer delays before a timed admission closes."""
        if self.place.get("entry_window") or self.place.get("reservation_required") == "必须":
            margin = min(15, 5 * ((self.last_entry - self.open_min) // 15))
            return self.last_entry - max(1, margin)
        return self.last_entry - 1


@dataclass(slots=True)
class Slot:
    start: int
    duration: int
    wait: int
    lunch_before: int | None = None
    lunch_wait: int = 0
    lunch_after: int | None = None

    @property
    def end(self) -> int:
        return self.start + self.duration


def core_shortfall(option: Option, slot: Slot) -> int:
    """Missing minutes within a separately ticketed or earlier-closing area."""
    window = option.place.get("core_window")
    if not window:
        return 0
    opened, last, closed = window
    if slot.start >= last or slot.end <= opened:
        return slot.duration
    return max(0, opened - slot.start) + max(0, slot.end - closed)


def single_slot(option: Option, reached: int, end: int, lunch_by: int | None, pinned: bool) -> Slot | None:
    """Evaluate a visit before lunch and an alternative after lunch at the destination."""
    begin = max(reached, option.open_min)
    close = min(end, option.close_min)
    minimum = min(option.recommended, max(
        settings.ROUTE_MIN_VISIT_MINUTES,
        math.ceil(option.recommended * (0.5 if pinned else 0.65)),
    ))
    if begin > option.latest_arrival or close - begin < minimum:
        return None
    limit = min(lunch_by, close) if lunch_by is not None else close
    length = min(option.recommended, limit - begin)
    best = Slot(begin, length, begin - reached) if length >= minimum else None
    if lunch_by is None or length >= option.recommended:
        return best
    # If a transfer ends around noon, eat near the destination before entry.
    lunch = max(reached, settings.ROUTE_LUNCH_START_MIN)
    if lunch > lunch_by or lunch - reached > 30:
        return best
    after = lunch + settings.ROUTE_LUNCH_MINUTES
    begin = max(after, option.open_min)
    length = min(option.recommended, close - begin)
    if begin > option.latest_arrival or length < minimum:
        return best
    if best and length - best.duration <= lunch - reached:
        return best
    return Slot(begin, length, begin - after, lunch, lunch - reached)


@dataclass(slots=True)
class _Activity:
    """One visit, or a lunch break when option is None."""

    option: Option | None
    transfer: int
    earliest: int
    latest: int
    close: int
    duration: int
    before_visit: bool = False


def _with_lunch(visits: list[_Activity], lunch_by: int, buffer: int):
    """At each gap, compare eating before leaving with eating near the next stop."""
    length = settings.ROUTE_LUNCH_MINUTES
    for i, visit in enumerate(visits):
        meal = _Activity(None, 0, settings.ROUTE_LUNCH_START_MIN, lunch_by, lunch_by + length, length)
        later = visits[i + 1:]
        if later:
            later[0] = replace(later[0], transfer=later[0].transfer - buffer)
        yield visits[:i + 1] + [meal] + later
        # Moving the transfer to the meal keeps it from being counted again at entry.
        meal = replace(meal, transfer=visit.transfer, before_visit=True)
        if visit.option.place.get("entry_window"):
            meal.earliest = max(meal.earliest, min(lunch_by, visit.earliest - length))
        arrival = replace(visit, transfer=0)
        yield visits[:i] + [meal, arrival] + visits[i + 1:]


def _minimum(duration: int, percent: int) -> int:
    # Keep a five-minute grid without shortening below the minimum fraction.
    minutes = 5 * math.ceil((duration * percent / 100) / 5)
    return min(duration, max(settings.ROUTE_MIN_VISIT_MINUTES, minutes))


def _fit(activities: list[_Activity], start: int, end: int, percent: int) -> list[Slot] | None:
    """Reserve time backwards from each deadline, then spend any slack on actual visits."""
    departures = [0] * len(activities)
    deadline = end
    for i in reversed(range(len(activities))):
        step = activities[i]
        minimum = step.option.minimum(percent) if step.option else step.duration
        departures[i] = min(step.close, deadline)
        latest = min(step.latest, departures[i] - minimum)
        if latest < step.earliest:
            return None
        deadline = latest - step.transfer
    if deadline < start:
        return None

    now = start
    slots = []
    for i, step in enumerate(activities):
        reached = now + step.transfer
        begin = max(reached, step.earliest)
        length = min(step.duration, departures[i] - begin)
        if step.option is None and begin - reached > 30:
            # Preserve a booked afternoon entry even if the visitor has a free morning.
            if not (step.before_visit and activities[i + 1].option.place.get("entry_window")):
                return None
        slots.append(Slot(begin, length, begin - reached))
        now = begin + length
    return slots


def best_order(
    required: list[Option], origin: tuple[float, float], start: int, end: int,
    buffer: int, lunch_by: int | None, destination: Point | None = None, *, first: str = "", fixed: bool = False,
) -> dict[str, Slot]:
    """Compare at most five chosen places, not permutations of the whole catalogue.

    Maximise the time available at the shortest relative visit before favouring
    lower transit and wait times. An unfilled morning can still be extended by
    the ordinary planner, which then takes care of the remaining lunch break.
    """
    if not required:
        return {}
    if len(required) > 5:
        raise ValueError("一天最多指定 5 处景点。")
    best, best_rank = {}, None
    lunch_minutes = settings.ROUTE_LUNCH_MINUTES if lunch_by is not None else 0
    min_visits = sum(o.minimum(65) for o in required)
    if min_visits + (len(required) - 1) * buffer > end - start:
        return {}
    home = (Point(*origin),)
    orders = [tuple(required)] if fixed else permutations(required)
    for order in orders:
        if first and order[0].place["id"] != first:
            continue
        visits = []
        previous = home
        transit = 0
        for i, option in enumerate(order):
            minutes = connect(previous, option.entries).minutes
            transit += minutes + (buffer if i else 0)
            visits.append(_Activity(option, minutes + (buffer if i else 0), option.open_min,
                                     option.latest_arrival, option.close_min, option.target))
            previous = option.exits
        returning = connect(previous, (destination,)).minutes if destination else 0
        visit_end = end - returning
        if min_visits + transit > visit_end - start:
            continue
        candidates = [(visits, min(visit_end, settings.ROUTE_LUNCH_START_MIN) if lunch_by is not None else visit_end)]
        if lunch_by is not None and min_visits + transit + lunch_minutes - buffer <= visit_end - start:
            candidates.extend((trial, visit_end) for trial in _with_lunch(visits, lunch_by, buffer))
        for trial, finish in candidates:
            for percent in range(100, 64, -5):
                slots = _fit(trial, start, finish, percent)
                if slots is None:
                    continue
                visits_only = [slot for slot, step in zip(slots, trial) if step.option]
                # Outer gardens are still worth visiting before or after the
                # inner sights close. Count those minutes at half weight when
                # comparing otherwise feasible orders, preserving every minimum.
                gaps = [core_shortfall(place, slot) for place, slot in zip(order, visits_only)]
                fractions = [(s.duration - gap / 2) / place.target
                             for s, gap, place in zip(visits_only, gaps, order)]
                wait = sum(s.wait for s in slots)
                value = sum(s.duration for s in visits_only) - wait - sum(gaps)
                rank = (min(fractions), value, -transit - returning - wait, -transit - returning)
                if not best_rank or rank > best_rank:
                    for i, step in enumerate(trial):
                        if step.option is not None:
                            continue
                        meal = slots[i]
                        if step.before_visit:
                            slots[i + 1].lunch_before = meal.start
                            slots[i + 1].lunch_wait = meal.wait
                        else:
                            slots[i - 1].lunch_after = meal.start
                            slots[i - 1].lunch_wait = meal.wait
                    best_rank = rank
                    best = {o.place["id"]: slot for o, slot in zip(order, visits_only)}
                break
    return best
