"""Map supported day-trip requests to the same editable constraints as the route form."""

from __future__ import annotations

import re
from datetime import date, time, timedelta

from config import settings
from src.planner.alternatives import describe_changes, shortened_places, suggest_request
from src.planner.route_planner import PlaceFilter, RoutePlanner, RouteRequest, clock, format_minutes
from src.rag.day_trip import (
    DAY_INTENT, OTHER_INTENT, DayAdvice, _day_label, _visit_day,
    appointments_for, package_ids, timing_reminders, with_lunch, with_return,
)
from src.rag.retriever import RetrievalHit, RetrievalResult
from src.rag.selection import (
    CALENDAR, OTHER_VENUE, OUTSIDE, Constraints, PlaceCatalog, constraints_for, dated_fact, normalize, visit_date,
    LEISURE, lake_season_conflict,
)
from src.rag.trip_time import HOURS, SPAN, START, departure_id, destination_id, reserve_minutes, start_and_duration, trip_language
from src.tickets import asked_options
from src.transit import STATION_NAMES, STATION_PATTERN
from src.visits import advance_notice

PLAN = re.compile(r"一日游|1日游|规划|排个|安排|设计|怎么玩|半日游|路线|行程|一天游|玩一天|逛一天|游北京|推荐(?:一|半)天")
AROUND = re.compile(r"一日游|1日游|半日游|(?<![周期拜])一天|半天|外加|附近.{0,6}(?:路线|行程)")
SKIP_BEFORE = re.compile(
    r"(?:不(?:想|要|用|再|打算|准备|考虑|安排)?(?:去|玩|逛|看|参观)?|去过|玩过|逛过|看过|"
    r"跳过|去掉|排除|避开|取消|略过|除了?|没约到|没抢到|不想再去|不要安排|不考虑去)(?:了|的|去)?$"
)
SKIP_AFTER = re.compile(
    r"^(?:的?票)?(?:已经|都|也|就|我|这次)?(?:不去|不想去|不考虑|去过|玩过|逛过|太远|没票|没抢到|没约上|没约到|约不上|约不到|抢不到|去不了)"
)


def exclude_places(question: str, catalog: PlaceCatalog) -> tuple[str, tuple[str, ...]]:
    """Don't route via places that appear only in negative clauses of a trip request."""
    text = normalize(question)
    if not (PLAN.search(text) or DAY_INTENT.search(text)) or "我的行程是" in text:
        return question, ()
    excluded = []
    kept = []
    pos = 0
    for match in catalog.pattern.finditer(text):
        before = text[pos:match.start()]
        prefix = SKIP_BEFORE.search(before)
        suffix = SKIP_AFTER.search(text[match.end():])
        joined = excluded and re.fullmatch(r"(?:和|跟|、|及|以及|还有|或)", before)
        if prefix or suffix or joined:
            kept.append(before[:prefix.start()] if prefix else before)
            excluded.append(catalog.aliases[match[0]])
            pos = match.end() + (suffix.end() if suffix else 0)
    if not excluded:
        return question, ()
    kept.append(text[pos:])
    return "".join(kept), tuple(dict.fromkeys(excluded))
UNSUPPORTED = re.compile(
    r"报团|旅行社|包车|全国|外地游|上海|天津|环球影城|迪士尼|清华|北大|北京大学|欢乐谷|故宫角楼咖啡|"
    r"机场|火车站|租车|跨城|其他城市|自驾|路书|开车|几号线|：//|https?://|[0-9]个人|人均住宿"
)
INTERESTS = {
    "亲子出游": r"亲子|儿童|孩子|小朋友|小孩|家庭|带娃|遛娃|宝宝",
    "公园自然": r"公园|园林|自然|湖景|散步|踏青|花海",
    "胡同街区": r"胡同|街区|老北京|街巷|古街|老街",
    "博物馆展馆": r"博物馆|展馆|场馆|看展|展览|文博|室内|雨天|下雨",
    "历史人文": r"历史|人文|文化|古代|古迹|古建|第一次|首次",
    "摄影打卡": r"摄影|拍照|出片|打卡",
    "皇家建筑": r"皇家|中轴线|宫殿|古建",
    "祈福寺庙": r"寺庙|祈福|佛教",
    "长城郊游": r"长城|郊游|郊外",
    "美食购物": r"购物|逛街|小吃|老字号",
}


def _as_filters(text: str, spec: Constraints, catalog: PlaceCatalog) -> tuple[PlaceFilter, ...]:
    constraints = []
    if spec.indoor and not re.search(r"优先室内|室内优先|尽量室内|室内为主", text):
        constraints.append(("只去室内", Constraints(indoor=True)))
    if spec.family:
        constraints.append(("适合亲子", Constraints(family=True)))
    if spec.booking == "否":
        constraints.append(("无需预约", Constraints(booking="否")))
    if spec.sights:
        constraints.append(("、".join(spec.sights), Constraints(sights=spec.sights)))
    if spec.category and (spec.category in {"博物馆", "长城"} or re.search(r"只[去看逛选要]|全[部程]", text)):
        constraints.append(("只去" + spec.category, Constraints(category=spec.category)))
    return tuple(
        PlaceFilter(label, frozenset(key for key, doc in catalog.facts.items() if condition.accepts(doc)))
        for label, condition in constraints
    )


def suggest_route(
    question: str, catalog: PlaceCatalog, planner: RoutePlanner, today: date, top_k: int,
    skipped: tuple[str, ...] = (),
) -> RetrievalResult | None:
    """Handle an open-ended planning request, leaving comparisons and factual Q&A alone."""
    text = normalize(question)
    if not text or top_k < 3 or OTHER_INTENT.search(text) or OUTSIDE.search(text) or OTHER_VENUE.search(text):
        return None
    if UNSUPPORTED.search(text) or re.search(r"开放安排|闭馆安排|对比|沿途|我[的这].{0,3}行程", text):
        return None
    wants_day = PLAN.search(text) or (SPAN.search(text) and re.search("出发|逛|玩", text)) or (
        re.search(r"一天|半天|\d+个?小时|只去室内|只想去室内", text)
        and re.search(r"玩|旅游|亲子|带娃|带孩子|预算|元以内", text)
    )
    if not wants_day:
        return None
    text = trip_language(text)
    origin = departure_id(text, catalog.aliases)
    if origin is None:
        return None
    destination = destination_id(text, origin)
    # A station used for departure or pickup must not also restrict every sight
    # to that one stop or count as a namesake attraction.
    body = STATION_PATTERN.sub(" ", text) if origin in STATION_NAMES.values() or destination else text
    via = catalog.via_filter(body)
    if via:
        body = via[2]
        if not origin and via[0] in STATION_NAMES and re.search("附近|周边|出站|下车", text):
            origin = STATION_NAMES[via[0]]
    ids = catalog.match(body)
    selected = tuple(key for key in ids if key != origin)
    if len(selected) > 1:
        return None
    required = [r for r in planner.attractions if r["id"] in selected]
    schedule, entries = appointments_for(text, required)
    if selected and not (AROUND.search(text) or HOURS.search(text) or START.search(schedule)
                         or SPAN.search(schedule) or entries):
        return None
    only = bool(selected and re.search(r"仅游|只[逛去看](?!室内)", text))
    if selected and re.search(r"需要多久|游览时长|花多久", text):
        return None
    if selected and not PLAN.search(text) and re.search(r"够不够|够吗|来得及吗", text):
        return None
    explicit = visit_date(text, today)
    if not explicit and (CALENDAR.search(text) or re.search(r"\d月|暑假|国庆|春节|寒假|春季|秋季|夏天|冬天", text)):
        return None
    body = catalog.pattern.sub("", body)
    topics = tuple(name for name, pattern in INTERESTS.items() if re.search(pattern, body))
    spec = constraints_for(body, catalog.districts, explicit)
    crowds = re.search(r"不想排队|避开人[群潮流]|不排队|人少点|别太挤", text)
    easy = bool(LEISURE.search(text) or (crowds and "紧凑" not in text))
    if not (selected or topics or spec.keys or origin or skipped or via or easy or "北京" in text or text == "一日游"):
        return None
    if spec.closed:
        return None
    if not (window := start_and_duration(schedule)):
        return None
    start, duration = window
    far = spec.category == "长城" or any(r["category"] == "长城" for r in required)
    if duration == 600 and not re.search(r"\d点|[一七八九十]点|小时|\d:\d\d", schedule):
        start, duration = (time(7), 600) if far else (time(9), 480)
    day = _visit_day(text, required, explicit.isoformat() if explicit else "", today, start)
    if not today <= day <= today + timedelta(days=30) or lake_season_conflict(text, day):
        return None
    budget = spec.price_limit if spec.price_limit is not None else 200
    if spec.free:
        budget = 0
    if not 0 <= budget <= 1000:
        return None
    filters = _as_filters(body, spec, catalog)
    if via:
        filters += (PlaceFilter(via[0] + "可达", via[1], via[0]),)
    areas = tuple(sorted(area for area in catalog.districts if area and area in body))
    pace = "轻松" if easy else "紧凑" if "紧凑" in text else "标准"
    back = with_return(text, default=far)
    request = RouteRequest(
        day, start, duration, budget, interests=topics or (() if selected or easy else ("历史人文", "皇家建筑")),
        districts=areas, pace=pace, filters=filters,
        must_ids=selected, only_selected=only, combo_ids=package_ids(text, [catalog.facts[key] for key in selected]),
        entry_windows=entries, extra_tickets=asked_options(text, required),
        prefer_indoor=spec.indoor and not any(f.label == "只去室内" for f in filters),
        include_lunch=with_lunch(text, start),
        include_return=back, destination_id=destination if back else "",
        station_reserve=reserve_minutes(text, origin) if back else 0,
        origin_id="" if origin == "tiananmen" else origin,
        exclude_ids=skipped + ((origin,) if origin in catalog.facts and origin not in skipped else ()),
    )
    plan = planner.plan(request)
    proposed = ""
    if not plan.stops:
        reason = " ".join(note for note in plan.notes if not note.startswith("已排除"))
        alternative = suggest_request(planner, plan, today + timedelta(days=30))
        if not alternative:
            hits = [RetrievalHit(dated_fact(catalog.facts[key], day)) for key in selected]
            advice = DayAdvice(f"{_day_label(day)} 暂时排不下。", reason, (), plan, {})
            return RetrievalResult(hits=hits, structured=True, reason=reason, day_advice=advice)
        proposed = f"{_day_label(day)} {reason}\n\n可改为 **{describe_changes(request, alternative)}**。"
        if entries and alternative.plan_date != day:
            proposed += "原预约不能直接沿用，请核实新日期是否可约。"
        day, budget = alternative.plan_date, alternative.budget_cny
        plan = planner.plan(alternative)
    keys = [stop.attraction["id"] for stop in plan.attraction_stops]
    if len(keys) > top_k:
        return None
    hits = [RetrievalHit(dated_fact(catalog.facts[key], day)) for key in keys]
    refs = {key: n for n, key in enumerate(keys, 1)}
    finish = plan.return_stop.name if plan.return_stop else "结束"
    cost = f"成人门票共 {plan.total_ticket} 元" if plan.total_ticket else "全程免门票"
    title = f"建议逛 {len(keys)} 处，{cost}，预计 {clock(plan.stops[-1].departure)} {finish}。"
    if plan.tight_connection:
        title += f"距 {clock(plan.end_dt)} {plan.margin_label}，赶车时间偏紧。"
    criteria = (["轻松节奏"] if easy else []) + list(areas) + [f.label for f in filters]
    if skipped:
        criteria.append("已跳过" + "、".join(catalog.facts[k]["title"].split(" · ")[0] for k in skipped))
    if entries:
        criteria.append(f"{required[0]['name']} {entries[0].label} 入场")
    if spec.price_limit is not None and not spec.free:
        criteria.append(f"门票预算 {budget} 元")
    if plan.meal_stop:
        criteria.append("含午餐")
    if not plan.return_stop:
        criteria.append("未计返程")
    detail = f"{_day_label(day)} {clock(plan.start_dt)} 从{plan.start_name}出发，行程约 {format_minutes(plan.used_minutes)}。"
    if proposed:
        detail = f"{proposed}\n\n{title}\n\n{detail}"
        title = "原条件暂时排不下，下面是一条备选路线。"
    if criteria:
        detail += "  \n" + " · ".join(criteria)
    notes = []
    if crowds:
        notes.append("暂时查不到实时排队情况。请给安检和入场多留一些时间。")
    if via:
        notes.append("按参考下车站筛选，站间交通为估算，未查询实时换乘。")
    if short := shortened_places(plan):
        notes.append("、".join(short) + "的停留时间比建议时长短。")
    if plan.start_dt < settings.beijing_now():
        notes.append("出发时间已过，请调整日期或时间。")
    for note in plan.notes[:-2]:
        if not note.startswith(("已排除", "已达到", "路线未覆盖")):
            notes.append(note)
    if booking := [s.name for s in plan.attraction_stops if s.attraction.get("reservation_required") == "必须"]:
        notes.append("、".join(booking) + "须提前预约。")
    for place in required:
        if place.get("advance_days") and day == today:
            notes.append(place["name"] + advance_notice(place) + "。")
    notes.extend(timing_reminders(plan))
    if any(s.attraction["id"] == "tianwenguan" and not s.extra for s in plan.attraction_stops):
        notes.append("天文馆按展厅票计算，剧场需单独购票。")
    notes.append("按成人门票估算，其他项目、交通和餐饮另计。出发前请核实开放与预约。")
    advice = DayAdvice(title, detail, tuple(notes), plan, refs)
    return RetrievalResult(hits=hits, structured=True, day_advice=advice)
