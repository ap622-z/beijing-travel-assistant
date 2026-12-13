"""Public map links for individual legs. No network calls or GPS permissions."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlencode

from src.planner.route_planner import RoutePlan
from src.planner.timing import Point, transfer_estimates


@dataclass(frozen=True)
class Directions:
    label: str
    description: str
    url: str


def _endpoint(name: str, point: Point) -> tuple[str, str]:
    if point.name:
        name += " · " + point.name
    if (not point.name or point.use == "meet") and not name.endswith("附近"):
        name += "附近"
    return name, f"latlng:{point.lat:.6f},{point.lng:.6f}|name:{name}"


def route_directions(plan: RoutePlan) -> dict[int, Directions]:
    """Associate each travel row with the actual origin/exit and destination gate.

    When lunch precedes the next attraction, travel to its entrance is already
    recorded on the lunch row. A meal itself never supplies a fictitious POI.
    """
    previous = _endpoint(plan.start_name, Point(plan.start_lat, plan.start_lng))
    result = {}
    for i, stop in enumerate(plan.stops):
        if stop.travel_minutes:
            if stop.is_return:
                place = stop.attraction
                destination = _endpoint(place["address"], Point(place["lat"], place["lng"]))
            else:
                next_stop = plan.stops[i+1] if stop.is_meal and i+1 < len(plan.stops) else stop
                if not next_stop.entry:
                    continue
                destination = _endpoint(next_stop.name, next_stop.entry)
            walk, ride = transfer_estimates(stop.distance_km)
            # Favor a short walk when the alternatives are within one timing
            # interval, particularly in the pedestrian areas of the old city.
            mode = "walking" if walk <= ride + 5 else "transit"
            label = "查步行" if mode == "walking" else "查公交"
            # Baidu's web URI uses latitude first. Always pass the snapshot's
            # actual coordinate system and both endpoints; never infer GPS.
            params = {
                "origin": previous[1], "destination": destination[1], "mode": mode,
                "region": "北京", "coord_type": "wgs84", "output": "html", "src": "webapp.local.BeijingTrip",
            }
            result[stop.order] = Directions(
                label, f"{previous[0]} → {destination[0]}", "https://api.map.baidu.com/direction?" + urlencode(params),
            )
        if not (stop.is_meal or stop.is_return) and stop.exit:
            previous = _endpoint(stop.name, stop.exit)
    return result
