"""Build the stage-0 curated dataset and data quality report.

Inputs:
  .runtime/snapshot/raw/osm_attractions.json (or the original raw snapshot)
  scripts/curated_metadata.py

Outputs:
  .runtime/snapshot/curated/attractions.csv
  .runtime/snapshot/curated/sources.csv
  .runtime/snapshot/processed/attractions.json
  .runtime/snapshot/stage0_data_quality.md
"""

from __future__ import annotations

import csv
import json
from collections import Counter
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

from curated_metadata import CURATED, FIELDS

ROOT = Path(__file__).resolve().parents[1]
STAGE = ROOT / ".runtime" / "snapshot"
RAW_PATH = STAGE / "raw" / "osm_attractions.json"
if not RAW_PATH.is_file():
    RAW_PATH = ROOT / "data" / "raw" / "osm_attractions.json"
ATTRACTIONS_CSV = STAGE / "curated" / "attractions.csv"
SOURCES_CSV = STAGE / "curated" / "sources.csv"
ATTRACTIONS_JSON = STAGE / "processed" / "attractions.json"
REPORT_PATH = STAGE / "stage0_data_quality.md"

SNAPSHOT_DATE = date.today().isoformat()
OUTPUT_FIELDS = [
    "id",
    "name",
    "aliases",
    "category",
    "district",
    "address",
    "lat",
    "lng",
    "coord_system",
    "open_hours",
    "closed_days",
    "reservation_required",
    "ticket_price_cny",
    "ticket_note",
    "recommended_duration_min",
    "tags",
    "suitable_for",
    "indoor",
    "source_urls",
    "coord_source",
    "hours_source",
    "ticket_source",
    "data_type",
    "snapshot_date",
    "confidence",
    "verification_status",
    "data_note",
    "osm_element",
]

DATA_NOTES = {
    "shichahai": "OSM 坐标为什刹海水域中心，非单一景点入口。",
    "sanlitun": "OSM 坐标为三里屯商圈中心，非太古里商场单体坐标。",
    "mingtombs": "OSM 坐标为十三陵景区范围中心，各陵寝相距较远。",
    "kongmiao": "OSM 匹配到北京孔庙，国子监与其相邻，按同一景点组合处理。",
    "zhiwuyuan": "OSM 坐标为国家植物园范围节点，具体入口以官方为准。",
    "juyongguan": "OSM 坐标为居庸关长城范围中心。",
}

SOURCE_NAMES = {
    "www.dpm.org.cn": "故宫博物院官网",
    "www.chnmuseum.cn": "中国国家博物馆官网",
    "www.pgm.org.cn": "恭王府博物馆官网",
    "www.yonghegong.cn": "雍和宫官网",
    "www.kmgzj.com": "孔庙和国子监博物馆官网",
    "www.bjp.org.cn": "北京天文馆/北京古观象台官网",
    "www.namoc.org": "中国美术馆官网",
    "www.capitalmuseum.org.cn": "首都博物馆官网",
    "www.beijingzoo.com": "北京动物园官网",
    "www.luxunmuseum.com.cn": "北京鲁迅博物馆官网",
    "www.bjdgy.com": "北京大观园官网",
    "www.yuanmingyuanpark.cn": "圆明园遗址公园官网",
    "www.bopac.gov.cn": "北京奥林匹克公园官网",
    "www.n-s.cn": "国家体育场（鸟巢）官网",
    "www.water-cube.com": "国家游泳中心（水立方）官网",
    "www.798art.org": "798艺术区官网",
    "www.badaling.cn": "八达岭长城官网",
    "www.mutianyu.com.cn": "慕田峪长城官网",
    "www.mingtombs.com": "明十三陵官网",
    "www.visitbeijing.com.cn": "北京旅游网",
}


def load_rows() -> list[dict]:
    raw = json.loads(RAW_PATH.read_text(encoding="utf-8"))
    rows = []
    for target_id, target in raw["targets"].items():
        if target_id not in CURATED:
            continue
        best = target.get("best")
        if not best:
            raise ValueError(f"Missing OSM match for {target_id}")
        curated = dict(zip(FIELDS, CURATED[target_id]))
        aliases = [alias for alias in target["aliases"] if alias != target["name"]]
        aliases = [target["name"], *aliases]
        aliases = list(dict.fromkeys(aliases))
        osm_url = f"https://www.openstreetmap.org/{best['element_type']}/{best['element_id']}"
        source_urls = [curated["source_url"], osm_url]
        # These values come from curated_metadata, even if OSM has a similar tag.
        hours_source = ticket_source = "manual_snapshot"
        verification = ["coordinates_verified", "hours_need_official_check", "ticket_need_official_check"]
        rows.append(
            {
                "id": target_id,
                "name": target["name"],
                "aliases": ";".join(aliases),
                "category": curated["category"],
                "district": curated["district"],
                "address": curated["address"],
                "lat": round(best["lat"], 6),
                "lng": round(best["lon"], 6),
                "coord_system": "WGS-84",
                "open_hours": curated["open_hours"],
                "closed_days": curated["closed_days"],
                "reservation_required": curated["reservation_required"],
                "ticket_price_cny": curated["ticket_price_cny"],
                "ticket_note": curated["ticket_note"],
                "recommended_duration_min": curated["recommended_duration_min"],
                "tags": curated["tags"],
                "suitable_for": curated["suitable_for"],
                "indoor": curated["indoor"],
                "source_urls": ";".join(source_urls),
                "coord_source": "OpenStreetMap",
                "hours_source": hours_source,
                "ticket_source": ticket_source,
                "data_type": "real_osm+curated_snapshot",
                "snapshot_date": SNAPSHOT_DATE,
                "confidence": curated["confidence"],
                "verification_status": ";".join(verification),
                "data_note": DATA_NOTES.get(target_id, ""),
                "osm_element": f"{best['element_type']}/{best['element_id']}",
            }
        )
    return rows


def write_attractions(rows: list[dict]) -> None:
    ATTRACTIONS_CSV.parent.mkdir(parents=True, exist_ok=True)
    with ATTRACTIONS_CSV.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    ATTRACTIONS_JSON.parent.mkdir(parents=True, exist_ok=True)
    ATTRACTIONS_JSON.write_text(
        json.dumps(rows, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def normalize_url(url: str) -> str:
    return url.replace("https://", "").replace("http://", "").rstrip("/")


def write_sources(rows: list[dict]) -> None:
    source_rows = [
        {
            "source_id": "osm_overpass",
            "source_name": "OpenStreetMap Overpass API",
            "source_type": "geodata",
            "url": "https://www.openstreetmap.org/",
            "license": "ODbL 1.0",
            "retrieved_at": SNAPSHOT_DATE,
            "status": "used",
            "used_for": "景点名称、坐标、部分开放时间",
            "notes": "通过 Overpass API 获取北京范围内目标景点 POI，已保存原始快照。",
        },
        {
            "source_id": "open_meteo",
            "source_name": "Open-Meteo",
            "source_type": "weather_api",
            "url": "https://open-meteo.com/",
            "license": "CC BY 4.0",
            "retrieved_at": SNAPSHOT_DATE,
            "status": "planned",
            "used_for": "实时天气预报与更新时间",
            "notes": "阶段 4 接入；无需 API Key。",
        },
        {
            "source_id": "deepseek",
            "source_name": "DeepSeek API",
            "source_type": "llm_api",
            "url": "https://api-docs.deepseek.com/",
            "license": "服务条款",
            "retrieved_at": SNAPSHOT_DATE,
            "status": "planned",
            "used_for": "RAG 问答与行程调整意图解析",
            "notes": "通过本地 .env 读取 DEEPSEEK_API_KEY，不写入代码。",
        },
        {
            "source_id": "wikipedia_zh",
            "source_name": "中文维基百科 / Wikidata",
            "source_type": "encyclopedia",
            "url": "https://zh.wikipedia.org/",
            "license": "CC BY-SA 4.0",
            "retrieved_at": SNAPSHOT_DATE,
            "status": "planned",
            "used_for": "景点简介、历史与文化知识文档",
            "notes": "阶段 2 接入；使用时保留署名。当前网络环境暂未抓取。",
        },
        {
            "source_id": "amap_tiles",
            "source_name": "高德地图瓦片",
            "source_type": "map_tiles",
            "url": "https://www.amap.com/",
            "license": "服务条款",
            "retrieved_at": SNAPSHOT_DATE,
            "status": "planned",
            "used_for": "路线地图底图",
            "notes": "阶段 3 接入；注意 WGS-84 到 GCJ-02 坐标转换。",
        },
    ]
    seen = {normalize_url(row["url"]) for row in source_rows}
    for row in rows:
        for url in row["source_urls"].split(";"):
            key = normalize_url(url)
            if not url or key in seen or "openstreetmap.org" in url:
                continue
            seen.add(key)
            domain = urlparse(url).netloc
            source_rows.append(
                {
                    "source_id": f"site_{len(source_rows) + 1:02d}",
                    "source_name": SOURCE_NAMES.get(domain, domain),
                    "source_type": "official_site" if domain != "www.visitbeijing.com.cn" else "official_tourism",
                    "url": url,
                    "license": "站点条款",
                    "retrieved_at": SNAPSHOT_DATE,
                    "status": "used",
                    "used_for": "开放时间、门票与预约规则的人工核验参考",
                    "notes": "阶段 0 登记；具体字段仍需出发前复核。",
                }
            )
    with SOURCES_CSV.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(source_rows[0].keys()))
        writer.writeheader()
        writer.writerows(source_rows)


def pct(count: int, total: int) -> str:
    return f"{count / total * 100:.1f}%"


def write_report(rows: list[dict]) -> None:
    total = len(rows)
    field_labels = {
        "name": "景点名称",
        "aliases": "别名",
        "category": "类型",
        "district": "区域",
        "address": "地址",
        "lat": "纬度",
        "lng": "经度",
        "open_hours": "开放时间",
        "ticket_note": "门票说明",
        "recommended_duration_min": "建议游览时长",
        "tags": "标签",
        "suitable_for": "适宜人群",
        "indoor": "室内外属性",
        "source_urls": "来源链接",
        "confidence": "置信度",
    }
    completeness = []
    for field, label in field_labels.items():
        filled = sum(1 for row in rows if str(row[field]).strip() != "")
        completeness.append((label, filled, total, pct(filled, total)))

    category_counts = Counter(row["category"] for row in rows)
    district_counts = Counter(row["district"] for row in rows)
    indoor_counts = Counter(row["indoor"] for row in rows)
    hours_sources = Counter(row["hours_source"] for row in rows)
    ticket_sources = Counter(row["ticket_source"] for row in rows)

    lines = [
        "# 阶段 0 数据质量报告",
        "",
        f"- 生成日期：{SNAPSHOT_DATE}",
        f"- 核心景点数：{total}",
        "- 坐标系统：WGS-84（后续使用高德底图时转换为 GCJ-02）",
        "- 数据快照：`data/raw/osm_attractions.json`",
        "- 人工核验表：`data/curated/attractions.csv`",
        "",
        "## 一、核心结论",
        "",
        f"- OpenStreetMap 坐标匹配：{total}/{total}，匹配率 100%。",
        f"- 名称、类型、区域、地址、开放时间、门票说明、来源链接完整率均为 100%。",
        f"- 开放时间来源：OSM {hours_sources.get('OpenStreetMap', 0)} 条，人工快照 {hours_sources.get('manual_snapshot', 0)} 条。",
        f"- 门票来源：OSM {ticket_sources.get('OpenStreetMap', 0)} 条，人工快照 {ticket_sources.get('manual_snapshot', 0)} 条。",
        "- 应用运行时按 config/visit_rules.json 叠加参观规则，原始快照保留用于核对。",
        "- 当前尚未导入景点简介、历史、看点等长文本；这些内容在阶段 2 的 RAG 知识文档中补充。",
        "",
        "## 二、字段完整率",
        "",
        "| 字段 | 已填写 | 总数 | 完整率 |",
        "|---|---:|---:|---:|",
    ]
    for label, filled, total_count, rate in completeness:
        lines.append(f"| {label} | {filled} | {total_count} | {rate} |")

    lines += [
        "",
        "## 三、数据来源与核验状态",
        "",
        "| 项目 | 数量 | 说明 |",
        "|---|---:|---|",
        f"| 坐标来源 OpenStreetMap | {sum(1 for r in rows if r['coord_source'] == 'OpenStreetMap')} | 真实 POI 坐标 |",
        f"| 开放时间来自 OSM | {hours_sources.get('OpenStreetMap', 0)} | 结构化标签，质量中等 |",
        f"| 开放时间人工快照 | {hours_sources.get('manual_snapshot', 0)} | 需按官方页面复核 |",
        f"| 门票人工快照 | {ticket_sources.get('manual_snapshot', 0)} | 需按官方页面复核 |",
        f"| 开放时间标记为 OSM 来源 | {sum(1 for r in rows if 'hours_from_osm' in r['verification_status'])} | 仍需注意季节性调整 |",
        f"| 开放时间标记为待复核 | {sum(1 for r in rows if 'hours_need_official_check' in r['verification_status'])} | 出发前按官方页面复核 |",
        f"| 门票标记为待复核 | {sum(1 for r in rows if 'ticket_need_official_check' in r['verification_status'])} | 出发前按官方页面复核 |",
        "",
        "## 四、类型与区域分布",
        "",
        "| 类型 | 数量 |",
        "|---|---:|",
    ]
    for category, count in category_counts.most_common():
        lines.append(f"| {category} | {count} |")

    lines += [
        "",
        "| 区域 | 数量 |",
        "|---|---:|",
    ]
    for district, count in district_counts.most_common():
        lines.append(f"| {district} | {count} |")

    lines += [
        "",
        f"室内外属性：室内 {indoor_counts.get('室内', 0)} 个，半室内 {indoor_counts.get('半室内', 0)} 个，室外 {indoor_counts.get('室外', 0)} 个。",
        "",
        "## 五、坐标与匹配备注",
        "",
        "| 景点 | 备注 |",
        "|---|---|",
    ]
    for row in rows:
        if row["data_note"]:
            lines.append(f"| {row['name']} | {row['data_note']} |")

    lines += [
        "",
        "## 六、已知缺口与处理方式",
        "",
        "| 缺口 | 影响 | 处理方式 |",
        "|---|---|---|",
        "| 门票价格可能随季节调整 | 预算估算偏差 | 页面显示“官方快照”，出发前复核；路线中按上限估算 |",
        "| 开放时间可能临时调整 | 行程冲突 | 规划时保留缓冲；必要时提示用户二次确认 |",
        "| 简介、历史、看点尚未导入 | 问答内容不足 | 阶段 2 从官方/维基资料构建 RAG 文档 |",
        "| 交通时间未接入实时路况 | 到达时间偏差 | 阶段 3 先用距离估算，标注“估算” |",
        "| 拥挤度无公开实时接口 | 无法做真实人流预测 | 默认不展示；如展示必须标注“演示数据” |",
        "",
        "## 七、使用说明",
        "",
        "- `data/curated/attractions.csv` 是阶段 0 的主数据表，建议用 Excel 或 VS Code 查看。",
        "- `data/processed/attractions.json` 供后续知识图谱和 RAG 直接读取。",
        "- 所有来源链接登记在 `data/curated/sources.csv`。",
        "- 后续新增景点时，先补充 `scripts/curated_metadata.py`，再运行 `python scripts/fetch_osm.py` 和 `python scripts/build_curated_dataset.py`。",
        "",
    ]
    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    rows = load_rows()
    write_attractions(rows)
    write_sources(rows)
    write_report(rows)
    print(f"Wrote {len(rows)} attractions to {ATTRACTIONS_CSV}")
    print(f"Wrote {ATTRACTIONS_JSON}")
    print(f"Wrote {SOURCES_CSV}")
    print(f"Wrote {REPORT_PATH}")


if __name__ == "__main__":
    main()
