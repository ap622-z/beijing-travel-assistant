"""Resolve small edits to the most recent travel question without replaying a whole chat."""

from __future__ import annotations

import re

from src.rag.day_trip import DAY_INTENT, LUNCH, RETURN, appointments_for
from src.rag.trip_time import (
    FINISH, HOURS, RESERVE, SPAN, START, STATION_END, TRAIN_CHANGE, change_clock, needs_terminal, switch_terminal, trip_language,
)
from src.transit import STATION_NAMES, trip_stations
from src.rag.route_query import PLAN
from src.rag.selection import BUDGET, CALENDAR, HIGHLIGHTS, LEISURE, LOCATION, PRACTICAL, PlaceCatalog, normalize

WHEN = re.compile(r"大?后天|[今明][天早晚]|(?:这|本|下下?)?(?:星期|礼拜|周)[一二三四五六日天末]")
FILLER = re.compile(r"那|如果|要是|改成|改到|改为|换成|换到|换为|请问|可以|再|只有|只剩|剩下|的话|呢|吗|如何|怎么样|[?,。!]")
COST = re.compile(r"(?:门票)?预算(?:加到|降到|是|改为|改成|换成|调整到|只有|为|只剩|最多|不超过|就)?(\d{1,4})(?!\d)(?:元|块钱?)?")
PERIOD = re.compile(r"(?:早上|上午|下午|中午)(?:出发|开始)?")
PACE = re.compile(LEISURE.pattern + r"|紧凑|标准")
TRIP_FACT = re.compile(r"沿途|这(?:几|两|三|四|五|些)(?:个|处|站|家|景点)|它们|都要|都需|哪些要|哪些需要")


def _strip_day(text: str) -> str:
    return WHEN.sub("", CALENDAR.sub("", text))


def _place_change(update: str, base: str, catalog: PlaceCatalog, places: list[str]) -> str:
    """Handle '不看球幕了' separately from dropping the entire planetarium."""
    if len(places) != 1 or not re.search(r"只去|只逛|不去|不想去|不看|取消|去掉|跳过|不进|不想看", update):
        return ""
    key = places[0]
    keep_only = bool(re.search("只去|只逛", update))
    if not keep_only:
        doc = catalog.facts[key]
        groups = [[item["name"], *item.get("aliases", ())] for item in doc.get("ticket_options", ())]
        groups += [[name] for name in doc.get("combo_sights", ())]
        for names in groups:
            if any(name.lower() in update for name in names):
                title = doc["title"].split(" · ")[0]
                for name in sorted(names, key=len, reverse=True):
                    base = base.replace(name.lower(), "")
                if key not in catalog.match(base):
                    base += "," + title
                return base + ",安排一日游"

    def edit(m: re.Match) -> str:
        same = catalog.aliases[m[0]] == key
        return m[0] if same == keep_only else ""

    base = catalog.pattern.sub(edit, base).strip(",，。?")
    target = catalog.facts[key]["title"].split(" · ")[0]
    return base + (",只去" if keep_only else ",跳过") + target + ",安排一日游"


def resolve_followup(question: str, history: list[dict], catalog: PlaceCatalog) -> str:
    q = normalize(question)
    if not history or len(q) > 48:
        return question
    last = next((m for m in reversed(history[-6:]) if m.get("role") == "user"), {})
    previous = normalize(last.get("content", ""))[:350]
    if not previous:
        return question
    if needs_terminal(previous):
        station = re.sub(r"^(?:在|从|去|是|到)", "", q).rstrip("。!，,")
        if station in ("北站", "南站", "西站"):
            station = "北京" + station
        if trip_stations().get(STATION_NAMES.get(station, ""), {}).get("kind") == "rail":
            replacement = rf"\g<at>返回{station},候车预留45分钟"
            return TRAIN_CHANGE.sub(replacement, previous, count=1) + ",安排一日游"
    places = catalog.match(q)
    old = catalog.match(previous)
    new_day = WHEN.search(q) or CALENDAR.search(q)
    rest = FILLER.sub("", _strip_day(q))
    if last.get("trip") and len(q) <= 30 and "我的行程是" not in previous:
        base = trip_language(previous)
        if new_day:
            base = new_day[0] + _strip_day(base)
        if places and (edited := _place_change(q, base, catalog, places)):
            return edited
        if not places:
            if (returning := RETURN.search(q)) and returning["skip"]:
                base = STATION_END.sub("结束", base)
                base = RETURN.sub("", base)
                return RESERVE.sub("", base) + ",不计返程"
            update = trip_language(q)
            if (hub := STATION_END.search(base)) and (train := TRAIN_CHANGE.search(update)):
                if trip_stations()[STATION_NAMES[hub["station"]]]["kind"] == "rail":
                    update = f'{train["at"]}返回{hub["station"]}'
                    if not RESERVE.search(base):
                        update += ",候车预留45分钟"
            reserve = RESERVE.search(update)
            if reserve:
                base = RESERVE.sub("", base) + f",候车预留{reserve[1]}分钟"
            if re.search(r"不(?:用|必|再)?预留|取消(?:候车)?预留", q):
                return RESERVE.sub("", base)
            terminal = switch_terminal(base, update)
            if terminal:
                base = terminal
                if hub := STATION_END.search(base):
                    base = RETURN.sub(lambda m: "" if m["skip"] else m[0], base)
                    if trip_stations()[STATION_NAMES[hub["station"]]]["kind"] != "rail":
                        base = RESERVE.sub("", base)
            span = SPAN.search(update)
            departure, end = span or START.search(update), span or FINISH.search(update)
            if (departure or end) and not re.search(r"预约|约了|入场|时段|票", q):
                facts = [catalog.facts[k] for k in old]
                schedule, _ = appointments_for(base, facts)
                # Keep the time shown on the card, even when it was originally inferred.
                start = departure["start"] if departure else last.get("trip_start")
                if start and (departure or not (SPAN.search(schedule) or START.search(schedule))):
                    base = change_clock(base, "start", start, schedule)
                    schedule, _ = appointments_for(base, facts)
                if end:
                    base = change_clock(base, "end", end["end"], schedule)
                return base
            if terminal or reserve:
                return base
    if places:
        # “那国博呢？” asks the same concrete question about a different attraction.
        if (len(places) == len(old) == 1 and not catalog.pattern.sub("", rest)
                and ("呢" in q or q.startswith(("那", "换成", "改成")))
                and not PLAN.search(previous) and "我的行程是" not in previous
                and (PRACTICAL.search(previous) or HIGHLIGHTS.search(previous))):
            target = catalog.facts[places[0]]["title"].split(" · ")[0]
            base = _strip_day(previous) if new_day else previous
            return (new_day[0] if new_day else "") + catalog.pattern.sub(target, base)
        return question

    if last.get("trip") and (TRIP_FACT.search(q) or re.fullmatch(r"(?:要|需要|需不需要)?(?:提前)?预约", rest)):
        trip = last["trip"]
        return (_strip_day(trip) if new_day else trip) + "。" + question
    was_route = last.get("trip") or PLAN.search(previous) or (old and DAY_INTENT.search(previous))
    if new_day and not rest and (old or was_route):
        return new_day[0] + _strip_day(previous)
    if not was_route:
        return question
    if "我的行程是" in previous or LOCATION.search(q) or re.search(r"酒店|高铁|机票|餐馆|外卖|住宿|餐厅", q):
        return question

    # Only carry the previous route through short, recognisable changes.
    update = q
    base = trip_language(previous)
    changed = False
    if match := COST.search(update):
        base = BUDGET.sub("", COST.sub("", base))
        base = re.sub(r"免门票|免费|不要钱|不花钱", "", base)
        update = COST.sub(f"预算{match[1]}元", update)
        changed = True
    elif BUDGET.search(update) or "免费" in update:
        base = BUDGET.sub("", COST.sub("", base))
        changed = True
    if PERIOD.search(update):
        base = START.sub("", PERIOD.sub("", base))
        changed = True
    if HOURS.search(update) or "半天" in update:
        base = HOURS.sub("", base).replace("半天", "")
        changed = True
    for rule in (START, RETURN, LUNCH, PACE):
        if rule.search(update):
            base = rule.sub("", base)
            changed = True
    if re.search(r"只(?:去|想去|看)室内|免预约|不(?:用|想|需要)预约|带孩子|带娃|亲子|室内优先|优先室内", update):
        changed = True
    if not changed:
        return question
    if new_day:
        base = _strip_day(base)
    return re.sub(r"[,，]+", "，", base.rstrip("?。!,，") + "，" + update)
