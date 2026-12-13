"""Build the RAG knowledge documents from curated attraction data.

Every document carries explicit provenance: data_type, source and updated_at.
Documents are either attraction-level facts/intros or dataset-derived summaries.
No real-time claims are invented.
"""

from __future__ import annotations

import json
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Iterable

from config import settings
from src.transit import transit_options
from src.kg.builder import haversine_km
from src.visits import booking_guide, load_attractions

DOC_TYPES = {
    "attraction_intro": "景点简介与看点",
    "attraction_facts": "景点实用信息",
    "district_guide": "区域景点汇总",
    "theme_guide": "主题景点汇总",
    "nearby_pairs": "邻近景点组合",
    "general_advice": "通用出行建议",
}


def _split(value: str) -> list[str]:
    return [item.strip() for item in str(value or "").split(";") if item.strip()]


def load_intros(path: Path = settings.CURATED_DIR / "attraction_intros.json") -> dict[str, dict]:
    if not Path(path).exists():
        return {}
    return json.loads(Path(path).read_text(encoding="utf-8"))


def reviewed_intro(record: dict, intro: dict) -> dict:
    """Share the same visible description across detail, citation and retrieval."""
    return {
        "intro": record.get("intro_override") or intro.get("intro", ""),
        "highlights": record.get("highlights_override") or intro.get("highlights", ""),
    }


def _nearest(records: list[dict], record: dict, limit: int = 3, max_km: float = 4.0) -> list[tuple[dict, float]]:
    distances = []
    for other in records:
        if other["id"] == record["id"]:
            continue
        distance = round(haversine_km(record["lat"], record["lng"], other["lat"], other["lng"]), 2)
        if distance <= max_km:
            distances.append((other, distance))
    distances.sort(key=lambda item: item[1])
    return distances[:limit]


def _intro_doc(record: dict, intro: dict) -> dict:
    text = (
        f"{record['name']}（{record['category']}，{record['district']}）\n"
        f"简介：{intro.get('intro', '')}\n"
        f"主要看点：{intro.get('highlights', '')}\n"
        f"建议游览时长：约 {record.get('recommended_duration_min', 0)} 分钟"
    )
    return {
        "doc_id": f"attraction:{record['id']}:intro",
        "doc_type": "attraction_intro",
        "title": f"{record['name']} · 简介与看点",
        "text": text,
        "attraction_id": record["id"],
        "district": record.get("district", ""),
        "category": record.get("category", ""),
        "data_type": "curated_intro",
        "source": "项目组整理（基于公开常识）",
        "source_urls": record.get("source_urls", ""),
        "updated_at": (record.get("snapshot_date") if record.get("intro_override") or record.get("highlights_override")
                       else record.get("original_date")) or record.get("snapshot_date", settings.SNAPSHOT_DATE),
    }


def _facts_doc(record: dict, nearby: list[tuple[dict, float]]) -> dict:
    closed = record.get("closed_days") or "无固定闭馆日"
    booking = record.get("reservation_required")
    reservation = {"必须": "须预约", "建议": "建议预约", "否": "无需预约"}.get(booking, booking or "以官方公告为准")
    ticket = record.get("price_text") or f"{record.get('ticket_price_cny', 0)} 元；{record.get('ticket_note', '')}"
    nearby_text = "、".join(f"{item['name']}（直线约 {distance} 公里）" for item, distance in nearby) or "暂无"
    address = record.get("address", "")
    district = record.get("district", "")
    if district and address.startswith(district):
        address_line = address
    else:
        address_line = f"{district}{address}"
    lines = [
        f"{record['name']} 实用信息",
        f"别名：{record.get('aliases') or record['name']}",
        f"地址：{address_line}",
        *([f"到访建议：{record['access_note']}"] if record.get("access_note") else []),
        *([f"公共交通：{'；'.join(options)}"] if (options := transit_options(record)) else []),
        f"开放时间：{record.get('open_hours', '')}",
        f"闭馆日：{closed}",
        f"预约要求：{reservation}",
        *([f"预约方式：{guide}"] if (guide := booking_guide(record)) else []),
        f"门票：{ticket}",
        *([f"{record['combo_name']}范围：{record['combo_includes']}"] if record.get("combo_includes") else []),
        *([f"参观提示：{record['visit_note']}"] if record.get("visit_note") else []),
        *([f"赏荷与游船：{record['lake_visit']}荷花为夏季景观，游船冬季可能停航，船票另计。"] if record.get("lake_visit") else []),
        f"建议游览时长：约 {record.get('recommended_duration_min', 0)} 分钟",
        f"类型与标签：{record.get('category', '')}；{record.get('tags', '')}",
        f"适合人群：{record.get('suitable_for', '')}",
        f"室内外：{record.get('indoor', '')}",
        f"周边相近景点：{nearby_text}",
    ]
    if record.get("confidence") == "estimate":
        lines.append("适用范围：" + (record.get("scope_note") or "时间和票价为估算，需核实当日安排") + "。")
    if record.get("data_note"):
        lines.append(f"数据说明：{record['data_note']}")
    lines.append(f"数据来源：{record.get('source_urls', '')}")
    lines.append(f"数据快照：{record.get('snapshot_date', settings.SNAPSHOT_DATE)}，出发前请以官方最新公告为准。")
    return {
        "doc_id": f"attraction:{record['id']}:facts",
        "doc_type": "attraction_facts",
        "title": f"{record['name']} · 实用信息（开放时间/门票/预约）",
        "text": "\n".join(lines),
        "attraction_id": record["id"],
        "district": record.get("district", ""),
        "category": record.get("category", ""),
        "aliases": _split(record.get("aliases", "")),
        "indoor": record.get("indoor", ""),
        "suitable_for": _split(record.get("suitable_for", "")),
        "tags": _split(record.get("tags", "")),
        "nearby": [item["id"] for item, _ in nearby],
        "reservation": booking,
        "booking": record.get("booking", {}),
        "closed_days": record.get("closed_days", ""),
        "partial_close": record.get("partial_close", ""),
        "core_label": record.get("core_label", ""),
        "lake_visit": record.get("lake_visit", ""),
        "day_note": record.get("day_note", ""),
        "core_open_override": record.get("core_open_override"),
        "price": record.get("ticket_price_cny"),
        "ticket_label": record.get("ticket_label", ""),
        "ticket_options": record.get("ticket_options", []),
        "options_include_entry": record.get("options_include_entry", False),
        "combo_name": record.get("combo_name", "联票"),
        "combo_includes": record.get("combo_includes", ""),
        "combo_sights": record.get("combo_sights", []),
        "duration": record.get("recommended_duration_min"),
        "coordinates": [record["lat"], record["lng"]],
        "access_points": record.get("access_points", []),
        "periods": record.get("periods", []),
        "data_type": record.get("data_type", "curated_snapshot"),
        "source": "景点资料与参观规则",
        "transit": record.get("transit", {}),
        "source_urls": record.get("source_urls", ""),
        "updated_at": record.get("snapshot_date", settings.SNAPSHOT_DATE),
    }


def _district_docs(records: list[dict]) -> list[dict]:
    grouped: dict[str, list[dict]] = defaultdict(list)
    for record in records:
        grouped[record.get("district", "其他")].append(record)

    docs = []
    updated_at = records[0].get("snapshot_date", settings.SNAPSHOT_DATE) if records else settings.SNAPSHOT_DATE
    for district, items in sorted(grouped.items(), key=lambda item: (-len(item[1]), item[0])):
        listing = "、".join(f"{item['name']}（{item['category']}）" for item in sorted(items, key=lambda x: x["name"]))
        text = f"{district}共有 {len(items)} 个已收录景点：{listing}。\n资料汇总日期： {updated_at}。"
        docs.append(
            {
                "doc_id": f"district:{district}",
                "doc_type": "district_guide",
                "title": f"{district}景点一览",
                "text": text,
                "attraction_id": "",
                "district": district,
                "category": "",
                "data_type": "derived_from_dataset",
                "source": "景点资料与参观规则",
                "source_urls": "",
                "updated_at": updated_at,
            }
        )
    return docs


def _listing_doc(
    key: str,
    title: str,
    intro: str,
    records: list[dict],
    data_type: str = "derived_from_dataset",
) -> dict:
    listing = "、".join(record["name"] for record in sorted(records, key=lambda item: item["name"]))
    text = f"{intro}共 {len(records)} 个：{listing}。\n说明：本条目由景点数据集自动汇总，非实时信息，出行前请核实官方公告。"
    return {
        "doc_id": f"theme:{key}",
        "doc_type": "theme_guide",
        "title": title,
        "text": text,
        "attraction_id": "",
        "district": "",
        "category": "",
        "data_type": data_type,
        "source": "景点资料与参观规则",
        "source_urls": "",
        "updated_at": settings.SNAPSHOT_DATE,
    }


def _theme_docs(records: list[dict]) -> list[dict]:
    docs = [
        _listing_doc(
            "free",
            "北京免费景点汇总",
            "以下景点参考门票为 0 元（部分仍需预约）：",
            [record for record in records if int(record.get("ticket_price_cny") or 0) == 0],
        ),
        _listing_doc(
            "monday_closed",
            "周一闭馆景点汇总",
            "以下景点闭馆日包含周一，安排行程时注意避开：",
            [record for record in records if "周一" in str(record.get("closed_days", ""))],
        ),
        _listing_doc(
            "indoor",
            "室内景点与雨天备选",
            "以下景点以室内为主，适合雨天、高温或寒冷天气：",
            [record for record in records if record.get("indoor") == "室内"],
        ),
        _listing_doc(
            "family",
            "亲子友好景点",
            "以下景点标注适合亲子或家庭出游：",
            [record for record in records if any(k in str(record.get("suitable_for", "")) for k in ("亲子", "家庭"))],
        ),
        _listing_doc(
            "history",
            "历史与人文景点",
            "以下景点适合历史爱好者，包含皇家建筑、博物馆和寺庙等：",
            [
                record
                for record in records
                if any(k in f"{record.get('tags', '')}{record.get('suitable_for', '')}" for k in ("历史", "皇家", "世界遗产", "王府", "寺庙"))
            ],
        ),
        _listing_doc(
            "photo",
            "适合拍照的景点",
            "以下景点标注适合摄影或拍照：",
            [record for record in records if any(k in f"{record.get('tags', '')}{record.get('suitable_for', '')}" for k in ("摄影", "拍照"))],
        ),
        _listing_doc(
            "first_time",
            "首次来京推荐景点",
            "以下景点标注适合首次来京：",
            [record for record in records if "首次来京" in str(record.get("suitable_for", ""))],
        ),
        _listing_doc(
            "reservation",
            "需要提前预约的景点",
            "以下景点通常须预约，热门时段请尽早预约：",
            [record for record in records if record.get("reservation_required") == "必须"],
        ),
        _listing_doc(
            "evening",
            "晚间可游览或散步的景点",
            "以下景点开放时间覆盖傍晚之后，适合安排夜游：",
            [record for record in records if any(k in str(record.get("open_hours", "")) for k in ("21:00", "22:00", "全天开放"))],
        ),
        _listing_doc(
            "high_ticket",
            "门票预算参考（较贵的景点）",
            "以下是参考门票价格较高的景点，便于估算预算：",
            sorted(records, key=lambda item: -int(item.get("ticket_price_cny") or 0))[:10],
        ),
    ]
    budget_text = "\n".join(
        f"- {record['name']}：{record.get('price_text', record.get('ticket_note', ''))}"
        for record in sorted(records, key=lambda item: -int(item.get("ticket_price_cny") or 0))[:12]
    )
    docs.append(
        {
            "doc_id": "theme:ticket_budget",
            "doc_type": "theme_guide",
            "title": "门票价格排序参考",
            "text": f"按全年最高普通成人入场票价排序的前 12 个景点：\n{budget_text}\n说明：价格为人工快照，季节性票价和联票以官方为准。",
            "attraction_id": "",
            "district": "",
            "category": "",
            "data_type": "derived_from_dataset",
            "source": "景点资料与参观规则",
            "source_urls": "",
            "updated_at": settings.SNAPSHOT_DATE,
        }
    )
    return docs


def _nearby_docs(records: list[dict]) -> list[dict]:
    pairs = []
    for index, left in enumerate(records):
        for right in records[index + 1 :]:
            distance = round(haversine_km(left["lat"], left["lng"], right["lat"], right["lng"]), 2)
            if distance <= 1.5:
                pairs.append((left, right, distance))
    pairs.sort(key=lambda item: item[2])
    docs = []
    for left, right, distance in pairs[:15]:
        docs.append(
            {
                "doc_id": f"nearby:{left['id']}:{right['id']}",
                "doc_type": "nearby_pairs",
                "title": f"{left['name']} 与 {right['name']} 相距约 {distance} km",
                "text": (
                    f"{left['name']}（{left.get('category', '')}）与 {right['name']}（{right.get('category', '')}）"
                    f"直线距离约 {distance} 公里，可结合开放时段考虑顺路游览。"
                    f"{left['name']}建议游览约 {left.get('recommended_duration_min', 0)} 分钟，"
                    f"{right['name']}建议约 {right.get('recommended_duration_min', 0)} 分钟。"
                    "距离为坐标直线距离估算，实际步行或乘车请以导航为准。"
                ),
                "attraction_id": "",
                "district": "",
                "category": "",
                "data_type": "derived_from_dataset",
                "source": "景点资料与参观规则",
                "source_urls": "",
                "updated_at": settings.SNAPSHOT_DATE,
            }
        )
    return docs


def _advice_docs() -> list[dict]:
    return [
        {
            "doc_id": "advice:reservation",
            "doc_type": "general_advice",
            "title": "北京热门景点预约与核实提示",
            "text": (
                "北京热门景点普遍实行实名预约，故宫、国家博物馆、天安门广场等常需提前预约。"
                "多数博物馆周一闭馆，节假日和暑期名额紧张，建议提前数天在官方渠道预约。"
                "开放时间、门票和预约规则可能调整，本知识库为快照数据，出发前请以官方最新公告为准。"
            ),
            "attraction_id": "",
            "district": "",
            "category": "",
            "data_type": "general_advice",
            "source": "项目组通用出行建议",
            "source_urls": "",
            "updated_at": settings.SNAPSHOT_DATE,
        },
        {
            "doc_id": "advice:transport",
            "doc_type": "general_advice",
            "title": "北京交通与行程安排通用建议",
            "text": (
                "北京市区主要景点多可乘地铁到达，建议避开早晚高峰。"
                "故宫、天安门、景山、北海等中心城区景点相对集中，适合步行或短途接驳串联。"
                "八达岭、慕田峪、明十三陵等郊区景点距离市区较远，建议单独预留半天到一天。"
                "一日游不宜安排过多景点，应结合各景点建议游览时长和交通时间留出缓冲。"
            ),
            "attraction_id": "",
            "district": "",
            "category": "",
            "data_type": "general_advice",
            "source": "项目组通用出行建议",
            "source_urls": "",
            "updated_at": settings.SNAPSHOT_DATE,
        },
    ]


def build_knowledge_docs(
    attractions: Iterable[dict] | None = None,
    intros: dict[str, dict] | None = None,
) -> list[dict]:
    records = list(attractions) if attractions is not None else load_attractions()
    intro_map = intros if intros is not None else load_intros()

    docs: list[dict] = []
    for record in records:
        nearby = _nearest(records, record)
        intro = reviewed_intro(record, intro_map.get(record["id"], {}))
        if intro["intro"]:
            docs.append(_intro_doc(record, intro))
        facts = _facts_doc(record, nearby)
        if intro["highlights"]:
            # Short labels help people choose between otherwise identical price and time rows.
            facts["highlights"] = _split(intro["highlights"])
        docs.append(facts)
    docs.extend(_district_docs(records))
    docs.extend(_theme_docs(records))
    docs.extend(_nearby_docs(records))
    docs.extend(_advice_docs())

    seen = set()
    for doc in docs:
        if doc["doc_id"] in seen:
            raise ValueError(f"Duplicate doc_id: {doc['doc_id']}")
        seen.add(doc["doc_id"])
    return docs


def write_docs(docs: Iterable[dict], path: Path = settings.KNOWLEDGE_DOCS_JSONL) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        pending = Path(temp) / path.name
        with pending.open("w", encoding="utf-8", newline="\n") as handle:
            for doc in docs:
                handle.write(json.dumps(doc, ensure_ascii=False) + "\n")
        pending.replace(path)
    return path


def load_docs(path: Path = settings.KNOWLEDGE_DOCS_JSONL) -> list[dict]:
    path = Path(path)
    if not path.exists():
        return []
    docs = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                docs.append(json.loads(line))
    return docs
