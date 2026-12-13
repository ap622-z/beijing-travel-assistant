"""Fetch real Beijing attraction POIs from OpenStreetMap via Overpass.

Stage 0 data collection. Results are staged outside the checked source snapshot.
The script only needs the Python standard library.
"""

from __future__ import annotations

import hashlib
import json
import math
import time
import urllib.parse
import urllib.request
from pathlib import Path

OVERPASS_URLS = [
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass-api.de/api/interpreter",
]
USER_AGENT = "BeijingTravelAssistant/0.1 (course project; stage0 data collection)"
ROOT = Path(__file__).resolve().parents[1]
OUT_PATH = ROOT / ".runtime" / "snapshot" / "raw" / "osm_attractions.json"
CACHE_PATH = OUT_PATH.with_name("_osm_candidates_cache.json")
BBOX = (39.40, 115.70, 41.20, 117.60)  # south, west, north, east

# id, canonical name, aliases, category, district, lat hint, lon hint
TARGETS = [
    ("gugong", "故宫博物院", ["故宫博物院", "故宫"], "museum", "东城区", 39.9163, 116.3972),
    ("tiananmen", "天安门广场", ["天安门广场"], "landmark", "东城区", 39.9055, 116.3976),
    ("guobo", "中国国家博物馆", ["中国国家博物馆", "国家博物馆"], "museum", "东城区", 39.9051, 116.4014),
    ("jingshan", "景山公园", ["景山公园"], "park", "西城区", 39.9243, 116.3965),
    ("beihai", "北海公园", ["北海公园"], "park", "西城区", 39.9254, 116.3830),
    ("shichahai", "什刹海", ["什刹海"], "hutong", "西城区", 39.9400, 116.3860),
    ("gongwangfu", "恭王府", ["恭王府"], "historic", "西城区", 39.9366, 116.3833),
    ("nanluoguxiang", "南锣鼓巷", ["南锣鼓巷"], "hutong", "东城区", 39.9370, 116.4030),
    ("tiantan", "天坛公园", ["天坛公园", "天坛"], "historic", "东城区", 39.8822, 116.4066),
    ("yonghegong", "雍和宫", ["雍和宫"], "temple", "东城区", 39.9470, 116.4170),
    ("kongmiao", "孔庙和国子监博物馆", ["孔庙和国子监博物馆", "北京孔庙", "国子监"], "museum", "东城区", 39.9460, 116.4090),
    ("guguanxiangtai", "北京古观象台", ["北京古观象台", "古观象台"], "museum", "东城区", 39.9050, 116.4280),
    ("meishuguan", "中国美术馆", ["中国美术馆"], "museum", "东城区", 39.9250, 116.4090),
    ("wangfujing", "王府井步行街", ["王府井步行街", "王府井大街"], "commercial", "东城区", 39.9150, 116.4110),
    ("qianmen", "前门大街", ["前门大街"], "commercial", "东城区", 39.8960, 116.3980),
    ("dashilan", "大栅栏", ["大栅栏"], "historic", "西城区", 39.8950, 116.3920),
    ("beijingfang", "北京坊", ["北京坊"], "commercial", "西城区", 39.8990, 116.3930),
    ("zhongshan", "中山公园", ["中山公园"], "park", "东城区", 39.9060, 116.3890),
    ("laodong", "劳动人民文化宫", ["劳动人民文化宫", "太庙"], "historic", "东城区", 39.9080, 116.3940),
    ("shoubo", "首都博物馆", ["首都博物馆"], "museum", "西城区", 39.9070, 116.3360),
    ("dongwuyuan", "北京动物园", ["北京动物园"], "zoo", "西城区", 39.9390, 116.3320),
    ("tianwenguan", "北京天文馆", ["北京天文馆"], "museum", "西城区", 39.9360, 116.3350),
    ("luxun", "鲁迅博物馆", ["北京鲁迅博物馆", "鲁迅博物馆"], "museum", "西城区", 39.9230, 116.3560),
    ("fayuansi", "法源寺", ["法源寺"], "temple", "西城区", 39.8830, 116.3640),
    ("baiyunguan", "白云观", ["白云观"], "temple", "西城区", 39.8980, 116.3380),
    ("daguanyuan", "北京大观园", ["北京大观园", "大观园"], "park", "西城区", 39.8700, 116.3560),
    ("yiheyuan", "颐和园", ["颐和园"], "historic", "海淀区", 39.9990, 116.2750),
    ("yuanmingyuan", "圆明园遗址公园", ["圆明园遗址公园", "圆明园"], "historic", "海淀区", 40.0080, 116.2980),
    ("xiangshan", "香山公园", ["香山公园"], "park", "海淀区", 39.9960, 116.1900),
    ("zhiwuyuan", "国家植物园", ["国家植物园", "北京植物园"], "park", "海淀区", 40.0000, 116.2100),
    ("aolinpike", "北京奥林匹克公园", ["北京奥林匹克公园", "奥林匹克公园"], "park", "朝阳区", 40.0000, 116.3900),
    ("niaochao", "国家体育场（鸟巢）", ["国家体育场", "鸟巢"], "landmark", "朝阳区", 39.9930, 116.3960),
    ("shuilifang", "国家游泳中心（水立方）", ["国家游泳中心", "水立方"], "landmark", "朝阳区", 39.9930, 116.3900),
    ("798", "798艺术区", ["798艺术区"], "art", "朝阳区", 39.9840, 116.4950),
    ("sanlitun", "三里屯太古里", ["三里屯太古里", "三里屯"], "commercial", "朝阳区", 39.9360, 116.4550),
    ("chaoyangpark", "朝阳公园", ["朝阳公园"], "park", "朝阳区", 39.9440, 116.4780),
    ("badaling", "八达岭长城", ["八达岭长城"], "great_wall", "延庆区", 40.3570, 116.0100),
    ("mutianyu", "慕田峪长城", ["慕田峪长城"], "great_wall", "怀柔区", 40.4310, 116.5580),
    ("mingtombs", "明十三陵", ["明十三陵", "十三陵"], "mausoleum", "昌平区", 40.2500, 116.2200),
    ("juyongguan", "居庸关长城", ["居庸关长城", "居庸关"], "great_wall", "昌平区", 40.2880, 116.0680),
]


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(dlon / 2) ** 2
    )
    return 2 * radius * math.asin(math.sqrt(a))


def build_regex(targets: list[tuple]) -> str:
    aliases = []
    for _, _, names, *_ in targets:
        aliases.extend(names)
    # Overpass uses POSIX extended regex; escape nothing that is special here.
    return "|".join(sorted(set(aliases), key=len, reverse=True))


def overpass_query(query: str) -> dict:
    data = urllib.parse.urlencode({"data": query}).encode("utf-8")
    last_error: Exception | None = None
    for attempt in range(1, 4):
        for url in OVERPASS_URLS:
            try:
                request = urllib.request.Request(
                    url,
                    data=data,
                    headers={"User-Agent": USER_AGENT},
                )
                with urllib.request.urlopen(request, timeout=150) as response:
                    return json.loads(response.read().decode("utf-8"))
            except Exception as exc:  # noqa: BLE001 - retry across mirrors
                last_error = exc
                print(f"  retry {attempt} via {url}: {exc}")
                time.sleep(attempt * 3)
    raise RuntimeError(f"Overpass query failed: {last_error}")


def element_point(element: dict) -> tuple[float, float] | None:
    if "lat" in element and "lon" in element:
        return float(element["lat"]), float(element["lon"])
    center = element.get("center") or {}
    if "lat" in center and "lon" in center:
        return float(center["lat"]), float(center["lon"])
    return None


def fetch_all() -> dict:
    south, west, north, east = BBOX
    elements: list[dict] = []
    batch_size = 6
    signature = hashlib.sha256(json.dumps([TARGETS, BBOX]).encode()).hexdigest()
    completed = 0
    if CACHE_PATH.exists():
        try:
            cached = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cached = {}
        if cached.get("signature") == signature:
            elements = cached["elements"]
            completed = cached["completed"]
            print(f"Loaded {len(elements)} OSM elements covering {completed} places from {CACHE_PATH}")
    if completed < len(TARGETS):
        CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        for start in range(completed, len(TARGETS), batch_size):
            batch = TARGETS[start : start + batch_size]
            query = f"""
[out:json][timeout:120];
(
  nwr["name"~"{build_regex(batch)}"]({south},{west},{north},{east});
);
out center tags;
"""
            print(f"Querying batch {start // batch_size + 1}: {[item[1] for item in batch]}")
            payload = overpass_query(query)
            batch_elements = payload.get("elements", [])
            elements.extend(batch_elements)
            print(f"  returned {len(batch_elements)} elements")
            if payload.get("remark") or not batch_elements:
                raise RuntimeError("OSM returned an incomplete batch. Rerun to resume.")
            staged = CACHE_PATH.with_suffix(".tmp")
            snapshot = {"signature": signature, "completed": start + len(batch), "elements": elements}
            staged.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
            staged.replace(CACHE_PATH)
            time.sleep(2)

    print(f"OSM returned {len(elements)} candidate elements in total")

    results = {}
    for target_id, name, aliases, category, district, lat_hint, lon_hint in TARGETS:
        candidates = []
        for element in elements:
            tags = element.get("tags", {})
            osm_name = tags.get("name", "")
            if not osm_name:
                continue
            if (tags.get("public_transport") or tags.get("type") in {"public_transport", "route"}
                    or tags.get("highway") in {"bus_stop", "platform"}
                    or tags.get("railway") in {"station", "subway_entrance", "tram_stop"}):
                continue
            if category == "commercial" and tags.get("highway") not in {None, "pedestrian", "footway"}:
                continue
            matched = next((alias for alias in aliases if alias in osm_name), None)
            if not matched:
                continue
            point = element_point(element)
            if not point:
                continue
            distance = haversine_km(lat_hint, lon_hint, point[0], point[1])
            if distance > 8:
                continue
            relevance = 0
            if osm_name == name:
                relevance += 100
            elif osm_name in aliases:
                relevance += 80
            if tags.get("tourism") in {"attraction", "museum", "zoo", "viewpoint"}:
                relevance += 30
            if tags.get("historic"):
                relevance += 20
            if tags.get("leisure") in {"park", "garden", "nature_reserve"}:
                relevance += 20
            if tags.get("amenity") in {"museum", "place_of_worship", "planetarium"}:
                relevance += 20
            if category == "commercial" and tags.get("highway") == "pedestrian":
                relevance += 25
            if tags.get("natural") == "water":
                relevance += 10
            if element.get("type") == "relation":
                relevance += 15
            elif element.get("type") == "way":
                relevance += 10
            noise_words = (
                "门外", "门内", "旗杆", "社区", "邮政", "派出所", "街", "路",
                "店", "小火车", "停车场", "入口", "出口", "售票", "桥",
            )
            if any(word in osm_name for word in noise_words) and osm_name != name:
                relevance -= 25
            candidates.append(
                {
                    "element_type": element.get("type"),
                    "element_id": element.get("id"),
                    "osm_name": osm_name,
                    "lat": point[0],
                    "lon": point[1],
                    "distance_to_hint_km": round(distance, 3),
                    "relevance": relevance,
                    "tags": tags,
                }
            )

        candidates.sort(key=lambda item: (-item["relevance"], item["distance_to_hint_km"]))
        best = candidates[0] if candidates else None
        results[target_id] = {
            "id": target_id,
            "name": name,
            "aliases": aliases,
            "category": category,
            "district": district,
            "lat_hint": lat_hint,
            "lon_hint": lon_hint,
            "matched": best is not None,
            "best": best,
            "candidates": candidates[:5],
        }
        status = "OK" if best else "MISS"
        print(f"{status:4} {name}  {best['osm_name'] if best else '-'}")

    return {
        "source": "OpenStreetMap via Overpass API",
        "source_url": OVERPASS_URLS[0],
        "license": "ODbL 1.0",
        "query_bbox": BBOX,
        "fetched_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "targets": results,
        "raw_elements": elements,
    }


def main() -> None:
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = fetch_all()
    OUT_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    matched = sum(1 for item in payload["targets"].values() if item["matched"])
    print(f"Saved {OUT_PATH}")
    print(f"Matched {matched}/{len(TARGETS)} attractions")


if __name__ == "__main__":
    main()
