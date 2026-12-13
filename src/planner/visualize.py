"""Route map rendering for the planner page."""

from __future__ import annotations

import math

import plotly.graph_objects as go

from config import settings
from src.planner.route_planner import RoutePlan, clock

THEME = settings.WATER_INK_THEME


def build_route_figure(plan: RoutePlan) -> go.Figure:
    figure = go.Figure()
    if not plan.stops:
        figure.update_layout(
            paper_bgcolor=THEME["paper"],
            plot_bgcolor=THEME["paper"],
            height=420,
            annotations=[
                dict(
                    text="当前条件下没有可安排的景点",
                    x=0.5,
                    y=0.5,
                    xref="paper",
                    yref="paper",
                    showarrow=False,
                    font=dict(family="Microsoft YaHei", size=14, color=THEME["ink_muted"]),
                )
            ],
            xaxis=dict(visible=False),
            yaxis=dict(visible=False),
        )
        return figure

    points = [
        {
            "name": plan.start_name,
            "lat": float(plan.start_lat),
            "lng": float(plan.start_lng),
            "kind": "start",
        }
    ]
    for stop in plan.stops:
        points.append(
            {
                "name": stop.name,
                "lat": float(stop.attraction.get("lat", 0)),
                "lng": float(stop.attraction.get("lng", 0)),
                "kind": stop.kind,
                "order": stop.order,
                "time": f"{clock(stop.arrival)}-{clock(stop.departure)}",
                "ticket": stop.ticket,
                "visit": stop.visit_minutes,
                "category": stop.attraction.get("category", ""),
                "district": stop.attraction.get("district", ""),
            }
        )

    mean_lat = sum(point["lat"] for point in points) / len(points)
    cos_lat = math.cos(math.radians(mean_lat))
    xs = [point["lng"] * cos_lat for point in points]
    ys = [point["lat"] for point in points]

    figure.add_trace(
        go.Scatter(
            x=xs,
            y=ys,
            mode="lines",
            line=dict(color=THEME["mountain"], width=2, dash="dot"),
            hoverinfo="skip",
            showlegend=False,
        )
    )

    start = points[0]
    figure.add_trace(
        go.Scatter(
            x=[xs[0]],
            y=[ys[0]],
            mode="markers+text",
            text=["起点"],
            textposition="bottom center",
            textfont=dict(size=10, color=THEME["gold"], family="Microsoft YaHei"),
            marker=dict(
                size=15,
                symbol="diamond",
                color=THEME["gold"],
                line=dict(color=THEME["paper"], width=2),
            ),
            hovertemplate=f"<b>{start['name']}</b><br>出发地<extra></extra>",
            showlegend=False,
        )
    )

    attractions = [point for point in points if point["kind"] == "attraction"]
    if attractions:
        figure.add_trace(
            go.Scatter(
                x=[point["lng"] * cos_lat for point in attractions],
                y=[point["lat"] for point in attractions],
                mode="markers+text",
                text=[str(point["order"]) for point in attractions],
                textposition="middle center",
                textfont=dict(size=11, color=THEME["paper"], family="Microsoft YaHei"),
                marker=dict(
                    size=26,
                    color=THEME["seal_red"],
                    line=dict(color=THEME["paper"], width=2),
                ),
                customdata=[
                    [
                        point["name"],
                        point["time"],
                        point["ticket"],
                        point["visit"],
                        point["category"],
                        point["district"],
                    ]
                    for point in attractions
                ],
                hovertemplate=(
                    "<b>%{customdata[0]}</b><br>"
                    "时间：%{customdata[1]}<br>"
                    "游览：%{customdata[3]} 分钟<br>"
                    "门票：%{customdata[2]} 元<br>"
                    "类型：%{customdata[4]} · %{customdata[5]}<extra></extra>"
                ),
                showlegend=False,
            )
        )

    meals = [point for point in points if point["kind"] == "meal"]
    if meals:
        figure.add_trace(
            go.Scatter(
                x=[point["lng"] * cos_lat for point in meals],
                y=[point["lat"] for point in meals],
                mode="markers",
                textfont=dict(size=10, color=THEME["paper"], family="Microsoft YaHei"),
                marker=dict(
                    size=34,
                    symbol="circle-open",
                    color=THEME["gold"],
                    line=dict(width=2),
                ),
                customdata=[[point["name"], point["time"]] for point in meals],
                hovertemplate="<b>%{customdata[0]}</b><br>%{customdata[1]}<extra></extra>",
                showlegend=False,
            )
        )

    xs_all = xs
    ys_all = ys
    x_pad = (max(xs_all) - min(xs_all)) * 0.18 + 0.004
    y_pad = (max(ys_all) - min(ys_all)) * 0.18 + 0.003

    figure.update_layout(
        paper_bgcolor=THEME["paper"],
        plot_bgcolor=THEME["paper"],
        height=520,
        margin=dict(l=10, r=10, t=16, b=10),
        font=dict(family="Microsoft YaHei", color=THEME["ink"], size=11),
        hoverlabel=dict(
            bgcolor=THEME["paper"],
            bordercolor="rgba(28, 28, 26, 0.16)",
            font=dict(family="Microsoft YaHei", size=12, color=THEME["ink"]),
        ),
        hovermode="closest",
        dragmode="pan",
        showlegend=False,
        xaxis=dict(
            visible=False,
            range=[min(xs_all) - x_pad, max(xs_all) + x_pad],
        ),
        yaxis=dict(
            visible=False,
            range=[min(ys_all) - y_pad, max(ys_all) + y_pad],
            scaleanchor="x",
            scaleratio=1,
        ),
    )
    return figure