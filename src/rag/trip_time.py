"""Read departure, end and duration as a single same-day time window."""

from __future__ import annotations

import re
from datetime import time

from src.planner.timing import RAIL_RESERVES, valid_trip_window
from src.transit import STATION_NAMES, STATION_PATTERN, trip_stations

_DIGITS = "零一二三四五六七八九"
_HOUR = r"(?:\d{1,2}|二十[一二三]?|十[一二三四五六七八九]?|[一二两三四五六七八九])"
_CLOCK = rf"(?<![\d:])(?:早上|清晨|上午|中午|下午|傍晚|晚上)?{_HOUR}(?::\d{{2}}|点(?:半|\d{{1,2}}分?)?钟?)"
_ORIGIN = r"(?:从)?[^。，,?！!、：:\d]{2,17}?"
START = re.compile(rf"(?P<start>{_CLOCK})(?:左右|整)?(?:出发|开始|动身|走|(?={_ORIGIN}出发))")
SPAN = re.compile(rf"(?P<start>{_CLOCK})(?:至|到|[-–—~])(?P<end>{_CLOCK})")
FINISH = re.compile(rf"(?P<end>{_CLOCK})(?:之?前)?(?:必须|需要|要|得)?(?:结束|回到?|返回|赶回|赶到|离开|到达终点)")
HOURS = re.compile(r"(?<![\d.])(\d{1,2}|[一两二三四五六七八九十])(?:(?:个?半|\.5)小时|个?小时半?)")
FROM = re.compile(rf"从(?P<place>[^。，,?！!、]{{1,18}}?)(?:附近)?的?(?:{_CLOCK}(?:左右)?)?出发")
_STATION = "(?:" + STATION_PATTERN.pattern + ")"
STATION_END = re.compile(rf"(?:回到?|返回|赶回|前往|赶到|送到)(?P<station>{_STATION})")
_ARRIVAL = re.compile(
    rf"(?P<at>{_CLOCK})?(?:左右)?(?P<deadline>(?:之?前)?(?:必须|需要|要|得|赶)?)"
    rf"(?<![回送])(?:抵达|到达?)(?P<station>{_STATION})"
)
_HUB = "(?P<hub>" + "|".join(s["name"] for s in trip_stations().values() if s["kind"] == "rail") + "|[南西北]站)"
_TRAIN = r"(?:高铁|火车|动车|列车)"
_BOARD = rf"(?:要|得)?(?:赶|乘坐|乘|坐|搭)?(?:的)?{_TRAIN}"
_TRAIN_CLOCK = rf"(?P<at>{_CLOCK})"
_TRAINS = tuple(map(re.compile, (
    rf"(?:回到?|返回|赶到|去|在){_HUB}[,，]?(?:赶|坐|乘)?{_TRAIN_CLOCK}的?{_TRAIN}",
    rf"{_TRAIN_CLOCK}(?:的)?(?:从|在|到)?{_HUB}(?:出发|开车|发车)?{_BOARD}",
    rf"{_HUB}(?:出发的|的)?{_TRAIN_CLOCK}(?:开车|发车)?{_BOARD}",
    rf"{_TRAIN_CLOCK}的?{_TRAIN}(?:从|在){_HUB}(?:出发|开车|发车)?",
)))
TRAIN_CHANGE = re.compile(rf"{_TRAIN_CLOCK}(?:的车|的?{_TRAIN}|发车|开车)")
RESERVE = re.compile(r"(?:候车|安检|进站)?(?:预留|留出|提前)(?:改到|改成)?(30|45|60|90)分钟")


def train_language(text: str) -> str:
    """Interpret an explicit train departure separately from '17 点前到站'."""
    if not re.search(_TRAIN, text) or re.search("车票|车次|时刻表|票价|余票", text):
        return text
    compact = re.sub(r"\s+", "", text).replace("：", ":")
    for pattern in _TRAINS:
        if not (match := pattern.search(compact)):
            continue
        station = match["hub"]
        if len(station) == 2:
            station = "北京" + station
        replacement = f'{match["at"]}返回{station}'
        if not RESERVE.search(compact):
            replacement += ",候车预留45分钟"
        return compact[:match.start()] + replacement + compact[match.end():]
    return text


def reserve_minutes(text: str, origin: str) -> int:
    match = RESERVE.search(text)
    if not match or int(match[1]) not in RAIL_RESERVES:
        return 0
    target = destination_id(text, origin) or origin
    return int(match[1]) if trip_stations().get(target, {}).get("kind") == "rail" else 0


def needs_terminal(text: str) -> bool:
    """Don't spend the train departure time on sightseeing if a station is missing."""
    return bool(TRAIN_CHANGE.search(text) and re.search(r"火车|高铁|动车|列车", text)
                and not re.search(r"车票|车次|时刻表|票价|余票", text)
                and re.search(r"游|逛|玩|路线|景点|安排|来得及|行程|半天|一天", text))


def trip_language(text: str) -> str:
    """Distinguish arriving in Beijing at 9 from having to be at a station by 17."""
    if "站" not in text:
        return text
    text = re.sub(r"(?:地铁|公交)站", "站", text)
    text = re.sub(rf"(?:地铁(?:\d+号线)?|公交)(?={_STATION})", "", text)
    text = text.replace("故宫站", "神武门站").replace("慕田峪景区站", "慕田峪环岛站")
    # Only read “西站” as a shorthand in a departure or arrival phrase, never in “天安门西站”.
    text = re.sub(r"(?<=[从往到达回返在去])([西南北]站)", r"北京\1", text)
    text = re.sub(rf"从({_STATION})(?=[,，、。]|去|玩|逛|开始|游览|规划)", r"从\1出发", text)
    text = re.sub(rf"({_STATION})附近(?=出发)", r"\1", text)
    text = re.sub(rf"(?<!从)({_STATION})({_CLOCK})出发", r"从\1\2出发", text)

    def render(match: re.Match) -> str:
        before = text[:match.start()]
        at, station = match["at"] or "", match["station"]
        if match["deadline"] or re.search(r"出发|之后|最后|游完|逛完|结束|返程|(?:到达?|抵达)" + _STATION, before):
            return f"{at}返回{station}"
        if at or not before or text[match.end():].startswith(("后", "出发", "，", ",")):
            return f"{at}从{station}出发"
        return match[0]

    return _ARRIVAL.sub(render, text).replace("出发出发", "出发")


def destination_id(text: str, origin: str) -> str:
    if match := STATION_END.search(text):
        key = STATION_NAMES[match["station"]]
        return key if key != origin else ""
    return ""


def change_clock(text: str, group: str, clock: str, schedule: str) -> str:
    """Change a clock in place, keeping any adjacent origin and deadline."""
    match = SPAN.search(schedule) or (START if group == "start" else FINISH).search(schedule)
    if match:
        left, right = match.span(group)
        return text[:left] + clock + text[right:]
    if group == "start":
        return text + "," + clock + "出发"
    return text + "," + clock + "前结束"


def switch_terminal(text: str, update: str) -> str | None:
    """Resolve a short station change without altering either clock."""
    match = re.search(r"(返程|回程|终点|起点|出发地|出发站)(?:地点|车站|改到|换到|改为|改成|换成|是|去|到|从)*"
                      rf"({_STATION}|[西南北]站)", update)
    if match:
        name = match[2] if len(match[2]) > 2 else "北京" + match[2]
        departing = match[1] in ("出发地", "起点", "出发站")
    elif destination := STATION_END.search(update):
        name, departing = destination["station"], False
    elif (departure := FROM.search(update)) and departure["place"] in STATION_NAMES:
        name, departing = departure["place"], True
    else:
        return None
    if departing:
        if origin := FROM.search(text):
            return text[:origin.start("place")] + name + text[origin.end("place"):]
        return text + f",从{name}出发"
    if end := STATION_END.search(text):
        return text[:end.start("station")] + name + text[end.end("station"):]
    return text + f",返回{name}"


def _number(value: str) -> int:
    if value.isdigit():
        return int(value)
    if "十" in value:
        tens, ones = value.split("十")
        return (_number(tens) if tens else 1) * 10 + (_number(ones) if ones else 0)
    return _DIGITS.index(value.replace("两", "二"))


def _clock(text: str, *, afternoon: bool = False) -> int:
    token = re.search(rf"({_HOUR})(?::(\d{{2}})|点(半|\d{{1,2}}分?)?)", text)
    if not token:
        return -1
    hour = _number(token[1])
    value = token[2] or token[3] or "0"
    minute = 30 if value == "半" else int(value.removesuffix("分"))
    if minute >= 60 or hour >= 24:
        return -1
    if hour < 12 and (afternoon or text.startswith(("中午", "下午", "晚上", "傍晚"))):
        hour += 12
    return hour * 60 + minute


def departure_id(text: str, aliases: dict[str, str]) -> str | None:
    """An unknown origin must not be silently replaced by the default landmark."""
    aliases = {**aliases, **STATION_NAMES}
    if match := FROM.search(text):
        return aliases.get(match["place"])
    if "出发" in text:
        lead = text.split("出发", 1)[0].removesuffix("附近")
        for name in sorted(aliases, key=len, reverse=True):
            if lead.endswith(name):
                return aliases[name]
    return ""


def start_and_duration(text: str) -> tuple[time, int] | None:
    """Appointment slots have already been removed by appointments_for()."""
    span = SPAN.search(text)
    departure = span or START.search(text)
    finish = span or FINISH.search(text)
    before_finish = text[:finish.start()] if finish else text
    afternoon = "下午" in before_finish or "午后" in before_finish
    departure = departure or re.search(
        rf"(?P<start>{_CLOCK})(?:[，,]|去|逛|玩|从|进京|到京|到北京|到达|到(?=[,，]))", text,
    )
    start = _clock(departure["start"]) if departure else (780 if afternoon else 480)
    if start < 0:
        return None
    duration = 240 if (start >= 780 and not finish) or re.search(r"半天|半日|只(?:有|玩到)?上午", text) else 600
    length = HOURS.search(text)
    if length:
        duration = _number(length[1]) * 60 + (30 if re.search(r"半|\.5", length[0]) else 0)
    if finish:
        end = _clock(finish["end"])
        if 0 < end < 420 and not finish["end"].startswith(("早上", "上午", "清晨")):
            end += 720
        if not departure and RESERVE.search(text) and "上午" not in text:
            # A half day before the train is a window counting back from departure.
            start = max(start, min(990, end - duration))
        duration = min(duration, end - start)
    duration = min(duration, 23 * 60 + 30 - start) if not length else duration
    if not valid_trip_window(start, duration):
        return None
    return time(*divmod(start, 60)), duration
