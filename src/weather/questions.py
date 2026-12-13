"""Resolve direct forecast questions separately from hypothetical rainy-day recommendations."""

from __future__ import annotations

import re
from datetime import date, timedelta

from src.rag.selection import CALENDAR, WEEKDAY, normalize, visit_date
from src.visits import WEEKDAYS

ASK = re.compile(r"天气|气温|温度|会[不]?会?下[雨雪]|下[雨雪]吗|降[水雨雪]|风[力速]|多少度|几度|要带伞|用带伞|冷不冷|热不热|有[雨雪]吗|晴[天吗]|雨大吗")
RECOMMEND = re.compile(r"推荐|去哪|哪些|室内|怎么[玩逛]|带[娃孩]|适合去|安排|雨天|下雨天|若|如果|假如")
TRIP = re.compile(r"行程|出游|出行|游览|那天")
WEEK = re.compile(r"未来[一1]周|未来[7七]天|接下来[7七]天|这几天|接下来几天|一周|哪[天日]")
OTHER_CITY = re.compile(r"上海|广州|深圳|杭州|成都|天津|重庆|西安|南京|武汉|郑州|哈尔滨|香港|澳门|国外|日本|纽约|巴黎")


def forecast_dates(
    text: str, today: date, *, trip: date | None = None, followup: bool = False, planning: bool = False,
) -> tuple[date, ...] | None:
    query = normalize(text)
    dated_reply = followup and re.fullmatch(
        r"那?(?:大?后天|[今明][天早晚]|(?:这|下|本)?(?:周|星期)[一二三四五六日天末]|\d+月\d+[日号]?)(?:呢|怎么样|如何)?[?！!。]?", query
    )
    if not dated_reply and (not ASK.search(query) or (not planning and RECOMMEND.search(query))):
        return None
    if OTHER_CITY.search(query) or re.search("小时|几点|逐时|分时|实时|空气质量|雾霾", query):
        return ()
    if WEEK.search(query):
        return tuple(today + timedelta(days=i) for i in range(7))
    if "周末" in query:
        saturday = today + timedelta(days=5 - today.weekday() + (7 if "下周末" in query else 0))
        return tuple(d for d in (saturday, saturday + timedelta(days=1)) if d >= today)
    if "今天" in query and "明天" in query:
        return (today, today + timedelta(days=1))
    day = visit_date(query, today)
    if day is None and CALENDAR.search(query):
        return ()
    weekday = WEEKDAY.search(query)
    if day is None and weekday:
        target = WEEKDAYS.index("周" + weekday[1].replace("天", "日"))
        day = today + timedelta(days=(target - today.weekday()) % 7)
    if day is None and re.search(r"月|季|暑假|寒假|下周|明年|昨天", query):
        return ()
    return (day or (trip if trip and TRIP.search(query) else today),)
