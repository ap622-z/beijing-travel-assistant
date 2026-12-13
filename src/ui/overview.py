"""Pure helpers for the overview page metrics and demo script."""

from __future__ import annotations

from src.weather.client import WeatherDay

DEMO_STEPS: tuple[str, ...] = (
    "在“知识图谱”页筛选区域或类型，查看景点详情、邻近关系与推荐组合。",
    "在“智能问答”页提问，例如“故宫周一开放吗？门票多少钱？”，并展开参考资料。",
    "在“路线规划”页设置日期、预算与兴趣，生成带时间轴和地图的一日游路线。",
    "查看出行天气；勾选临时关闭或不想去的景点，点击“按天气与排除项重新规划”。",
    "在“导出行程”中下载 Markdown 或 CSV，完成演示闭环。",
)


def summary_metrics(
    attractions: list[dict],
    kg_stats: dict,
    doc_count: int,
    weather_day: WeatherDay | None = None,
) -> list[dict]:
    """Build the metric cards shown on the overview page."""
    nodes = int(kg_stats.get("nodes") or 0)
    edges = int(kg_stats.get("edges") or 0)

    if weather_day is None:
        weather_value = "暂不可用"
        weather_help = "天气接口暂不可用，可稍后重试或直接生成路线。"
    else:
        weather_value = weather_day.text
        weather_help = (
            f"{weather_day.temperature_text} · 降水概率 {weather_day.precipitation_text}"
            f" · {weather_day.risk_label}"
        )

    return [
        {
            "label": "核心景点",
            "value": f"{len(attractions)} 个",
            "help": "人工核验的北京核心景点，坐标来自 OpenStreetMap。",
        },
        {
            "label": "图谱实体",
            "value": f"{nodes} 个",
            "help": "景点、区域、类型、标签、适宜人群与室内外共 6 类节点。",
        },
        {
            "label": "图谱关系",
            "value": f"{edges} 条",
            "help": "位于、类型、标签、适宜人群、室内外、邻近与推荐组合。",
        },
        {
            "label": "知识文档",
            "value": f"{doc_count} 条",
            "help": "供 BM25 + 向量混合检索与问答引用。",
        },
        {
            "label": "今日天气",
            "value": weather_value,
            "help": weather_help,
        },
    ]