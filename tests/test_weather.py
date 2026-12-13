"""Tests for the Open-Meteo client, cache and weather advice."""

from __future__ import annotations

import json
import sys
from datetime import date, datetime
from pathlib import Path

import pytest
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.weather.client import (
    WeatherError,
    assess_risk,
    build_advice,
    fetch_weather,
    weather_code_text,
)

NOW = datetime(2026, 12, 7, 9, 0)


def _payload() -> dict:
    return {
        "daily": {
            "time": ["2026-12-07", "2026-12-08", "2026-12-09"],
            "weather_code": [0, 61, 95],
            "temperature_2m_max": [8.0, 6.0, 5.0],
            "temperature_2m_min": [-2.0, -3.0, -4.0],
            "precipitation_probability_max": [5, 65, 90],
            "wind_speed_10m_max": [10.0, 18.0, 45.0],
        }
    }


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, payload=None, error: Exception | None = None):
        self.payload = payload if payload is not None else _payload()
        self.error = error
        self.calls = 0

    def get(self, url, params=None, timeout=None):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return FakeResponse(self.payload)


def test_weather_code_text():
    assert weather_code_text(0) == "晴"
    assert weather_code_text(61) == "小雨"
    assert weather_code_text(95) == "雷暴"
    assert "999" in weather_code_text(999)


def test_risk_levels():
    assert assess_risk(0, 5, 8, -2, 10) == "good"
    assert assess_risk(61, 50, 6, -3, 18) == "caution"
    assert assess_risk(95, 90, 5, -4, 45) == "bad"
    assert assess_risk(0, 80, 8, -2, 10) == "bad"
    assert assess_risk(0, 0, 34, 25, 5) == "caution"


def test_build_advice_mentions_rain_and_storm():
    rain = " ".join(build_advice(61, 60, 6, -3, 15))
    assert "雨具" in rain
    storm = " ".join(build_advice(95, 90, 5, -4, 45))
    assert "雷暴" in storm
    calm = " ".join(build_advice(0, 5, 20, 10, 5))
    assert "适宜" in calm


def test_fetch_weather_uses_api_and_writes_cache(tmp_path):
    cache = tmp_path / "weather.json"
    session = FakeSession()
    report = fetch_weather(cache_path=cache, session=session, now=NOW)

    assert session.calls == 1
    assert cache.exists()
    assert not report.stale
    assert [day.day for day in report.days][0] == date(2026, 12, 7)
    assert report.days[0].text == "晴"
    assert report.days[1].risk == "caution"
    assert report.days[2].risk == "bad"
    assert report.for_date(date(2026, 12, 8)).text == "小雨"


def test_fresh_cache_skips_network(tmp_path):
    cache = tmp_path / "weather.json"
    fetch_weather(cache_path=cache, session=FakeSession(), now=NOW, ttl_minutes=30)

    offline = FakeSession(error=requests.ConnectionError("offline"))
    report = fetch_weather(
        cache_path=cache,
        session=offline,
        now=datetime(2026, 12, 7, 9, 10),
        ttl_minutes=30,
    )
    assert offline.calls == 0
    assert not report.stale
    assert report.fetched_at == NOW


def test_expired_cache_falls_back_to_stale_snapshot(tmp_path):
    cache = tmp_path / "weather.json"
    fetch_weather(cache_path=cache, session=FakeSession(), now=NOW, ttl_minutes=30)

    offline = FakeSession(error=requests.ConnectionError("offline"))
    report = fetch_weather(
        cache_path=cache,
        session=offline,
        now=datetime(2026, 12, 7, 12, 0),
        ttl_minutes=30,
    )
    assert offline.calls == 1
    assert report.stale
    assert report.fetched_at == NOW
    assert report.days


def test_force_ignores_fresh_cache(tmp_path):
    cache = tmp_path / "weather.json"
    fetch_weather(cache_path=cache, session=FakeSession(), now=NOW)
    session = FakeSession()
    fetch_weather(cache_path=cache, session=session, now=NOW, force=True)
    assert session.calls == 1


def test_network_failure_without_cache_raises(tmp_path):
    session = FakeSession(error=requests.ConnectionError("offline"))
    with pytest.raises(WeatherError):
        fetch_weather(cache_path=tmp_path / "missing.json", session=session, now=NOW)


def test_malformed_payload_raises(tmp_path):
    session = FakeSession(payload={"daily": {}})
    with pytest.raises(WeatherError):
        fetch_weather(cache_path=tmp_path / "weather.json", session=session, now=NOW)


def test_corrupt_cache_is_ignored(tmp_path):
    cache = tmp_path / "weather.json"
    cache.write_text("not-json", encoding="utf-8")
    report = fetch_weather(cache_path=cache, session=FakeSession(), now=NOW)
    assert report.days
    assert not report.stale

@pytest.mark.parametrize("code", [None, "missing", float("nan"), 999, 1.5])
def test_unknown_forecast_is_not_silently_sunny(tmp_path, code):
    payload = _payload()
    payload["daily"]["weather_code"][0] = code
    day = fetch_weather(cache_path=tmp_path / "w.json", session=FakeSession(payload), now=NOW).days[0]
    assert "晴" not in day.text and day.risk == "unknown"
    assert not any("适宜" in item for item in day.advice)


def test_bad_measurements_do_not_leak_into_weather_and_exports(tmp_path):
    payload = _payload()
    payload["daily"]["temperature_2m_min"][0] = float("-inf")
    payload["daily"]["precipitation_probability_max"][0] = 120
    payload["daily"]["wind_speed_10m_max"][0] = -1
    day = fetch_weather(cache_path=tmp_path / "w.json", session=FakeSession(payload), now=NOW).days[0]
    assert day.temperature_text == day.precipitation_text == day.wind_text == "—"
    assert day.risk == "unknown"


@pytest.mark.parametrize("daily", [1, ["invalid"], {"time": 1}, {"time": ["2026-12-07"]}])
def test_malformed_weather_handles_stale_cache(tmp_path, daily):
    path = tmp_path / "weather.json"
    fetch_weather(cache_path=path, session=FakeSession(), now=NOW)
    saved = path.read_bytes()
    report = fetch_weather(cache_path=path, session=FakeSession({"daily": daily}), now=NOW, force=True)
    assert report.stale and report.days[0].day == NOW.date()
    assert path.read_bytes() == saved


def test_future_or_invalid_cache_cannot_be_used_as_fallback(tmp_path):
    path = tmp_path / "weather.json"
    for timestamp in [1e40, datetime(2030, 1, 1).timestamp()]:
        path.write_text(json.dumps({"fetched_at": timestamp, "payload": _payload()}), encoding="utf-8")
        with pytest.raises(WeatherError) as exc:
            fetch_weather(cache_path=path, session=FakeSession(error=requests.Timeout("sensitive-info")), now=NOW)
        assert "sensitive-info" not in str(exc.value)


def test_shorter_cached_request_or_beijing_midnight_refreshes(tmp_path):
    path = tmp_path / "weather.json"
    fetch_weather(days=1, cache_path=path, session=FakeSession(), now=NOW)
    session = FakeSession()
    fetch_weather(cache_path=path, session=session, now=NOW)
    assert session.calls == 1
    fetch_weather(cache_path=path, session=FakeSession(), now=datetime(2026, 12, 7, 23, 55), force=True)
    fetch_weather(cache_path=path, session=session, now=datetime(2026, 12, 8, 0, 5))
    assert session.calls == 2
