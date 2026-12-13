"""Resolve attraction names and intersect explicit visitor constraints before ranking."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta

from config import settings
from src.kg.builder import haversine_km
from src.transit import STATION_PATTERN, arrival_choices
from src.visits import WEEKDAYS, booking_guide, is_closed_on, visit_on

TRANSIT = re.compile(r"地铁|公交|交通|乘车|坐车|号线|哪[个一]?站|下车|轻轨|高铁|换乘|怎么去")
LOCATION = re.compile(r"地址|在哪|怎么[去走]|位置|出入口|[出入]口|哪.{0,2}门|从哪.{0,3}[进出]|怎么[进出]|会合|集合|午门|神武门|东华门|银锭桥|" + TRANSIT.pattern)
PRACTICAL = re.compile(r"开放|开门|几点|关门|停止入场|最晚|闭门|截止|入园|入馆|闭馆|闭园|开馆|票|预约|免费|价格|多少钱|时间|时长|多久|周[一二三四五六日天]|" + LOCATION.pattern)
HIGHLIGHTS = re.compile(r"看点|好玩|介绍|区别|比较|特色|拍照|历史|值得|推荐|游览|怎么[玩逛]|路线|安排|有什么[好可]|看什么")
NEARBY = re.compile(r"附近|旁边|周边|顺路|周围|一起逛|相邻|搭配")
FOOD = re.compile(r"好吃|吃饭|吃点|吃什么|吃啥|吃午饭|吃晚饭|[里儿去]吃|小吃|美食|餐饮|老字号|餐[厅馆]")
FOLLOWUP = re.compile(r"^(那|还|想看|最晚|看点|能|要|它|那里|这里|这[个里家]|如果|今天|明天|后天|周|星期|几点|是否|怎么|在哪|多[久长]|多少|门票|需要|有啥|有什么|可以|多少钱|建议|好玩|开放|预约|现在|请问)")
OUTSIDE = re.compile(r"酒店|民宿|住宿|宾馆|高铁|动车|机票|航班|火车票|车次|租车|房价|股票|餐[厅馆]|美食店|外卖|天气预报查询|气温")
ROUTE = re.compile(r"行程|路线|(?<![周期拜])[一二两三四五六七八九十0-9]天|一日游|安排|串联|怎么玩")
GENERIC = re.compile(r"景点|景区|去哪里|哪些|推荐|[哪何]儿|[哪何]里|哪[几家个]|有没有|有什么|汇总|一览|排序|有哪些")
RELATIVE_WEEKDAY = re.compile(r"(这|本|下|下下)(?:星期|礼拜|周)([一二三四五六日天])")
BUDGET = re.compile(
    r"(?:不超过|不高于|低于|不到|预算(?:为|只有|是|就)?|上限|最多|少于|限价|以内|控制在)(\d{1,4})(?!\d|[个小分时点天日处公里]|km)(?:块钱?|元)?"
    r"|(?<!\d)(\d{1,4})(?:(?:块钱?|元)(?:以内|以下|之内|封顶|预算)|预算)"
)
CALENDAR = re.compile(
    r"(?<![\d:])(?:(\d{4})[年./-])?(\d{1,2})[月./-](\d{1,2})(?![\d:]|公里|千米|米|km|小时|元|天|分钟|折)(?:日|号)?"
)
WEEKDAY = re.compile(r"(?:星期|礼拜|周)([一二三四五六日天])")
LEISURE = re.compile(r"爸妈|带(?:着|上)?(?:爸爸|妈妈|老人|父母|长辈|爷爷|奶奶)|慢点|慢慢|慢游|轻松|休闲|悠闲|不赶|别太累|不想太累|少走|走不动|不想走太多|别走太多|不想爬")
LOTUS = re.compile(r"荷花|赏荷|看荷|莲花|荷塘")
BOAT = re.compile(r"(?:划|坐|乘|游|租)船|泛舟|荡舟")
INTEREST_TERMS = (
    ("中轴线", re.compile("中轴线")), ("天文仪器", re.compile(r"天文仪器|古代天文台|古天文台")),
    ("赏荷", LOTUS), ("游船", BOAT), ("画廊", re.compile(r"画廊|工业风|工业厂房")),
    ("红叶", re.compile(r"红叶|枫叶|赏枫")), ("郁金香", re.compile("郁金香")),
    ("牡丹", re.compile("牡丹")), ("丁香", re.compile("丁香花")),
    ("四合院", re.compile("四合院")), ("红楼梦", re.compile("红楼梦")),
    ("青铜器", re.compile("青铜器")), ("瓷器", re.compile("瓷器")),
)


def interests_in(query: str) -> tuple[str, ...]:
    return tuple(label for label, pattern in INTEREST_TERMS if pattern.search(query))


def lake_season_conflict(text: str, day: date) -> bool:
    return bool((LOTUS.search(text) and day.month not in {6, 7, 8})
                or (BOAT.search(text) and day.month in {12, 1, 2}))


def booking_check(question: str) -> bool:
    intent = question.rsplit("。", 1)[-1] if "我的行程是" in question else question
    return "预约" in intent and not re.search(r"怎么|如何|哪里|提前几|何时|多久|什么时候|几点|票价|多少钱|开放|闭馆|门票|时间|路线|安排|附近", intent)


OTHER_VENUE = re.compile(
    r"(?:北京|大兴|八达岭)?野生动物园|八达岭野生动物世界|北京海洋馆|(?:台北|臺北|沈阳|沈陽)故宫(?:博物[院馆])?|上海天文馆|"
    r"(?:北京)?环球(?:影城|度假区)|迪士尼(?:乐园)?|(?:北京)?欢乐谷|清华大学|北京大学|"
    r"中国(?:科学技术馆|科技馆)|(?:国家|北京)自然博物馆|北京天桥艺术中心|中国电影博物馆"
)


def normalize(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).lower()


def visit_date(query: str, today: date) -> date | None:
    for offset, pattern in [(3, "大后天"), (2, "后天"), (1, "明天|明早|明晚"), (0, "今天|今早|今晚")]:
        if re.search(pattern, query):
            return today + timedelta(days=offset)
    relative = RELATIVE_WEEKDAY.search(query)
    if relative:
        weeks = relative[1].count("下")
        target = WEEKDAYS.index("周" + relative[2].replace("天", "日"))
        return today + timedelta(days=7 * weeks + target - today.weekday())
    match = CALENDAR.search(query)
    if match:
        year, month, day = match.groups()
        try:
            y = int(year) if year else today.year + int((int(month), int(day)) < (today.month, today.day))
            return date(y, int(month), int(day))
        except ValueError:
            return None
    return None


def dated_fact(doc: dict, day: date | None, weekday: str = "") -> dict:
    """Supply the exact visit day's rule, without changing the shared document."""
    if not doc.get("periods"):
        return doc
    if not day:
        if not weekday:
            return doc
        if weekday in doc.get("closed_days", ""):
            status = "通常闭馆"
        elif weekday == doc.get("partial_close"):
            status = "公园通常开放，部分区域关闭" if doc.get("core_label") else "通常开放，部分区域关闭"
        else:
            status = "通常开放"
        return {**doc, "closed": status == "通常闭馆", "text": f"常规安排：{weekday}{status}，节假日及临时调整以公告为准\n{doc['text']}"}
    info = visit_on(doc, day)
    line = f"{day.year}年{day.month}月{day.day}日（{WEEKDAYS[day.weekday()]}）"
    if is_closed_on(doc, day):
        line += "按常规安排闭馆，法定节假日及临时调整以公告为准"
    else:
        price = info["ticket_price_cny"]
        label = doc.get("ticket_label") or "大门票"
        line += f" {info['visit_hours']}，" + (f"当日{label} {price} 元" if price else "免费")
        if info["partial_today"]:
            line += "，部分区域关闭，详见参观提示"
        elif info.get("combo_note"):
            line += "，" + info["combo_note"].rstrip("。")
    text = doc["text"]
    if doc.get("booking"):
        guide = booking_guide(doc, day)
        text = re.sub(r"(?m)^预约方式：.*$", f"预约方式：{guide}" if guide else "", text)
    if info.get("special_open"):
        # Never put a generic Monday closure alongside a published exception.
        text = re.sub(r"(?m)^参观提示：[^\n]*", "参观提示：" + doc.get("day_note", ""), text)
    return {**doc, "closed": is_closed_on(doc, day), "visit_day": day.isoformat(),
            "day_price": info["ticket_price_cny"], "text": f"本次参观：{line}\n{text}"}


@dataclass
class Selection:
    documents: list[dict] = field(default_factory=list)
    named: set[str] = field(default_factory=set)
    reason: str = ""


@dataclass
class Constraints:
    indoor: bool = False
    family: bool = False
    free: bool = False
    price_limit: int | None = None
    photo: bool = False
    food: bool = False
    booking: str = ""
    category: str = ""
    district: str = ""
    weekday: str = ""
    closed: bool = False
    first: bool = False
    historic: bool = False
    sights: tuple[str, ...] = ()

    def accepts(self, doc: dict) -> bool:
        audience = doc.get("suitable_for", [])
        tags = doc.get("tags", [])
        if self.sights:
            description = "".join((*doc.get("highlights", []), *tags, doc.get("lake_visit", "")))
            if any(s not in description for s in self.sights):
                return False
        if self.indoor and doc.get("indoor") != "室内":
            return False
        if self.family and not ({"亲子", "家庭"} & set(audience)):
            return False
        price = doc.get("day_price", doc.get("price"))
        if self.free and price != 0:
            return False
        if self.price_limit is not None and (price is None or price > self.price_limit):
            return False
        if self.photo and not {"摄影", "拍照"}.intersection(audience + tags):
            return False
        if self.food and not {"美食", "餐饮", "老字号"}.intersection(tags):
            return False
        if self.booking and doc.get("reservation") != self.booking:
            return False
        if self.category and self.category != doc.get("category") and self.category not in tags:
            return False
        if self.district and doc.get("district") != self.district:
            return False
        if self.weekday and (self.weekday in doc.get("closed_days", "")) != self.closed:
            return False
        if self.first and "首次来京" not in audience:
            return False
        if self.historic and not {"皇家建筑", "世界遗产", "古建", "古建筑", "寺庙", "王府"}.intersection(tags):
            return False
        return True

    @property
    def keys(self) -> list[str]:
        return [key for key, value in vars(self).items() if value or (key == "price_limit" and value is not None)]


def constraints_for(text: str, districts: set[str], day: date | None) -> Constraints:
    weekday = WEEKDAY.search(text)
    weekday_name = WEEKDAYS[day.weekday()] if day else ""
    if weekday and not day:
        weekday_name = "周" + weekday[1].replace("天", "日")
    booking = ""
    if re.search(r"(免|不必|不[需用]要?|无[需须]|不想|不[需用]提前|不用提前)(提前)?预约|不约|免约", text):
        booking = "否"
    elif re.search(r"预约|预订", text):
        booking = "必须"
    cap = BUDGET.search(text)
    price_limit = int(cap[1] or cap[2]) - int(cap[0].startswith(("少于", "低于", "不到"))) if cap else None
    return Constraints(
        price_limit=price_limit,
        indoor=bool(re.search(r"雨|室内|躲[雪暑]|不想晒|怕晒|避暑|怕冷", text)) and "不想室内" not in text,
        family=bool(re.search(r"带娃|遛娃|小孩|孩子|亲子|儿童|小朋友|家庭|宝宝", text)),
        free=bool(re.search(r"免费|免[门票]|不要钱|不花钱|不收[门票]|零[元预]|(?<!\d)0元", text)),
        photo=bool(re.search(r"摄影|拍[照摄]|出片", text)),
        food=bool(FOOD.search(text)),
        booking=booking,
        category=next((t for t in ("博物馆", "公园", "长城", "寺庙", "历史街区") if t in text), ""),
        district=next((d for d in districts if d and d in text), ""),
        weekday=weekday_name,
        closed=bool(weekday_name and re.search(r"闭[馆园]|不开[放门馆]|关门|休馆", text) and not re.search(r"不闭|没闭|不关|避开", text)),
        first=bool(re.search(r"初次|首次|第一次", text)),
        historic=bool(re.search(r"古建|皇家建筑", text)),
        sights=interests_in(text),
    )


class PlaceCatalog:
    """Fast paths use only passages that satisfy the query. None delegates to RRF."""

    def __init__(self, docs: list[dict]):
        self.by_id = {d["doc_id"]: d for d in docs}
        self.facts = {d["attraction_id"]: d for d in docs if d.get("doc_type") == "attraction_facts"}
        self.districts = {d.get("district", "") for d in self.facts.values()}
        aliases = {}
        for key, doc in self.facts.items():
            names = [doc["title"].split(" · ")[0], *doc.get("aliases", [])]
            if not doc.get("aliases"):
                for line in doc["text"].splitlines():
                    if line.startswith("别名："):
                        names.extend(line[3:].split(";"))
            aliases.update({normalize(name): key for name in names if len(name.strip()) >= 2})
        self.aliases = aliases
        self.pattern = re.compile("|".join(re.escape(n) for n in sorted(aliases, key=len, reverse=True)) or "(?!)")
        self.via: dict[str, set[str]] = {}
        for key, doc in self.facts.items():
            for ref in arrival_choices(doc):
                for name in (ref["station"], *ref["lines"]):
                    if name not in {"高铁", "公交"}:
                        self.via.setdefault(name, set()).add(key)

    def via_filter(self, text: str) -> tuple[str, frozenset[str], str] | None:
        """Separate the stop name in 动物园站 from the attraction 北京动物园."""
        numerals = "零一二三四五六七八九十"
        text = re.sub(r"(?<![十二])([一二三四五六七八九]|十[一二三四五六七八九]?)号线",
                      lambda m: f"{sum(numerals.index(x) for x in m[1])}号线", text)
        for name in sorted(self.via, key=lambda key: ("站" in key, len(key)), reverse=True):
            short = name.removeprefix("地铁")
            token = name.lower() if name.lower() in text else short.lower()
            if token not in text:
                continue
            if token == short and short[0].isdigit() and not re.search(r"(?<!\d)" + re.escape(short), text):
                continue
            return name, frozenset(self.via[name]), text.replace(token, "")
        return None

    def match(self, query: str) -> list[str]:
        if "站" in query:
            query = STATION_PATTERN.sub(" ", re.sub(r"(?:地铁|公交)站", "站", query))
        return list(dict.fromkeys(self.aliases[m[0]] for m in self.pattern.finditer(query)))

    def _follow_up(self, query: str, history: list[dict]) -> list[str]:
        if len(query) > 40 or not (FOLLOWUP.search(query) or PRACTICAL.search(query) or NEARBY.search(query)):
            return []
        if GENERIC.search(query) and not (NEARBY.search(query) or LOCATION.search(query)) and "它" not in query:
            return []
        for entry in reversed(history[-6:]):
            if entry.get("role") != "user":
                continue
            previous = normalize(entry.get("content", ""))
            ids = self.match(previous)
            if ids:
                return ids
            if GENERIC.search(previous) or OUTSIDE.search(previous):
                break
        return []

    def select(self, text: str, history: list[dict], today: date | None = None) -> Selection | None:
        if not self.facts:
            return None
        query = normalize(text)
        if other := OTHER_VENUE.search(query):
            return Selection(reason=f"现有资料未收录{other[0]}，无法核实这处景点的票价、开放时间或路线。")
        via = self.via_filter(query)
        if (via and not self.match(via[2]) and not OUTSIDE.search(via[2])
                and (not via[2] or re.search("附近|周边|沿线|沿途|景点|能去|直达|适合|哪些|什么|可[玩去]|推荐|逛", via[2]))):
            name, members, rest = via
            day = visit_date(rest, today or settings.beijing_now().date())
            conditions = constraints_for(rest, self.districts, day)
            choices = []
            for key, doc in self.facts.items():
                if key in members:
                    spot = dated_fact(doc, day, conditions.weekday)
                    if conditions.accepts(spot):
                        via_ref = next(ref for ref in arrival_choices(doc)
                                       if name in (ref["station"], *ref["lines"]))
                        choices.append({**spot, "via_label": name, "transit": via_ref})
            if choices:
                return Selection(choices)
            return Selection(reason=f"现有资料里，{name}没有同时符合这些要求的景点。可放宽条件再试。")
        if re.search(r"天气|下雨|下雪|气温", query) and not re.search(r"哪|推荐|适合|能去|行程|景点|去玩|室内", query):
            return Selection(reason="景点资料里没有实时天气。请在行程规划中查看所选日期的北京预报。")
        ids = self.match(query)
        if not ids:
            if (OUTSIDE.search(query) and not (NEARBY.search(query) and FOOD.search(query))) or not re.search(r"[\u4e00-\u9fff]", query):
                return Selection()
            ids = self._follow_up(query, history)
            # Carry a concrete visit day through a short follow-up about the same place.
            if ids and not (WEEKDAY.search(query) or CALENDAR.search(query)
                            or re.search(r"今天|今早|今晚|明[天早晚]|后天|月|淡季|旺季|暑假|寒假|平时|周末", query)):
                for entry in reversed(history[-6:]):
                    if entry.get("role") != "user":
                        continue
                    previous = normalize(entry.get("content", ""))
                    reference = visit_date(previous, today or settings.beijing_now().date())
                    if reference:
                        query = reference.isoformat() + query
                        break
                    if self.match(previous) or WEEKDAY.search(previous):
                        break
        day = visit_date(query, today or settings.beijing_now().date())
        if CALENDAR.search(query) and day is None:
            return Selection(reason="没有识别到有效的出行日期，请检查月份和日期。")
        weekdays = WEEKDAY.findall(query)
        weekday = "周" + weekdays[0].replace("天", "日") if len(weekdays) == 1 else ""
        if ids:
            if len(ids) == 1 and re.search(r"俯瞰|远眺|眺望|拍到|哪里看.{2,8}全景", query):
                views = [
                    doc for doc in self.by_id.values()
                    if doc.get("doc_type") == "attraction_intro" and doc["attraction_id"] != ids[0]
                    and ids[0] in self.match(normalize(doc["text"]))
                    and re.search("俯瞰|远眺|眺望|全景", doc["text"])
                ]
                if views:
                    return Selection(views + [self.facts[doc["attraction_id"]] for doc in views])
            primary = [dated_fact(self.facts[key], day, weekday) for key in ids]
            selected = Selection(primary.copy(), {doc["doc_id"] for doc in primary})
            if len(ids) > 1 and booking_check(query):
                return selected
            if (NEARBY.search(query) and not TRANSIT.search(query) or FOOD.search(query)) and len(ids) == 1:
                filters = constraints_for(self.pattern.sub("", query), self.districts, day)
                anchor = primary[0]
                if anchor.get("coordinates"):
                    neighbors = []
                    for key, doc in self.facts.items():
                        if key == ids[0] or not doc.get("coordinates"):
                            continue
                        distance = haversine_km(*anchor["coordinates"], *doc["coordinates"])
                        if distance <= 4:
                            spot = dated_fact(doc, day, weekday)
                            if filters.accepts(spot):
                                neighbors.append((distance, spot))
                    for distance, spot in sorted(neighbors, key=lambda item: item[0])[:4]:
                        line = f"距{anchor['title'].split(' · ')[0]}：直线约 {distance:.2f} 公里"
                        selected.documents.append({**spot, "distance_km": distance, "text": f"{line}\n{spot['text']}"})
                else:
                    for key in anchor.get("nearby", []):
                        if key in self.facts and filters.accepts(self.facts[key]):
                            selected.documents.append(dated_fact(self.facts[key], day, weekday))
                if len(selected.documents) == 1:
                    selected.reason = ("附近 4 公里内没有收录符合条件的餐饮街区。具体店铺和营业情况请在地图上查询。"
                                       if filters.food else "附近暂未查到同时符合这些条件的景点。")
            elif len(ids) > 1 or HIGHLIGHTS.search(query) or not PRACTICAL.search(query):
                for key in ids:
                    intro = self.by_id.get(f"attraction:{key}:intro")
                    if intro:
                        selected.documents.append(intro)
            if len(ids) > 1 and ROUTE.search(query) and "advice:transport" in self.by_id:
                selected.documents.append(self.by_id["advice:transport"])
            return selected

        if not any(d.get("periods") for d in self.facts.values()):
            return None  # Explicitly loaded earlier-format JSONL.
        if (not BUDGET.search(query) and re.search(r"票价排序|票价最高|门票最贵|门票预算|[票价].*排行", query)
                and "theme:ticket_budget" in self.by_id):
            return Selection([self.by_id["theme:ticket_budget"]])
        if re.search(r"地铁|交通|步行.*安排|换乘", query) and "advice:transport" in self.by_id:
            return Selection([self.by_id["advice:transport"]])
        filters = constraints_for(query, self.districts, day)
        is_list = GENERIC.search(query) or ROUTE.search(query) or "适合" in query
        if not is_list and filters.price_limit is None and (PRACTICAL.search(query) or "附近" in query) and not (filters.district or filters.category):
            return Selection()
        if not filters.keys:
            return None
        if filters.keys == ["district"]:
            key = f"district:{filters.district}"
            return Selection([self.by_id[key]]) if key in self.by_id else None
        special = ""
        if len(filters.keys) == 1:
            special = {"free": "free", "family": "family", "indoor": "indoor", "photo": "photo",
                       "first": "first_time"}.get(filters.keys[0], "")
            if filters.booking == "必须":
                special = "reservation"
        elif filters.keys == ["weekday", "closed"] and filters.weekday == "周一":
            special = "monday_closed"
        if special and not ROUTE.search(query) and f"theme:{special}" in self.by_id:
            return Selection([self.by_id[f"theme:{special}"]])
        candidates = (dated_fact(doc, day, weekday) for doc in self.facts.values())
        matched = [doc for doc in candidates if filters.accepts(doc)]
        if not matched:
            return Selection(reason="已收录的景点里，暂未查到同时符合这些条件的地方。可以放宽一个条件再试。")
        if ROUTE.search(query) and "advice:transport" in self.by_id:
            matched.insert(min(len(matched), 3), self.by_id["advice:transport"])
        return Selection(matched)
