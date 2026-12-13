# /// script
# requires-python = ">=3.11"
# dependencies = ["osmium==4.4.0", "shapely==2.2.0"]
# ///
"""Build the Beijing orientation layer from a Geofabrik .osm.pbf extract.

Run with uv run scripts/build_local_map.py path/to/beijing-latest.osm.pbf.
Coordinates use hundred-thousandths of a degree relative to 115°E, 39°N.
This optional build step is independent of the app and the attraction database.
"""

from __future__ import annotations

import argparse
import gzip
import json
from collections import defaultdict
from hashlib import sha256
from pathlib import Path

import osmium
import shapely as sh

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "static" / "beijing-map.json.gz"
CITY = (116.13, 39.76, 116.64, 40.085)
CENTRE = (116.265, 39.835, 116.505, 39.995)
LOCAL = (116.304, 39.86, 116.475, 39.965)
REGION = (115.52, 39.45, 117.35, 40.74)
ROAD = {
    "motorway": "express", "trunk": "express", "primary": "main", "secondary": "street",
    "tertiary": "street", "residential": "lane", "pedestrian": "lane", "unclassified": "lane",
}
LIMITS = {"express": REGION, "main": REGION, "street": CITY, "lane": LOCAL, "river": REGION}
ZOOM = {"express": 7, "main": 10, "street": 12, "lane": 14, "river": 7}


def inside(coords, box):
    x, y = coords
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


def pack(coords):
    """Encode a line or ring as a first point followed by integer deltas."""
    prev_x, prev_y = 11500000, 3900000
    points = []
    for lon, lat in coords:
        x, y = round(lon * 100000), round(lat * 100000)
        if not points or (x, y) != (prev_x, prev_y):
            points.extend((x - prev_x, y - prev_y))
            prev_x, prev_y = x, y
    return points


def area_type(tags):
    if tags.get("natural") == "water" or tags.get("waterway") == "riverbank":
        return "water"
    if tags.get("leisure") in ("park", "garden", "nature_reserve") or tags.get("tourism") == "zoo":
        return "park"
    if tags.get("landuse") == "forest" or tags.get("natural") == "wood":
        return "woods"
    return ""


def polygons(area, output):
    kind = area_type(area.tags)
    if not kind:
        return
    for ring in area.outer_rings():
        coords = [(node.lon, node.lat) for node in ring if node.location.valid()]
        if len(coords) < 4 or not inside(coords[0], REGION):
            continue
        central = inside(coords[0], CENTRE)
        urban = inside(coords[0], CITY)
        polygon = sh.Polygon(coords)
        size = polygon.area * 9_500_000_000
        minimum = 2200 if central else 12000 if urban else 130000
        if size < minimum or (kind == "woods" and size < 70000):
            continue
        tolerance = 0.000049 if central else 0.00014 if urban else 0.00055
        reduced = polygon.simplify(tolerance)
        if reduced.is_empty or reduced.geom_type != "Polygon":
            continue
        rings = [pack(reduced.exterior.coords[:-1])]
        for hole in area.inner_rings(ring):
            outline = [(node.lon, node.lat) for node in hole if node.location.valid()]
            if len(outline) >= 4 and sh.Polygon(outline).area * 9_500_000_000 > minimum:
                rings.append(pack(sh.LineString(outline).simplify(tolerance).coords))
        zoom = 7 if size > 650000 else 10 if size > 70000 else 12 if size > 13000 else 14
        name = area.tags.get("name:zh", area.tags.get("name", ""))
        label = name if 2 <= len(name) <= 9 and size > 65000 and kind != "woods" else ""
        output[kind].append([zoom, rings, label])


def record_line(way, groups):
    kind = ROAD.get(way.tags.get("highway"))
    if way.tags.get("waterway") in ("river", "canal"):
        kind = "river"
    if not kind or len(way.nodes) < 2 or not way.nodes[0].location.valid():
        return
    start = way.nodes[0].lon, way.nodes[0].lat
    if not inside(start, LIMITS[kind]):
        return
    name = way.tags.get("name:zh", way.tags.get("name", ""))
    if kind == "lane" and not name:
        return
    coords = [(n.lon, n.lat) for n in way.nodes if n.location.valid()]
    if len(coords) > 1:
        groups[(kind, name)].append(coords)


def collect_lines(groups, output):
    for (kind, name), lines in groups.items():
        # Merge short OSM ways back into the continuous streets visible to visitors.
        merged = sh.line_merge(sh.MultiLineString(lines))
        parts = list(merged.geoms) if merged.geom_type == "MultiLineString" else [merged]
        for line in sorted(parts, key=lambda element: -element.length):
            if line.is_empty:
                continue
            start = line.coords[0]
            central = inside(start, CENTRE)
            urban = inside(start, CITY)
            length = line.length * 97000
            if length < (45 if central else 100 if urban else 450):
                continue
            reduced = line.simplify(0.000052 if central else 0.00017 if urban else 0.00068)
            zoom = ZOOM[kind]
            if not urban and kind == "main":
                zoom = 9
            if kind == "street" and length < 450:
                zoom = 13
            label = name if length >= 630 and 2 <= len(name) <= 10 and kind != "lane" else ""
            output[kind].append([zoom, pack(reduced.coords), label])


def build(path: Path, output: Path):
    layers = defaultdict(list)
    groups = defaultdict(list)
    cities = []
    fp = osmium.FileProcessor(str(path)).with_locations().with_areas()
    fp.with_filter(osmium.filter.KeyFilter("natural", "waterway", "highway", "leisure", "landuse", "place", "tourism"))
    for obj in fp:
        if obj.is_way():
            record_line(obj, groups)
        elif obj.is_area():
            polygons(obj, layers)
        elif obj.is_node() and obj.tags.get("place") == "city":
            name = obj.tags.get("name", "")
            if name.endswith("区"):
                cities.append([name, *pack([(obj.location.lon, obj.location.lat)])])
    collect_lines(groups, layers)
    with osmium.io.Reader(str(path)) as source:
        timestamp = source.header().get("osmosis_replication_timestamp")
    info = {
        "credit": "© OpenStreetMap contributors · https://www.openstreetmap.org/copyright",
        "licence": "ODbL 1.0 · https://opendatacommons.org/licenses/odbl/1-0/",
        "source": "https://download.geofabrik.de/asia/china/beijing.html",
        "snapshot": timestamp,
        "sha256": sha256(path.read_bytes()).hexdigest(),
    }
    data = {"meta": info, "districts": cities, "layers": layers}
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    compressed = gzip.compress(raw, compresslevel=9, mtime=0)
    output.write_bytes(compressed)
    print(f"{timestamp}  {len(cities)} districts, {len(compressed)/1024:.0f} KB")
    print({k: len(v) for k, v in layers.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("extract", type=Path)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    build(args.extract, args.output)
