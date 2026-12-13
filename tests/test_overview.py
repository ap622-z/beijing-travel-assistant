"""Tests for overview metrics and the demo flow constants."""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.ui.overview import DEMO_STEPS, summary_metrics
from src.weather.client import WeatherDay

TODAY = date(2026, 12, 7)


def _weather_day() -> WeatherDay:
    return WeatherDay(
        day=TODAY,
        code=75,
        text="大雪",
        temp_max=-1.0,
        temp_min=-5.0,
        precipitation_probability=90,
        wind_speed_max=22.0,
        risk="bad",
        advice=("有降雪，路面可能湿滑。",),
    )


def test_summary_metrics_with_weather():
    metrics = summary_metrics(
        attractions=[{}, {}],
        kg_stats={"nodes": 156, "edges": 516},
        doc_count=115,
        weather_day=_weather_day(),
    )
    assert [item["label"] for item in metrics] == [
        "核心景点",
        "图谱实体",
        "图谱关系",
        "知识文档",
        "今日天气",
    ]
    assert [item["value"] for item in metrics] == [
        "2 个",
        "156 个",
        "516 条",
        "115 条",
        "大雪",
    ]
    assert "不建议长时间户外" in metrics[-1]["help"]
    assert "-5~-1°C" in metrics[-1]["help"]


def test_summary_metrics_without_weather():
    metrics = summary_metrics([], {}, 0, weather_day=None)
    assert metrics[0]["value"] == "0 个"
    assert metrics[-1]["value"] == "暂不可用"
    assert "天气接口" in metrics[-1]["help"]


def test_demo_steps_cover_main_flow():
    assert len(DEMO_STEPS) == 5
    joined = " ".join(DEMO_STEPS)
    for keyword in ("知识图谱", "智能问答", "路线规划", "导出"):
        assert keyword in joined