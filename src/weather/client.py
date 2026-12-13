"""Open-Meteo weather client with a small on-disk TTL cache.

Open-Meteo is a free public forecast API and needs no API key. The client
keeps a snapshot in ``.runtime/weather.json`` so the page still renders when
the network is unavailable; such snapshots are marked ``stale``. Nothing here
fabricates weather data: if neither the network nor a cached snapshot exists,
``fetch_weather`` raises ``WeatherError``.
"""

from __future__ import annotations

import json
import math
import os
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

import requests

from config import settings

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
REQUEST_TIMEOUT_SECONDS = (2.5, 4.0)
DAILY_FIELDS = (
    "weather_code",
    "temperature_2m_max",
    "temperature_2m_min",
    "precipitation_probability_max",
    "wind_speed_10m_max",
)

WEATHER_CODE_TEXT: dict[int, str] = {
    0: "晴",
    1: "大部晴朗",
    2: "局部多云",
    3: "阴",
    45: "雾",
    48: "雾凇",
    51: "小毛毛雨",
    53: "中毛毛雨",
    55: "大毛毛雨",
    56: "冻毛毛雨",
    57: "强冻毛毛雨",
    61: "小雨",
    63: "中雨",
    65: "大雨",
    66: "冻雨",
    67: "强冻雨",
    71: "小雪",
    73: "中雪",
    75: "大雪",
    77: "米雪",
    80: "小阵雨",
    81: "中阵雨",
    82: "强阵雨",
    85: "小阵雪",
    86: "强阵雪",
    95: "雷暴",
    96: "雷暴伴小冰雹",
    99: "雷暴伴大冰雹",
}

SNOW_CODES = {71, 73, 75, 77, 85, 86}
RAIN_CODES = {51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82}
FOG_CODES = {45, 48}
STORM_CODES = {95, 96, 99}

BAD_CODES = {65, 67, 75, 82, 86, 95, 96, 99}
CAUTION_CODES = {45, 48, 51, 53, 55, 56, 57, 61, 63, 66, 71, 73, 77, 80, 81, 85}

RISK_LABELS = {"unknown": "资料不完整", "good": "适宜出行", "caution": "需注意", "bad": "不建议长时间户外"}


class WeatherError(RuntimeError):
    """Raised when no weather data can be obtained."""


@dataclass(frozen=True)
class WeatherDay:
    day: date
    code: int
    text: str
    temp_max: float | None = None
    temp_min: float | None = None
    precipitation_probability: int | None = None
    wind_speed_max: float | None = None
    risk: str = "good"
    advice: tuple[str, ...] = field(default_factory=tuple)

    @property
    def risk_label(self) -> str:
        return RISK_LABELS.get(self.risk, self.risk)

    @property
    def temperature_text(self) -> str:
        if self.temp_min is None or self.temp_max is None:
            return "—"
        return f"{round(self.temp_min)}~{round(self.temp_max)}°C"

    @property
    def precipitation_text(self) -> str:
        if self.precipitation_probability is None:
            return "—"
        return f"{self.precipitation_probability}%"

    @property
    def wind_text(self) -> str:
        if self.wind_speed_max is None:
            return "—"
        return f"{self.wind_speed_max:.0f} km/h"


@dataclass(frozen=True)
class WeatherReport:
    days: list[WeatherDay]
    fetched_at: datetime
    stale: bool = False
    source: str = "Open-Meteo"

    def for_date(self, target: date) -> WeatherDay | None:
        return next((item for item in self.days if item.day == target), None)


def weather_code_text(code: int) -> str:
    return "天气待确认" if code == -1 else WEATHER_CODE_TEXT.get(int(code), f"天气代码 {code}")


def _as_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if not isinstance(value, bool) and math.isfinite(number) else None


def _pick(values: Any, index: int) -> Any:
    if isinstance(values, list) and 0 <= index < len(values):
        return values[index]
    return None


def assess_risk(
    code: int,
    precipitation_probability: int | None,
    temp_max: float | None,
    temp_min: float | None,
    wind_speed_max: float | None,
) -> str:
    """Classify a day as good / caution / bad for outdoor sightseeing."""
    precip = precipitation_probability or 0
    wind = wind_speed_max or 0.0
    hot = temp_max if temp_max is not None else 20.0
    cold = temp_min if temp_min is not None else 10.0

    if (
        code in BAD_CODES
        or precip >= 70
        or wind >= 40
        or hot >= 37
        or cold <= -12
    ):
        return "bad"
    if (
        code in CAUTION_CODES
        or precip >= 40
        or wind >= 25
        or hot >= 33
        or cold <= -5
    ):
        return "caution"
    if code not in WEATHER_CODE_TEXT or None in (precipitation_probability, temp_min, temp_max, wind_speed_max):
        return "unknown"
    return "good"


def build_advice(
    code: int,
    precipitation_probability: int | None,
    temp_max: float | None,
    temp_min: float | None,
    wind_speed_max: float | None,
) -> tuple[str, ...]:
    """Turn the forecast into short, actionable sightseeing advice."""
    advice: list[str] = []
    precip = precipitation_probability or 0
    wind = wind_speed_max or 0.0

    if code in STORM_CODES:
        advice.append("有雷暴天气，避免前往开阔地带与登高类景点，优先室内行程。")
    elif code in SNOW_CODES:
        advice.append("有降雪，路面可能湿滑，建议减少户外步行并优先室内景点。")
    elif code in RAIN_CODES or precip >= 40:
        advice.append("有降水可能，请携带雨具，优先安排室内或半室内景点。")
    if code in FOG_CODES:
        advice.append("有雾，能见度较低，交通与登高活动需谨慎。")
    if temp_max is not None and temp_max >= 33:
        advice.append("气温偏高，避开正午户外，注意补水与防晒。")
    if temp_min is not None and temp_min <= -5:
        advice.append("气温较低，注意保暖，减少长时间户外停留。")
    if wind >= 25:
        advice.append("风力较大，长城、公园等开阔地带注意防风。")
    if not advice:
        if code not in WEATHER_CODE_TEXT or None in (precipitation_probability, temp_min, temp_max, wind_speed_max):
            advice.append("部分预报数据缺失，出行前请复核天气。")
        else:
            advice.append("天气条件总体适宜出行，可按计划游览。")
    return tuple(advice)


def _build_day(index: int, daily: dict[str, Any]) -> WeatherDay | None:
    raw_day = _pick(daily.get("time"), index)
    if not raw_day:
        return None
    try:
        day_value = date.fromisoformat(str(raw_day))
    except ValueError:
        return None

    raw_code = _as_float(_pick(daily.get("weather_code"), index))
    code = int(raw_code) if raw_code in WEATHER_CODE_TEXT else -1
    temp_max = _as_float(_pick(daily.get("temperature_2m_max"), index))
    temp_min = _as_float(_pick(daily.get("temperature_2m_min"), index))
    if temp_min is not None and temp_max is not None and temp_min > temp_max:
        temp_min = temp_max = None
    probability = _as_float(_pick(daily.get("precipitation_probability_max"), index))
    precipitation = round(probability) if probability is not None and 0 <= probability <= 100 else None
    wind = _as_float(_pick(daily.get("wind_speed_10m_max"), index))
    if wind is not None and wind < 0:
        wind = None
    if code < 0 and all(x is None for x in (temp_max, temp_min, precipitation, wind)):
        return None
    return WeatherDay(
        day=day_value,
        code=code,
        text=weather_code_text(code),
        temp_max=temp_max,
        temp_min=temp_min,
        precipitation_probability=precipitation,
        wind_speed_max=wind,
        risk=assess_risk(code, precipitation, temp_max, temp_min, wind),
        advice=build_advice(code, precipitation, temp_max, temp_min, wind),
    )


def _build_report(payload: dict[str, Any], fetched_at: datetime, stale: bool) -> WeatherReport:
    daily = payload.get("daily")
    if not isinstance(daily, dict) or not isinstance(daily.get("time"), list):
        raise WeatherError("天气接口返回格式异常。")
    by_date = {}
    for index in range(len(daily["time"])):
        item = _build_day(index, daily)
        if item:
            by_date.setdefault(item.day, item)
    days = [by_date[key] for key in sorted(by_date)]
    if not days:
        raise WeatherError("天气接口未返回可用的逐日预报。")
    return WeatherReport(days=days, fetched_at=fetched_at, stale=stale)


def _read_cache(cache_path: Path, now: datetime) -> tuple[datetime, dict[str, Any], int] | None:
    try:
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
        fetched = datetime.fromtimestamp(float(cached["fetched_at"]), settings.BEIJING_TZ).replace(tzinfo=None)
        payload = cached["payload"]
        days = int(cached.get("days", 7))
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return None
    if not isinstance(payload, dict) or fetched > now:
        return None
    return fetched, payload, days


def _write_cache(cache_path: Path, fetched_at: datetime, payload: dict[str, Any], days: int) -> None:
    timestamp = fetched_at.replace(tzinfo=settings.BEIJING_TZ).timestamp()
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache_path.parent) as temp:
        staged = Path(temp) / "weather.json"
        data = {"fetched_at": timestamp, "days": days, "payload": payload}
        staged.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        os.replace(staged, cache_path)


def _request_payload(session: Any, lat: float, lon: float, days: int) -> dict[str, Any]:
    params = {
        "latitude": lat,
        "longitude": lon,
        "daily": ",".join(DAILY_FIELDS),
        "timezone": settings.WEATHER_TIMEZONE,
        "forecast_days": max(1, min(int(days), 16)),
    }
    response = session.get(OPEN_METEO_URL, params=params, timeout=REQUEST_TIMEOUT_SECONDS)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise WeatherError("天气接口返回格式异常。")
    return payload


def fetch_weather(
    days: int = 7,
    *,
    cache_path: Path | None = None,
    ttl_minutes: int | None = None,
    session: Any | None = None,
    now: datetime | None = None,
    force: bool = False,
    cache_only: bool = False,
) -> WeatherReport:
    """Fetch the daily forecast, using a TTL cache and stale fallback.

    Args:
        days: Number of forecast days to request (1-16).
        cache_path: Override for the JSON cache location.
        ttl_minutes: Cache lifetime; defaults to ``settings.WEATHER_CACHE_TTL_MINUTES``.
        session: Injected object with a ``get`` method (for tests).
        now: Injected clock (for tests).
        force: Ignore a fresh cache and always call the API.
        cache_only: Never make a network request (local question mode).
    """
    days = max(1, min(int(days), 16))
    default_cache = cache_path is None
    cache_path = Path(cache_path or settings.RUNTIME_DIR / "weather.json")
    ttl = settings.WEATHER_CACHE_TTL_MINUTES if ttl_minutes is None else int(ttl_minutes)
    now = now or settings.beijing_now()
    if now.tzinfo is not None:
        now = now.astimezone(settings.BEIJING_TZ).replace(tzinfo=None)
    cached = _read_cache(cache_path, now)
    if default_cache and not cached:
        cached = _read_cache(settings.WEATHER_CACHE_JSON, now)

    if cached is not None and not force:
        fetched_at, payload, cached_days = cached
        age_minutes = (now - fetched_at).total_seconds() / 60.0
        if age_minutes < ttl and fetched_at.date() == now.date() and days <= cached_days:
            try:
                return _build_report(payload, fetched_at, stale=False)
            except WeatherError:
                pass

    client = session or requests
    if cache_only:
        if not cached:
            raise WeatherError("本地还没有可用的天气预报。")
        return _build_report(cached[1], cached[0], stale=True)

    try:
        payload = _request_payload(client, settings.WEATHER_LAT, settings.WEATHER_LON, days)
        report = _build_report(payload, now, stale=False)
    except (requests.RequestException, WeatherError, ValueError, KeyError) as exc:
        if cached is not None:
            fetched_at, payload, _ = cached
            try:
                report = _build_report(payload, fetched_at, stale=True)
                if any(day.day >= now.date() for day in report.days):
                    return report
            except WeatherError:
                pass
        raise WeatherError("暂时无法获取北京天气预报。") from exc

    try:
        _write_cache(cache_path, now, payload, days)
    except (OSError, ValueError, TypeError):
        # A read-only cache directory must not break the page.
        pass
    return report


def day_for(report: WeatherReport | None, target: date) -> WeatherDay | None:
    if report is None:
        return None
    return report.for_date(target)