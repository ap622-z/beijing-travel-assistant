"""Turn questions about a day out into a draft calculated by the actual planner."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, time, timedelta

from config import settings
from src.planner.alternatives import describe_changes, shortened_places, suggest_request
from src.planner.route_planner import RoutePlan, RoutePlanner, RouteRequest, clock, format_minutes
from src.planner.timing import EntryWindow
from src.rag.selection import BUDGET, LEISURE, WEEKDAY, constraints_for, lake_season_conflict, normalize
from src.rag.trip_time import (
    HOURS, SPAN, START, STATION_END, departure_id, destination_id, reserve_minutes, start_and_duration, trip_language,
)
from src.tickets import asked_options, price_for, wants_sight
from src.visits import WEEKDAYS, advance_notice, is_closed_on, minutes, period_on, price_summary, visit_on

DAY_INTENT = re.compile(
    r"(?<![周期拜])一天|(?<!\d)1天|一日游|1日游|半天|半日游|来得及|时间够|排得下|怎么(?:排|安排|串|走更)|"
    r"行程|规划|一[起块](?:去|逛|玩)|同一天|顺序|[二两三四五六七八九十\d]个?小时"
)
OTHER_INTENT = re.compile(
    r"我的行程是|哪[个里处]更|二选一|还是|区别|相比|比较|选一|哪个适合|"
    r"(?<![周期拜])[两二三四五六七八九十2-9]天|[两二三四五六七八九十2-9]日游|分开|夜游|晚上|不想去|不去"
)
RETURN = re.compile(
    r"(?P<skip>不(?:用|需要|含|计|算|要|考虑|安排|加)?(?:算上|再)?|去掉|取消)?"
    rf"(?:把|加上?|包括|包含|算上?|含|考虑)?(?:{STATION_END.pattern}|返回(?:起点)?|返程|往返|回到?起点|回到?出发地)(?:也?算上)?"
)
LUNCH = re.compile(r"(?P<skip>不(?:吃|用|含|安排|留|要|考虑)|取消|去掉)?(?:加上|安排|含|留)?午[饭餐]")
TICKET = r"(?:预?约|预?订|买)(?:的是|到|了|在|是|到了)?"
RANGE = r"(?:上午|下午|\d{1,2}:\d{2}(?:至|到|[-–—~])\d{1,2}:\d{2})"


def appointments_for(text: str, places: list[dict]) -> tuple[str, tuple[EntryWindow, ...]]:
    """Separate a booked afternoon entry from an afternoon departure."""
    windows = []
    if not re.search(r"约|票|订|买|入场|时段", text):
        return text, ()
    for place in places:
        aliases = place["aliases"]
        if isinstance(aliases, str):
            aliases = aliases.split(";")
        names = sorted((n for n in aliases if n), key=len, reverse=True)
        name = "(?:" + "|".join(map(re.escape, names)) + ")"
        forms = (
            rf"{name}的?(?:门?票)?(?:已|已经)?{TICKET}(?P<slot>{RANGE})",
            rf"{TICKET}(?P<slot>{RANGE})(?:场|时段)?的?{name}",
            rf"{name}的?(?P<slot>{RANGE})(?:场票|票|入场|时段)",
        )
        for pattern in forms:
            match = re.search(pattern, text)
            if not match:
                continue
            value = match["slot"]
            if value in ("上午", "下午"):
                start, end = (0, 720) if value == "上午" else (720, 1440)
            else:
                try:
                    start, end = map(minutes, re.split(r"至|到|[-–—~]", value))
                except ValueError:
                    break
                if not 0 <= start < end < 1440:
                    break
            windows.append(EntryWindow(place.get("id") or place["attraction_id"], start, end))
            # Preserve offsets so a later edit to the departure cannot rewrite a booking.
            text = text[:match.start("slot")] + " " * len(value) + text[match.end("slot"):]
            break
    return text, tuple(windows)


def with_return(text: str, *, default: bool = False) -> bool:
    match = RETURN.search(text)
    return not match["skip"] if match else default


def with_lunch(text: str, start: time) -> bool:
    match = LUNCH.search(text)
    return start < time(13) and not (match and match["skip"])


def package_ids(text: str, facts: list[dict]) -> tuple[str, ...]:
    """Quote a ticket that covers each requested sight. Preserve explicit ticket choices."""
    if re.search(r"不(?:想|需要|用|要|打算)?(?:买|含|算|选|购)?(?:联票|套票|通票)|大门票|区别|对比|相比", text):
        return ()
    matches = [d for d in facts if d.get("combo_includes")]
    targets = set()
    if re.search(r"联票|通票|套票", text):
        specified = [d["attraction_id"] for d in matches
                     if any(name + d.get("combo_name", "联票") in text for name in d.get("aliases", []))]
        targets.update(specified or [d["attraction_id"] for d in matches])
    for doc in matches:
        if wants_sight(text, doc.get("combo_sights", [])):
            targets.add(doc["attraction_id"])
    return tuple(d["attraction_id"] for d in matches if d["attraction_id"] in targets)


def combined_price(facts: list[dict], combo_ids: tuple[str, ...] = (), extras: tuple[str, ...] = ()) -> str:
    """Sum simultaneous prices, not independent minima or maxima."""
    def price(doc: dict, day: date) -> int:
        period = period_on(doc["periods"], day)
        if doc["attraction_id"] in combo_ids:
            return period["combo_price"]
        return price_for(doc, period["price"], extras)

    if all("day_price" in d for d in facts):
        return str(sum(price(d, date.fromisoformat(d["visit_day"])) for d in facts)) + " 元"
    prices = []
    for start in sorted({p["from"] for doc in facts for p in doc["periods"]}):
        day = date.fromisoformat(f"2001-{start}")
        prices.append({"from": start, "price": sum(price(d, day) for d in facts)})
    return price_summary(prices)


def _day_label(day: date) -> str:
    return f"{day.month}月{day.day}日 {WEEKDAYS[day.weekday()]}"


def timing_reminders(plan: RoutePlan) -> list[str]:
    notes = []
    for stop in plan.attraction_stops:
        place = stop.attraction
        if stop.uses_combo:
            notes.append(f"{stop.name}{stop.ticket_kind}{place['combo_includes']}。")
        elif stop.extra:
            notes.append(f"{stop.name}已计入{stop.extra.explanation}。")
        label = place.get("core_label")
        if place.get("partial_today"):
            notes.append(stop.name + "的" + (label or "部分区域") + "通常关闭。")
        elif label and place.get("core_window"):
            for note in stop.warnings:
                if label in note and any(word in note for word in ("停止入场", "才开放", "逛外围")):
                    notes.append(stop.name + "，" + note.rstrip("。") + "。")
    return notes


def _visit_day(text: str, places: list[dict], explicit: str, today: date, start: time) -> date:
    if explicit:
        return date.fromisoformat(explicit)
    now = settings.beijing_now()
    earliest = int(now.date() == today and now.time() > start)
    day = today + timedelta(days=earliest)
    if match := WEEKDAY.search(text):
        target = WEEKDAYS.index("周" + match[1].replace("天", "日"))
        return day + timedelta(days=(target - day.weekday()) % 7)
    if "下周末" in text:
        return today + timedelta(days=12 - today.weekday())
    if "周末" in text:
        return day + timedelta(days=max(0, 5 - day.weekday()))
    # For a dateless example prefer an open day with time to reserve every ticket.
    lead = max((p.get("advance_days", 0) for p in places), default=0)
    day = today + timedelta(days=max(earliest, lead))
    for offset in range(7):
        trial = day + timedelta(days=offset)
        if not any(is_closed_on(p, trial) or visit_on(p, trial).get("partial_today") for p in places):
            return trial
    return day


@dataclass
class DayAdvice:
    headline: str
    detail: str
    reminders: tuple[str, ...]
    plan: RoutePlan
    refs: dict[str, int]

    @property
    def note(self) -> str:
        return " ".join(self.reminders)

    @property
    def text(self) -> str:
        lines = []
        for stop in self.plan.stops:
            number = self.refs.get(stop.attraction["id"])
            ref = f" [{number}]" if number else ""
            end = "" if stop.is_return else "–" + clock(stop.departure)
            gate = " · " + stop.access.rstrip("。") if stop.access else ""
            kind = f" · {stop.ticket_kind} {stop.ticket} 元" if stop.ticket_kind else ""
            lines.append(f"- {clock(stop.arrival)}{end}　{stop.name}{gate}{kind}{ref}")
        return "\n\n".join(filter(None, (f"**{self.headline}**", self.detail, "\n".join(lines), self.note)))


def propose_day(
    question: str, named: list[tuple[int, dict]], today: date, planner: RoutePlanner,
    skipped: tuple[str, ...] = (),
) -> DayAdvice | None:
    text = trip_language(normalize(question))
    timed = (SPAN.search(text) or START.search(text) or HOURS.search(text)) and re.search(r"逛|出发|游|玩", text)
    if not (2 <= len(named) <= 6 and (DAY_INTENT.search(text) or timed)) or OTHER_INTENT.search(text):
        return None
    facts = [doc for _, doc in named]
    refs = {doc["attraction_id"]: i for i, doc in named}
    records = {r["id"]: r for r in planner.attractions}
    if not all(k in records and records[k].get("periods") for k in refs):
        return None
    aliases = {normalize(a): k for k in refs for a in records[k]["aliases"].split(";") if a}
    origin = departure_id(text, aliases)
    if origin is None:
        return None
    chosen = tuple(k for k in refs if k != origin)
    if len(chosen) > 5:
        return None
    places = [records[k] for k in chosen]
    schedule, entries = appointments_for(text, places)
    if not (window := start_and_duration(schedule)):
        return None
    start, duration = window
    facts = [d for d in facts if d["attraction_id"] in chosen]
    explicit = facts[0].get("visit_day", "")
    if not explicit and re.search(r"月|暑假|寒假|春节|国庆|淡季|旺季", text):
        return None
    day = _visit_day(text, places, explicit, today, start)
    if not today <= day <= today + timedelta(days=30) or lake_season_conflict(text, day):
        return None
    budget = constraints_for(text, set(), day).price_limit if BUDGET.search(text) else None
    if budget is not None and not 0 <= budget <= 1000:
        return None
    first = ""
    if lead := re.search(r"(?:先[去到逛看游]|首站(?:是|去|选)?|第一站(?:想去|去|是)?)(.+)", text):
        first = next((aliases[name] for name in sorted(aliases, key=len, reverse=True)
                      if lead[1].startswith(name) and aliases[name] in chosen), "")
    fixed = bool(re.search(r"按(?:照)?(?:这个|此|原)?顺序|不要调(?:整|换)顺序", text))
    pace = "紧凑" if len(places) > 4 or "紧凑" in text else "标准"
    if LEISURE.search(text):
        pace = "轻松"
    back = with_return(text)
    request = RouteRequest(
        day, start, duration, budget if budget is not None else 200,
        pace=pace,
        include_lunch=with_lunch(text, start),
        must_ids=chosen, only_selected=True, combo_ids=package_ids(text, facts), extra_tickets=asked_options(text, facts),
        entry_windows=entries,
        exclude_ids=skipped,
        origin_id="" if origin == "tiananmen" else origin,
        first_id=first, keep_order=fixed,
        include_return=back, destination_id=destination_id(text, origin) if back else "",
        station_reserve=reserve_minutes(text, origin) if back else 0,
    )
    plan = planner.plan(request)
    ref_text = "".join(f"[{n}]" for n in refs.values())
    if not plan.stops:
        reason = " ".join(plan.notes)
        suggestion = suggest_request(planner, plan, today + timedelta(days=30))
        if not suggestion:
            return DayAdvice(f"{_day_label(day)} 按这些条件排不下。", reason, (ref_text,), plan, refs)
        plan = planner.plan(suggestion)
        changes = describe_changes(request, suggestion)
        if shortened_places(plan):
            changes += " · 缩短停留"
        title = f"{_day_label(day)} 这样安排时间不够。"
        if suggestion.plan_date != day or suggestion.budget_cny != request.budget_cny:
            title = f"{_day_label(day)} 暂时无法按原计划游览。"
        prefix = reason + f" {ref_text}\n\n建议改为" + changes + "。"
        if entries and suggestion.plan_date != day:
            prefix += "原预约不能直接沿用，请核实新日期是否可约。"
    else:
        prefix = ""
        end = clock(plan.stops[-1].departure)
        finish = f"{end} {plan.return_stop.name}" if plan.return_stop else f"{end} 在{plan.attraction_stops[-1].name}结束"
        span = "一天" if duration == 600 and not HOURS.search(text) else format_minutes(duration)
        if short := shortened_places(plan):
            title = f"{span}能排下，但要缩短停留。"
            prefix = f"{'、'.join(short)}的游览时间会比建议时长短。预计 {finish}。"
        else:
            title = f"{span}够用，预计 {finish}。"
        if plan.tight_connection:
            title = f"预计 {finish}，距 {clock(plan.end_dt)} {plan.margin_label}。"
            prefix = "如果要赶车，时间偏紧，请另留进站和候车时间。"
            if short:
                prefix += f"已缩短{'、'.join(short)}的停留。"
        elif plan.request.station_reserve:
            title = f"预留 {plan.request.station_reserve} 分钟候车，预计 {finish}。"
            prefix = f"需缩短{'、'.join(short)}的停留。" if short else ""

    req = plan.request
    when = _day_label(req.plan_date)
    meal = "含午餐" if plan.meal_stop else "未计午餐"
    back = "含返程" if plan.return_stop else "未计返程"
    detail = f"{when} {clock(plan.start_dt)} 从{plan.start_name}出发，{meal}，{back}。"
    if skipped:
        detail += "已跳过" + "、".join(records[key]["name"] for key in skipped) + "。"
    if entries:
        detail += "  \n指定入场　" + " · ".join(f"{records[e.place_id]['name']} {e.label}" for e in entries)
    if prefix:
        detail = prefix + "\n\n" + detail
    price = f"当日普通成人门票合计 {plan.total_ticket} 元"
    if req.combo_ids:
        price += "，已按" + "、".join(s.name + s.ticket_kind for s in plan.attraction_stops if s.uses_combo) + "计算"
    if not explicit and re.search(r"票|价格|费用|预算|多少钱", text):
        total = combined_price(facts, req.combo_ids, req.extra_tickets)
        if "月" in total:
            price += f"（{total}）"
    notes = [f"{price}，其他项目另计。{ref_text}"]
    if plan.station_note:
        notes.append(req.station_note if plan.tight_connection else plan.station_note)
    if req.pace == "轻松":
        notes.append("已按轻松节奏预留间隔，园内步行距离和台阶需另行确认。")
    notes.extend(note for note in plan.notes if "已按大门票估算" in note)
    recommended = sum(p["recommended_duration_min"] for p in places)
    if plan.total_visit < recommended:
        notes.append(f"建议游览共 {format_minutes(recommended)}，本次安排了 {format_minutes(plan.total_visit)}。")
    if required := [s.name for s in plan.attraction_stops if s.attraction.get("reservation_required") == "必须"]:
        notes.append("、".join(required) + "须提前预约。")
    notes.extend(timing_reminders(plan))
    for s in plan.attraction_stops:
        if s.attraction.get("advance_days") and req.plan_date == today:
            notes.append(s.name + advance_notice(s.attraction) + "。")
    if plan.start_dt < settings.beijing_now():
        notes.append("出发时间已过，请调整时间。")
    notes.append("交通为估算，开放与预约以景区公告为准。")
    return DayAdvice(title, detail, tuple(notes), plan, refs)
