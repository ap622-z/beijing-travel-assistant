"""Deterministic day-route planner over the curated Beijing attractions.

The planner combines interest matching, opening-hours checks, travel-time
estimates, budget limits and the curated recommendation pairs from the
knowledge graph. It does not call any LLM, so results are reproducible.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta

from config import settings
from src.kg.builder import load_attractions
from src.kg.schema import RECOMMENDED_PAIRS
from src.planner.timing import (
    EntryWindow, Option, Point, Slot, access_points, best_order, connect, core_shortfall, single_slot, transfer,
)
from src.tickets import OptionPrice, option_price, price_for
from src.transit import arrival_choices, arrival_for, transit_guide, trip_stations
from src.visits import WEEKDAYS, advance_notice, booking_guide, is_closed_on, visit_on

INTEREST_OPTIONS: dict[str, list[str]] = {
    "历史人文": ["历史", "皇家", "世界遗产", "王府", "寺庙", "陵寝", "古观象台", "科举"],
    "皇家建筑": ["皇家", "中轴线", "宫殿", "祭坛", "太庙", "陵寝", "王府"],
    "博物馆展馆": ["博物馆", "展览", "画廊", "美术馆", "天文馆"],
    "公园自然": ["公园", "湖景", "植物", "红叶", "登高", "园林"],
    "胡同街区": ["胡同", "历史街区", "老字号"],
    "摄影打卡": ["摄影", "拍照", "夜景", "建筑", "灯光"],
    "亲子出游": ["亲子", "家庭", "动物园", "天文馆", "科普"],
    "美食购物": ["美食", "购物", "商业", "小吃", "步行街"],
    "长城郊游": ["长城", "陵寝", "郊野", "关隘"],
    "祈福寺庙": ["寺庙", "祈福", "佛教", "道教"],
}

TIME_RANGE_RE = re.compile(r"(\d{1,2}):(\d{2})\s*[-—–~至]\s*(\d{1,2}):(\d{2})")
MONTH_RANGE_RE = re.compile(r"[（(]\s*(\d{1,2})\s*[-—–~]\s*(\d{1,2})\s*月\s*[）)]")

RECOMMENDED_PAIR_REASONS = {
    frozenset((left, right)): reason for left, right, reason in RECOMMENDED_PAIRS
}


@dataclass(frozen=True)
class PlaceFilter:
    """One explicit, removable visitor requirement, separate from ranking preferences."""
    label: str
    matches: frozenset[str]
    via: str = ""


def transit_filter(via: str, places: list[dict]) -> PlaceFilter:
    matches = frozenset(r["id"] for r in places if any(
        via in (ref["station"], *ref["lines"]) for ref in arrival_choices(r)
    ))
    return PlaceFilter(via + "可达", matches, via)


@dataclass(frozen=True)
class RouteRequest:
    plan_date: date
    start_time: time
    duration_min: int
    budget_cny: int
    interests: tuple[str, ...] = ()
    districts: tuple[str, ...] = ()
    pace: str = "标准"
    prefer_indoor: bool = False
    include_lunch: bool = True
    exclude_ids: tuple[str, ...] = ()
    first_id: str = ""
    must_ids: tuple[str, ...] = ()
    origin_id: str = ""
    include_return: bool = False
    only_selected: bool = False
    combo_ids: tuple[str, ...] = ()
    filters: tuple[PlaceFilter, ...] = ()
    keep_order: bool = False
    visit_minutes: tuple[tuple[str, int], ...] = ()
    entry_windows: tuple[EntryWindow, ...] = ()
    destination_id: str = ""
    extra_tickets: tuple[str, ...] = ()
    station_reserve: int = 0

    @property
    def separate_destination(self) -> bool:
        return bool(self.destination_id and self.destination_id != self.origin_id)

    @property
    def rail_start(self) -> bool:
        return trip_stations().get(self.origin_id, {}).get("kind") == "rail"

    @property
    def rail_end(self) -> bool:
        if self.destination_id:
            return trip_stations().get(self.destination_id, {}).get("kind") == "rail"
        return self.include_return and self.rail_start

    @property
    def station_note(self) -> str:
        start = "出发时间从出站后算起。" if self.rail_start else ""
        end = "到站时间按抵达站区估算，请另留安检与候车时间。" if self.rail_end else ""
        if self.rail_end and self.station_reserve:
            deadline = datetime.combine(self.plan_date, self.start_time) + timedelta(minutes=self.duration_min)
            target = deadline - timedelta(minutes=self.station_reserve)
            end = (f"在 {clock(deadline)} 前留出 {self.station_reserve} 分钟候车，目标 {clock(target)} 前到站。"
                   "进站、安检与检票耗时请另行核实。")
        if any(trip_stations().get(key, {}).get("kind") in {"bus", "metro"}
               for key in (self.origin_id, self.destination_id)):
            start += "按站点附近估算，具体出入口和过街时间请查地图。"
        return start + end


@dataclass
class RouteStop:
    order: int
    kind: str
    attraction: dict
    arrival: datetime
    departure: datetime
    visit_minutes: int
    travel_minutes: int = 0
    distance_km: float = 0.0
    wait_minutes: int = 0
    ticket: int = 0
    score: float = 0.0
    score_detail: dict = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    buffer_minutes: int = 0
    entry: Point | None = None
    exit: Point | None = None
    extra: OptionPrice | None = None

    @property
    def access(self) -> str:
        if not self.entry or not self.entry.name:
            return self.attraction.get("access_note", "")
        if self.entry.use == "meet":
            if self.exit and self.exit != self.entry:
                return f"{self.entry.name}附近会合 → {self.exit.name}附近离开"
            return f"会合点 · {self.entry.name}附近"
        if self.exit and self.exit != self.entry:
            return f"{self.entry.name}进 → {self.exit.name}出"
        return f"建议走{self.entry.name}"

    @property
    def booking(self) -> str:
        return booking_guide(self.attraction, self.arrival.date(), self.arrival)

    @property
    def uses_combo(self) -> bool:
        return self.ticket == self.attraction.get("combo_price")

    @property
    def transit_ref(self) -> dict:
        return arrival_for(self.attraction, self.entry.name if self.entry else "")

    @property
    def transit(self) -> str:
        return transit_guide(self.attraction, self.entry.name if self.entry else "")

    @property
    def sights(self) -> str:
        extra = self.attraction.get("combo_route_sights", "") if self.uses_combo else ""
        sights = (extra or self.attraction.get("route_sights", "")).replace(";", " · ")
        return " · ".join((*self.extra.names, sights)) if self.extra else sights

    @property
    def ticket_kind(self) -> str:
        if self.extra:
            return self.extra.kind
        if self.uses_combo:
            return self.attraction["combo_name"]
        return "大门票" if self.attraction.get("combo_price") else self.attraction.get("ticket_label", "")

    @property
    def combo_unavailable(self) -> str:
        place = self.attraction
        if not place.get("combo_price"):
            return "暂无其他票型资料"
        if not place.get("combo_note"):
            return "部分区域可能关闭，请核实当日安排"
        arrival = self.arrival.hour * 60 + self.arrival.minute
        if cutoff := place.get("combo_cutoff"):
            if arrival >= cutoff:
                return f"已过{place['combo_name']}入园时间"
        if window := place.get("core_window"):
            start, last, end = window
            if arrival >= last or min(end, arrival + self.visit_minutes) - max(start, arrival) < 30:
                return f"{place['core_label']}可用时间不足半小时，建议只计大门票"
        return ""

    @property
    def name(self) -> str:
        return str(self.attraction.get("name", ""))

    @property
    def is_meal(self) -> bool:
        return self.kind == "meal"

    @property
    def is_return(self) -> bool:
        return self.kind == "return"


@dataclass
class RoutePlan:
    request: RouteRequest
    stops: list[RouteStop]
    notes: list[str]
    start_name: str
    start_dt: datetime
    end_dt: datetime
    start_lat: float = 0.0
    start_lng: float = 0.0
    total_ticket: int = 0
    total_visit: int = 0
    total_travel: int = 0
    total_wait: int = 0
    total_buffer: int = 0
    total_meal: int = 0

    @property
    def attraction_stops(self) -> list[RouteStop]:
        return [stop for stop in self.stops if stop.kind == "attraction"]

    @property
    def return_stop(self) -> RouteStop | None:
        return self.stops[-1] if self.stops and self.stops[-1].is_return else None

    @property
    def finish_label(self) -> str:
        if not self.return_stop:
            return "末站结束"
        return "到达车站" if self.request.separate_destination else "回到起点"

    @property
    def station_note(self) -> str:
        note = self.request.station_note
        if self.tight_connection:
            note = f"预计到站距 {clock(self.end_dt)} {self.margin_label}。" + note
        return note

    @property
    def tight_connection(self) -> bool:
        return self.request.rail_end and self.return_stop is not None and self.remaining_minutes < 30

    @property
    def margin_label(self) -> str:
        return f"仅余 {self.remaining_minutes} 分钟" if self.remaining_minutes else "没有余量"

    @property
    def meal_stop(self) -> RouteStop | None:
        return next((stop for stop in self.stops if stop.is_meal), None)

    @property
    def used_minutes(self) -> int:
        return (
            self.total_visit
            + self.total_travel
            + self.total_wait
            + self.total_buffer
            + self.total_meal
        )

    @property
    def remaining_minutes(self) -> int:
        return max(0, self.request.duration_min - self.used_minutes)

    @property
    def leftover_budget(self) -> int:
        return max(0, self.request.budget_cny - self.total_ticket)

    def change_ticket(self, key: str) -> RoutePlan:
        """Reprice one stop without rescheduling or mutating the current plan."""
        stop = next((s for s in self.attraction_stops if s.attraction["id"] == key), None)
        if stop is None or not stop.attraction.get("combo_price"):
            raise ValueError("这处景点没有可切换的票型")
        selected = [k for k in self.request.combo_ids if k != key]
        price = stop.attraction["ticket_price_cny"]
        if not stop.uses_combo:
            if reason := stop.combo_unavailable:
                raise ValueError(reason)
            selected.append(key)
            price = stop.attraction["combo_price"]
        total = self.total_ticket + price - stop.ticket
        if total > self.request.budget_cny:
            raise ValueError(f"还差 {total - self.request.budget_cny} 元，请先调整门票预算")
        updated = [replace(s, ticket=price) if s is stop else s for s in self.stops]
        return replace(self, request=replace(self.request, combo_ids=tuple(selected)), stops=updated, total_ticket=total)

    def change_extras(self, key: str, choices: tuple[str, ...]) -> RoutePlan:
        stop = next(s for s in self.attraction_stops if s.attraction["id"] == key)
        base = stop.attraction["ticket_price_cny"]
        quote = option_price(stop.attraction, base, choices)
        price = quote.price if quote else base
        total = self.total_ticket - stop.ticket + price
        if total > self.request.budget_cny:
            raise ValueError(f"超出预算 {total - self.request.budget_cny} 元，请先调整门票预算")
        updated = [replace(s, extra=quote, ticket=price) if s is stop else s for s in self.stops]
        selected = tuple(name for s in updated if s.extra for name in s.extra.names)
        return replace(self, request=replace(self.request, extra_tickets=selected), stops=updated, total_ticket=total)


def _month_matches(start: int, end: int, month: int) -> bool:
    if start <= end:
        return start <= month <= end
    return month >= start or month <= end


def parse_open_hours(text: str, month: int | None = None) -> tuple[int, int] | None:
    """Parse a free-text opening-hours field into (open_min, close_min).

    Seasonal ranges such as ``08:30-17:00（4-10月）；08:30-16:30（11-3月）``
    are resolved against ``month``. Unqualified ranges (for example core
    sight hours) are intersected with the seasonal range to stay conservative.
    """
    text = str(text or "")
    if not text:
        return None
    if "全天" in text:
        return 0, 24 * 60
    matches = list(TIME_RANGE_RE.finditer(text))
    if not matches:
        return None

    qualified: list[tuple[int, int]] = []
    unqualified: list[tuple[int, int]] = []
    for match in matches:
        open_min = int(match.group(1)) * 60 + int(match.group(2))
        close_min = int(match.group(3)) * 60 + int(match.group(4))
        tail = text[match.end() : match.end() + 16]
        month_match = MONTH_RANGE_RE.search(tail)
        if month_match:
            start_month = int(month_match.group(1))
            end_month = int(month_match.group(2))
            if month is not None and _month_matches(start_month, end_month, month):
                qualified.append((open_min, close_min))
            continue
        unqualified.append((open_min, close_min))

    if not qualified and not unqualified:
        return None
    if qualified and unqualified:
        open_min = max(item[0] for item in qualified + unqualified)
        close_min = min(item[1] for item in qualified + unqualified)
        if open_min < close_min:
            return open_min, close_min
    return (qualified or unqualified)[0]


def interest_match(record: dict, interests: tuple[str, ...]) -> tuple[float, list[str]]:
    if not interests:
        return 0.5, []
    # Names and aliases are for search. “王府井” is a shopping street, not a 王府.
    haystack = " ".join(str(record.get(key, "")) for key in ("category", "tags", "suitable_for"))
    matched = [
        label
        for label in interests
        if any(keyword in haystack for keyword in INTEREST_OPTIONS.get(label, []))
    ]
    if not matched:
        return 0.15, []
    score = min(1.0, 0.45 + 0.55 * len(matched) / len(interests))
    return round(score, 4), matched


def _at_minutes(day: date, minutes: int) -> datetime:
    return datetime.combine(day, time(0, 0)) + timedelta(minutes=minutes)


def _fmt_clock(value: datetime) -> str:
    return value.strftime("%H:%M")


class RoutePlanner:
    def __init__(
        self,
        attractions: list[dict] | None = None,
        start_point: dict | None = None,
    ) -> None:
        self.attractions = load_attractions() if attractions is None else attractions
        self.start_point = start_point or settings.ROUTE_START_POINT
        self.start_lat = float(self.start_point["lat"])
        self.start_lng = float(self.start_point["lng"])
        self.start_name = str(self.start_point["name"])

    def _origin(self, request: RouteRequest) -> tuple[str, float, float]:
        if request.origin_id:
            if station := trip_stations().get(request.origin_id):
                return station["name"] + "附近", station["lat"], station["lng"]
            for place in self.attractions:
                if place["id"] == request.origin_id:
                    point = next(p for p in access_points(place) if p.use != "out")
                    return place["name"] + point.name + "附近", point.lat, point.lng
            raise ValueError("未找到所选出发地标")
        return self.start_name, self.start_lat, self.start_lng

    @staticmethod
    def _destination(request: RouteRequest, origin: Point) -> Point | None:
        if request.separate_destination:
            if station := trip_stations().get(request.destination_id):
                return Point(station["lat"], station["lng"], station["name"] + "附近")
            raise ValueError("未找到所选到达车站")
        return origin if request.include_return or request.destination_id else None

    def _options(self, request: RouteRequest, notes: list[str]) -> list[Option]:
        options = []
        lead_time = (request.plan_date - settings.beijing_now().date()).days
        fixed = {k: v for k, v in request.visit_minutes if k in request.must_ids}
        appointments = {e.place_id: e for e in request.entry_windows if e.place_id in request.must_ids}
        via = next((f.via for f in request.filters if f.via), "")
        for record in self.attractions:
            record_id = record["id"]
            rejection = ""
            if record_id in request.exclude_ids:
                rejection = "已排除"
            elif unmet := next((f for f in request.filters if record_id not in f.matches), None):
                rejection = f"不满足「{unmet.label}」"
            elif request.districts and record["district"] not in request.districts:
                rejection = "不在所选区域内"
            elif is_closed_on(record, request.plan_date):
                rejection = f"{WEEKDAYS[request.plan_date.weekday()]}通常闭馆"
            elif (0 <= lead_time < record.get("advance_days", 0)
                  and record_id != request.first_id and record_id not in request.must_ids):
                # A visitor who already holds a ticket can explicitly request this venue.
                continue
            if not rejection:
                place = visit_on(record, request.plan_date)
                price = price_for(place, int(place.get("ticket_price_cny") or 0), request.extra_tickets)
                if record_id in request.combo_ids:
                    if place.get("combo_note"):
                        price = place["combo_price"]
                    elif place.get("partial_today"):
                        rejection = f"的{place['core_label']}通常关闭，无法安排{place['combo_name']}（{place['combo_includes']}）"
                    else:
                        rejection = f"当天的{place['combo_name']}开放范围待核实，请改选大门票或其他日期"
                if not rejection and price > request.budget_cny:
                    rejection = f"当日门票 {price} 元，超过预算"
            if rejection:
                if record_id in request.must_ids:
                    notes.append(f"必去景点「{record['name']}」{rejection}。")
                elif record_id == request.first_id:
                    notes.append(f"首站「{record['name']}」{rejection}，未排入路线。")
                continue
            hours = place.get("visit_window") or parse_open_hours(place.get("open_hours", ""), request.plan_date.month)
            opening, closing = hours or (0, settings.ROUTE_OPEN_DAY_END_MIN)
            cutoff = int(place.get("last_entry", closing))
            if price == place.get("combo_price"):
                cutoff = min(cutoff, place.get("combo_cutoff") or cutoff)
                if window := place.get("core_window"):
                    opening = max(opening, window[0])
                    cutoff = min(cutoff, window[1], window[2] - 29)
            if appointment := appointments.get(record_id):
                opening = max(opening, appointment.start)
                cutoff = min(cutoff, appointment.end)
                if opening >= cutoff:
                    notes.append(f"「{record['name']}」指定的入场时段 {appointment.label} 与当天可入场时间不符，请核对。")
                    continue
                place = {**place, "entry_window": appointment.label}
            if via:
                entrances = [ref["gate"] for ref in arrival_choices(place)
                             if ref.get("gate") and via in (ref["station"], *ref["lines"])]
                if entrances:
                    place = {**place, "entry_gates": entrances}
            score, matched = interest_match(place, request.interests)
            options.append(Option(
                place, opening, cutoff, closing,
                int(place.get("recommended_duration_min") or 60), price, score, matched,
                fixed_minutes=fixed.get(record_id, 0),
            ))
        return options

    def plan(self, request: RouteRequest) -> RoutePlan:
        return self._schedule(request)

    @staticmethod
    def _before_booking(
        request: RouteRequest, options: list[Option], required: list[Option], original: dict[str, Slot],
        args: tuple, spent: int,
    ) -> dict[str, Slot]:
        """Use a free morning before a timed entry, keeping every required visit intact."""
        wait = sum(slot.wait + slot.lunch_wait for slot in original.values())
        if wait < 75:
            return original
        by_id = {o.place["id"]: o for o in required}
        sequence = [by_id[key] for key in original]
        if not sequence[0].place.get("entry_window"):
            return original
        best, score = original, -1.0
        for option in options:
            key = option.place["id"]
            if key in original or spent + option.price > request.budget_cny:
                continue
            leg = connect(option.exits, sequence[0].entries)
            if leg.minutes > 35 or (request.prefer_indoor and option.place["indoor"] == "室外"):
                continue
            trial = best_order([option, *sequence], *args, fixed=True)
            if not trial or any(trial[k].duration < s.duration for k, s in original.items()):
                continue
            if trial[key].duration < option.recommended * 0.8:
                continue
            saved = wait - sum(slot.wait + slot.lunch_wait for slot in trial.values())
            if saved < 45:
                continue
            extra_booking = 45 if option.place.get("reservation_required") == "必须" else 0
            value = (trial[key].duration + 50 * option.interest - 2 * leg.minutes
                     - core_shortfall(option, trial[key]) - extra_booking)
            if value > score:
                best, score = trial, value
        return best

    def _required_stops(
        self, request: RouteRequest, options: list[Option], order: tuple[str, ...],
        start: int, end: int, lunch_by: int | None, notes: list[str],
    ) -> dict[str, Slot]:
        """Plan every must-see as a unit. Never return a partially fulfilled set."""
        pace = settings.ROUTE_PACE.get(request.pace, settings.ROUTE_PACE["标准"])
        ids = order or tuple(dict.fromkeys(request.must_ids))
        if len(ids) > pace["max_stops"]:
            notes.append(f"已选 {len(ids)} 处，{request.pace}节奏最多安排 {pace['max_stops']} 处。请调整节奏或减少景点。")
            return {}
        by_id = {o.place["id"]: o for o in options}
        if not all(key in by_id for key in ids):
            if not any("必去景点" in note for note in notes):
                notes.append("部分必去景点在所选条件下不可用。")
            return {}
        required = [by_id[key] for key in ids]
        amount = sum(o.price for o in required)
        if amount > request.budget_cny:
            notes.append(f"所选景点门票合计 {amount} 元，比预算多 {amount - request.budget_cny} 元。")
            return {}
        _, lat, lng = self._origin(request)
        target = self._destination(request, Point(lat, lng))
        args = ((lat, lng), start, end, pace["buffer_minutes"], lunch_by, target)
        if order or request.keep_order:
            result = best_order(required, *args, fixed=True)
            if not result:
                notes.append("按这个顺序来不及游览。请调换顺序、缩短停留或延长行程。")
            return result
        preferred = by_id.get(request.first_id)
        if not request.only_selected and preferred and preferred not in required and len(required) < pace["max_stops"]:
            if amount + preferred.price <= request.budget_cny:
                result = best_order([preferred, *required], *args, first=request.first_id)
                if result:
                    return result
        if request.first_id in ids:
            result = best_order(required, *args, first=request.first_id)
            if result:
                return result
        result = best_order(required, *args)
        if not result:
            if request.entry_windows:
                notes.append("无法在指定时段内到达全部景点。请核对预约时段，或调整出发时间和行程时长。")
            elif request.destination_id or request.rail_end:
                hub = trip_stations()[request.destination_id or request.origin_id]["name"]
                notes.append(f"若要在 {end // 60:02d}:{end % 60:02d} 前到{hub}，时间不够游览所有必去景点。建议减少一站或缩短停留。")
            else:
                notes.append("考虑入场截止、交通和停留时间后，所选景点排不进这一日。可以提早出发、延长行程或减少一站。")
        elif request.entry_windows and not request.only_selected and len(required) < pace["max_stops"]:
            return self._before_booking(request, options, required, result, args, amount)
        return result

    def replacements(self, plan: RoutePlan, place_id: str, limit: int = 3) -> list[RoutePlan]:
        """Re-time the entire day without silently changing any other stop."""
        original = tuple(s.attraction["id"] for s in plan.attraction_stops)
        if place_id not in original:
            return []
        index = original.index(place_id)
        request = plan.request
        alternatives = []
        for record in self.attractions:
            candidate = record["id"]
            if candidate in original or candidate in request.exclude_ids:
                continue
            if 0 <= (request.plan_date - settings.beijing_now().date()).days < record.get("advance_days", 0):
                continue
            if request.districts and record["district"] not in request.districts:
                continue
            order = (*original[:index], candidate, *original[index + 1:])
            changed = replace(
                request, first_id=candidate if index == 0 or place_id == request.first_id else request.first_id,
                must_ids=tuple(candidate if key == place_id else key for key in request.must_ids),
                combo_ids=tuple(key for key in request.combo_ids if key != place_id),
                visit_minutes=tuple((key, mins) for key, mins in request.visit_minutes if key != place_id),
                entry_windows=tuple(e for e in request.entry_windows if e.place_id != place_id),
            )
            trial = self._schedule(changed, order)
            visits = trial.attraction_stops
            if len(visits) != len(original) or (plan.meal_stop and not trial.meal_stop):
                continue
            fixed_length = dict(changed.visit_minutes)
            if any(s.score_detail["time_fit"] < 0.65 and s.attraction["id"] not in fixed_length
                   for s in visits):
                continue
            detour = (trial.total_travel - plan.total_travel) / 150
            shift = abs(trial.used_minutes - plan.used_minutes) / 600
            quality = sum(s.score for s in visits) - detour - shift
            rank = (not request.prefer_indoor or record["indoor"] != "室外", quality, -trial.total_ticket)
            alternatives.append((rank, trial))
        alternatives.sort(key=lambda item: item[0], reverse=True)
        return [trial for _, trial in alternatives[:limit]]

    def _schedule(self, request: RouteRequest, order: tuple[str, ...] = ()) -> RoutePlan:
        pace = settings.ROUTE_PACE.get(request.pace, settings.ROUTE_PACE["标准"])
        origin_name, origin_lat, origin_lng = self._origin(request)
        start_dt = datetime.combine(request.plan_date, request.start_time)
        start = start_dt.hour * 60 + start_dt.minute
        # Keep the visitor's deadline for display, but finish travel ahead of it.
        reserve = request.station_reserve if request.rail_end else 0
        end = start + request.duration_min - reserve
        stops: list[RouteStop] = []
        notes: list[str] = []
        if request.exclude_ids:
            notes.append(f"已排除 {len(set(request.exclude_ids))} 个景点。")
        options = self._options(request, notes)
        lunch_by = None
        if request.include_lunch:
            latest = min(end - settings.ROUTE_LUNCH_MINUTES, settings.ROUTE_LUNCH_END_MIN)
            if latest >= max(settings.ROUTE_LUNCH_START_MIN, start):
                lunch_by = latest

        fixed = {}
        if order or request.must_ids:
            fixed = self._required_stops(request, options, order, start, end, lunch_by, notes)
        if (order or request.must_ids) and not fixed:
            return RoutePlan(request, [], notes, origin_name, start_dt,
                             start_dt + timedelta(minutes=request.duration_min), origin_lat, origin_lng)
        prefix = tuple(fixed)
        chosen: set[str] = set()
        covered: set[str] = set()
        categories: set[str] = set()
        districts: set[str] = set()
        home = (Point(origin_lat, origin_lng),)
        target = self._destination(request, home[0])
        exits = home
        last_visit = None
        previous = home[0].coords
        leg_distance = 0.0
        current, spent = start, 0
        prev_id = ""
        target_count = len(order) if order else pace["max_stops"]
        if request.only_selected and not order:
            target_count = len(prefix)
        while len(chosen) < target_count:
            required_id = prefix[len(chosen)] if len(chosen) < len(prefix) else ""
            buffer = pace["buffer_minutes"] if stops and not stops[-1].is_meal else 0
            if current + buffer + settings.ROUTE_MIN_VISIT_MINUTES > end:
                break
            best = None
            best_key = None
            for option in options:
                record = option.place
                key = record["id"]
                if required_id and required_id != key:
                    continue
                if order and key != order[len(chosen)]:
                    continue
                if key in chosen or option.price > request.budget_cny - spent:
                    continue
                pinned = not chosen and key == request.first_id
                leg = connect(exits, option.entries)
                km, travel = leg.km, leg.minutes
                limit = end
                lunch_limit = lunch_by
                if target:
                    returning = connect(option.exits, (target,)).minutes
                    limit -= returning
                    if lunch_by is not None:
                        lunch_limit = min(lunch_by, limit - settings.ROUTE_LUNCH_MINUTES)
                        if lunch_limit < settings.ROUTE_LUNCH_START_MIN:
                            lunch_limit = None
                slot = fixed.get(key) or single_slot(option, current + buffer + travel, limit, lunch_limit, pinned)
                if not slot:
                    continue
                # Do not fill leftover time with long detours or unrelated outdoor stops.
                if not required_id and chosen and (travel > min(65, slot.duration * 0.75) or slot.wait > 30):
                    continue
                if not (required_id or pinned or order) and len(chosen) >= 2 and "亲子出游" in request.interests:
                    if travel + buffer > min(35, slot.duration * .5):
                        continue
                relaxed = request.pace == "轻松" and not (pinned or required_id or order)
                if relaxed and chosen and (km > 1.6 or travel > 20 or slot.duration < option.recommended * .85):
                    continue
                indoor = record.get("indoor", "")
                if not required_id and chosen and request.prefer_indoor and indoor == "室外":
                    continue
                pair = RECOMMENDED_PAIR_REASONS.get(frozenset((prev_id, key)), "")
                if (not order and not required_id and chosen and request.interests and not option.matched
                        and not pair and (km > 1.8 or travel > 20)):
                    continue
                score, details = _score(
                    option, slot, km, travel, categories, districts, bool(pair),
                    request.budget_cny - spent, request.prefer_indoor,
                )
                if relaxed:
                    if re.search("登山|登高|徒步|地宫", record.get("tags", "")):
                        score -= .45
                    score -= min(.24, max(0, option.recommended - 120) / 450)
                    score += .16 / (1 + km)
                if len(request.interests) > 1:
                    score += 0.10 * len(set(option.matched) - covered) / len(request.interests)
                if chosen:
                    direct, _ = transfer(*previous, *leg.end.coords)
                    # Penalize a U-turn relative to the previous two positions.
                    backtrack = max(0.0, leg_distance + km - direct)
                    score -= min(0.18, 0.10 * backtrack / max(0.8, min(km, leg_distance)))
                rank = (
                    pinned, not request.prefer_indoor or indoor != "室外",
                    "长城郊游" in request.interests and record["category"] == "长城",
                    bool(option.matched), slot.wait <= 30, score, -km,
                )
                if best_key is None or rank > best_key:
                    best_key = rank
                    best = option, slot, leg, pair, score, details, limit

            if not best:
                break
            option, slot, leg, pair, score, details, visit_end = best
            place = option.place
            km, travel = leg.km, leg.minutes
            previous, leg_distance = leg.start.coords, km
            if last_visit:
                last_visit.exit = leg.start
            exits = option.exits
            if slot.lunch_before is not None:
                stops.append(_meal_stop(
                    request, len(stops) + 1, slot.lunch_before, place,
                    travel=travel, distance=km, wait=slot.lunch_wait, buffer=buffer,
                ))
                lunch_by = None
                travel, km, buffer = 0, 0.0, 0

            reasons, warnings = _explain(option, slot, pair, request)
            stops.append(RouteStop(
                order=len(stops) + 1,
                kind="attraction",
                attraction=place,
                entry=leg.end,
                exit=leg.end if leg.end in exits else exits[0],
                arrival=_at_minutes(request.plan_date, slot.start),
                departure=_at_minutes(request.plan_date, slot.end),
                visit_minutes=slot.duration,
                travel_minutes=travel,
                distance_km=km,
                wait_minutes=slot.wait,
                buffer_minutes=buffer,
                ticket=option.price,
                extra=option_price(place, place.get("ticket_price_cny", 0), request.extra_tickets),
                score=round(score, 4),
                score_detail=details,
                reasons=reasons,
                warnings=warnings,
            ))
            last_visit = stops[-1]
            prev_id = place["id"]
            chosen.add(prev_id)
            covered.update(option.matched)
            categories.add(place.get("category", ""))
            districts.add(place.get("district", ""))
            current, spent = slot.end, spent + option.price

            if slot.lunch_after is not None:
                stops.append(_meal_stop(request, len(stops) + 1, slot.lunch_after, place, wait=slot.lunch_wait))
                current = slot.lunch_after + settings.ROUTE_LUNCH_MINUTES
                lunch_by = None
            elif (lunch_by is not None and len(chosen) >= len(prefix)
                  and settings.ROUTE_LUNCH_START_MIN <= current <= lunch_by
                  and current + settings.ROUTE_LUNCH_MINUTES <= visit_end):
                stops.append(_meal_stop(request, len(stops) + 1, current, place))
                current += settings.ROUTE_LUNCH_MINUTES
                lunch_by = None

        if (stops and lunch_by is not None and 0 < settings.ROUTE_LUNCH_START_MIN - current <= 15
                and settings.ROUTE_LUNCH_START_MIN + settings.ROUTE_LUNCH_MINUTES <= visit_end):
            gap = settings.ROUTE_LUNCH_START_MIN - current
            stops.append(_meal_stop(request, len(stops) + 1, current + gap, stops[-1].attraction, wait=gap))
        if last_visit and target:
            leg = connect(exits, (target,))
            last_visit.exit = leg.start
            distance, minutes = leg.km, leg.minutes
            back = stops[-1].departure + timedelta(minutes=minutes)
            end_name = f"到达{target.name}" if request.separate_destination else f"返回{origin_name}"
            stops.append(RouteStop(
                order=len(stops) + 1, kind="return",
                attraction={"id": "__return__", "name": end_name, "address": target.name or origin_name,
                            "lat": target.lat, "lng": target.lng},
                arrival=back, departure=back, visit_minutes=0, travel_minutes=minutes, distance_km=distance,
            ))
        plan = RoutePlan(
            request=request, stops=stops, notes=notes, start_name=origin_name,
            start_dt=start_dt, end_dt=start_dt + timedelta(minutes=request.duration_min),
            start_lat=origin_lat, start_lng=origin_lng, total_ticket=spent,
            total_visit=sum(s.visit_minutes for s in stops if not s.is_meal),
            total_travel=sum(s.travel_minutes for s in stops),
            total_wait=sum(s.wait_minutes for s in stops),
            total_buffer=sum(s.buffer_minutes for s in stops),
            total_meal=sum(s.visit_minutes for s in stops if s.is_meal),
        )
        _explain_constraints(plan, options)
        return plan


def _score(
    option: Option, slot: Slot, km: float, travel: int, categories: set[str],
    districts: set[str], pair: bool, remaining: int, prefer_indoor: bool,
) -> tuple[float, dict]:
    record = option.place
    is_new = record.get("category") not in categories
    if not categories:
        diversity = 1.0
    else:
        diversity = 0.35 + 0.5 * is_new + 0.15 * (record.get("district") not in districts)
    weights = settings.ROUTE_WEIGHTS
    time_fit = min(1.0, slot.duration / option.recommended)
    travel_score = 1 / (1 + km / 2)
    cost_score = 1.0 - option.price / max(1, remaining)
    score = (
        weights["interest"] * option.interest
        + weights["time_fit"] * time_fit
        + weights["travel"] * travel_score
        + weights["diversity"] * diversity
        + weights["cost"] * cost_score
        + 0.09 * pair
        - min(0.25, (slot.wait + slot.lunch_wait) / 240)
        - (0.16 if record.get("partial_today") else 0)
        - 0.23 * core_shortfall(option, slot) / slot.duration
    )
    if prefer_indoor:
        score += {"室内": 0.26, "半室内": 0.05}.get(record.get("indoor"), 0)
    tags = record.get("tags", "")
    if "必去" in tags:
        score += 0.10 if not option.matched or {"历史人文", "皇家建筑", "长城郊游"}.intersection(option.matched) else 0.03
    if "世界遗产" in tags:
        score += 0.03
    if "博物馆展馆" in option.matched and record.get("indoor") == "室内":
        score += 0.12
    if "亲子出游" in option.matched and "亲子" in tags:
        score += 0.21 if "科普" in tags or "动物园" in tags else 0.08
    if "摄影打卡" in option.matched and "拍照" in tags:
        score += 0.05
    if "长城郊游" in option.matched and record.get("category") == "长城":
        score += 0.08
    if categories or "长城郊游" not in option.matched:
        # A long first leg costs as much time as a later detour. Do not give a
        # distant landmark a free pass just because it is a World Heritage site.
        score -= max(0, travel - (0 if categories else 25)) / 500
    if "胡同街区" in option.matched and "胡同" in tags:
        score += 0.12
    if "历史人文" in option.matched and "历史街区" in tags and len(option.matched) == 1:
        score -= 0.07
    if "历史人文" in option.matched and record.get("category") in {"博物馆", "皇家建筑"}:
        score += 0.06
    return score, {
        "interest": option.interest, "time_fit": round(time_fit, 3),
        "travel": round(travel_score, 3), "diversity": round(diversity, 3),
        "cost": round(cost_score, 3), "synergy": float(pair),
    }


def _explain(option: Option, slot: Slot, pair: str, request: RouteRequest) -> tuple[list[str], list[str]]:
    place = option.place
    reasons = []
    if place["id"] in request.must_ids:
        reasons.append("已选为必去景点")
    if entry := place.get("entry_window"):
        reasons.append(f"指定{entry}入场")
    if option.matched:
        reasons.append("匹配" + "、".join(option.matched))
    if pair:
        reasons.append(pair)
    if request.prefer_indoor and place.get("indoor") == "室内":
        reasons.append("室内参观")
    warnings = []
    reservation = place.get("reservation_required")
    if reservation == "必须":
        warnings.append("需要提前预约")
    elif reservation == "建议":
        warnings.append("建议提前预约")
    if place.get("partial_today"):
        warnings.append(place["visit_note"])
    if place.get("special_open"):
        warnings.append(place["special_open"])
    if core_shortfall(option, slot):
        opened, last, closed = place["core_window"]
        area = place["core_label"]
        opens = f"{opened // 60:02d}:{opened % 60:02d}"
        cutoff = f"{last // 60:02d}:{last % 60:02d}"
        if slot.end <= opened:
            warnings.append(f"{area} {opens} 才开放，这一站仅能逛外围")
        elif slot.start >= last:
            warnings.append(f"{area} {cutoff} 停止入场，抵达时仅能逛外围")
        elif slot.start < opened:
            warnings.append(f"{area} {opens} 开放，可先逛外围")
        elif slot.end > closed:
            warnings.append(f"建议先去{area}，{cutoff} 停止入场")
    if place.get("advance_days") and request.plan_date == settings.beijing_now().date():
        warnings.append(advance_notice(place))
    if slot.duration < option.recommended:
        warnings.append(f"比建议游览时间少 {option.recommended - slot.duration} 分钟，可优先看重点区域")
    if place.get("confidence") == "estimate":
        note = place.get("scope_note") or "时段与票价为估算，出发前请确认"
        if not place.get("scope_note") or not place.get("visit_note"):
            warnings.append(note)
    if place.get("data_note") and not place.get("access_points"):
        warnings.append(place["data_note"])
    return reasons, warnings


def _explain_constraints(plan: RoutePlan, options: list[Option]) -> None:
    request = plan.request
    stops = plan.attraction_stops
    for stop in stops:
        if stop.attraction["id"] in request.combo_ids and stop.combo_unavailable:
            if stop.uses_combo:
                base = stop.attraction["ticket_price_cny"]
                plan.total_ticket -= stop.ticket - base
                stop.ticket = base
            plan.notes.append(f"{stop.name}已按大门票估算，{stop.combo_unavailable}。")
    if request.combo_ids:
        plan.request = replace(request, combo_ids=tuple(s.attraction["id"] for s in stops if s.uses_combo))
    if request.extra_tickets:
        plan.request = replace(plan.request, extra_tickets=tuple(name for s in stops if s.extra for name in s.extra.names))
    preferred = next((o for o in options if o.place["id"] == request.first_id), None)
    if preferred and (not stops or stops[0].attraction["id"] != request.first_id):
        if request.must_ids:
            plan.notes.append(f"为排下必去景点，已调整首站偏好「{preferred.place['name']}」。")
        else:
            plan.notes.append(f"首站「{preferred.place['name']}」在可用时段内来不及入场或游览，未排入路线。")
    if not stops:
        filters = "、".join(f.label for f in request.filters)
        plan.notes.append(f"未找到同时满足「{filters}」和出行条件的景点。可以放宽一项要求再试。" if filters
                          else "没有找到可行的景点。请尝试更早出发、增加时长或放宽区域与预算。")
        return
    if request.interests and not request.only_selected and not any(stop.score_detail["interest"] > 0.15 for stop in stops):
        plan.notes.append(f"没有满足当前限制的「{'、'.join(request.interests)}」景点，以下为其他可行选择。")
    if not request.only_selected and "长城郊游" in request.interests and not any(s.attraction["category"] == "长城" for s in stops):
        plan.notes.append("本次条件未能安排长城。可尝试预留 8 至 10 小时，放宽区域、室内或预算限制。")
    if request.prefer_indoor and any(s.attraction.get("indoor") == "室外" for s in stops):
        plan.notes.append("所选景点或区域限制了室内选择，路线含室外景点。")
    if request.pace == "轻松":
        plan.notes.append("轻松节奏优先就近安排，站间多留休息时间。园内步行和台阶未计入交通距离。")
    if request.include_lunch and not plan.meal_stop:
        plan.notes.append("路线未覆盖完整午餐时段，未计入午餐时间。")
    free = plan.remaining_minutes - request.station_reserve
    if free >= 90 and len(stops) >= settings.ROUTE_PACE.get(request.pace, settings.ROUTE_PACE["标准"])["max_stops"]:
        plan.notes.append(f"已达到{request.pace}节奏的景点上限，剩余{format_minutes(free)}可自由安排。")
    if plan.station_note:
        plan.notes.append(plan.station_note)
    ending = f"已计入{plan.return_stop.name}的时间。" if plan.return_stop else "行程在末站结束，未计返程。"
    plan.notes.append("交通按直线距离估算，短途按步行、远途按市区和郊区分段估算。" + ending)
    plan.notes.append("按已选的普通成人门票估算，不含交通、餐饮和其他项目。开放及预约安排以景区公告为准。")


def _meal_stop(
    request: RouteRequest,
    order: int,
    start: int,
    place: dict,
    *,
    travel: int = 0,
    distance: float = 0,
    wait: int = 0,
    buffer: int = 0,
) -> RouteStop:
    minutes = settings.ROUTE_LUNCH_MINUTES
    point = {
        "id": "__meal__", "name": "午餐与休息", "category": "餐饮休息",
        "district": place.get("district", ""), "address": f"{place['name']}附近",
        "lat": place["lat"], "lng": place["lng"], "reservation_required": "",
    }
    return RouteStop(
        order=order, kind="meal", attraction=point,
        arrival=_at_minutes(request.plan_date, start),
        departure=_at_minutes(request.plan_date, start + minutes),
        visit_minutes=minutes, travel_minutes=travel, distance_km=distance,
        wait_minutes=wait, buffer_minutes=buffer,
        reasons=[f"在{point['address']}用餐或休息，餐费另计"],
    )


def visit_tips(stop: RouteStop) -> str:
    if stop.is_return:
        return f"预计{stop.name}，实际以路况为准"
    if stop.is_meal:
        return "已留出用餐时间，餐费另计"
    notes = [stop.attraction["combo_note"] if stop.uses_combo else stop.attraction.get("visit_note", "")]
    if stop.extra:
        notes = [stop.extra.explanation]
        if stop.attraction.get("advance_days") and stop.ticket:
            notes.append("不售当日票")
    if entry := stop.attraction.get("entry_window"):
        notes.append(f"已按指定的{entry}入场安排")
    for warning in stop.warnings:
        if warning not in {"需要提前预约", "建议提前预约"} and warning not in notes:
            if "不售当日票" not in warning or "不售当日票" not in notes[0]:
                notes.append(warning)
    return "。".join(note.rstrip("。") for note in notes if note)


def plan_to_dataframe_rows(plan: RoutePlan) -> list[dict]:
    rows = []
    for stop in plan.stops:
        place = stop.attraction
        reservation = {"必须": "须预约", "建议": "建议预约", "否": "无需预约"}.get(place.get("reservation_required"), "—")
        rows.append({
            "顺序": stop.order,
            "安排": stop.name,
            "到达": _fmt_clock(stop.arrival),
            "离开": _fmt_clock(stop.departure),
            "游览/用餐(分)": stop.visit_minutes,
            "交通(分)": stop.travel_minutes,
            "等候(分)": stop.wait_minutes,
            "缓冲(分)": stop.buffer_minutes,
            "门票(元)": stop.ticket,
            "预约": reservation,
            "日期": plan.request.plan_date.isoformat(),
            "地点": " · ".join(filter(None, (place.get("address", ""), stop.access.rstrip("。")))),
            "票型": stop.ticket_kind,
            "沿途看点": stop.sights,
            "公共交通参考": stop.transit,
            "当日时段": place.get("visit_hours", place.get("open_hours", "")),
            "预约方式": stop.booking,
            "参观提醒": visit_tips(stop),
        })
    return rows


def format_minutes(minutes: int) -> str:
    minutes = int(minutes)
    hours, rest = divmod(max(0, minutes), 60)
    if hours and rest:
        return f"{hours} 小时 {rest} 分钟"
    if hours:
        return f"{hours} 小时"
    return f"{rest} 分钟"


def format_distance(km: float) -> str:
    if km <= 0:
        return "—"
    if km < 1:
        return f"{round(km * 1000)} 米"
    return f"{km:.1f} 公里"


def clock(value: datetime) -> str:
    return _fmt_clock(value)
