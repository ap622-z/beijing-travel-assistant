"""Cross-page actions keep widget state separate from the saved itinerary."""

from __future__ import annotations

from datetime import date

import streamlit as st

PICK_LIMIT = 5


def navigate(page: str, **params) -> None:
    st.session_state.update(nav_page=page, **params)


def show_place(place_id: str) -> None:
    navigate("知识图谱", graph_focus=place_id, kg_view_mode="景点局部图")


def start_here(place_id: str, visit_day: str = "") -> None:
    navigate("路线规划", selected_first=place_id, selected_day=visit_day)


def toggle_pick(place_id: str) -> None:
    selected = list(st.session_state.get("place_picks", ()))
    if place_id in selected:
        selected.remove(place_id)
    elif len(selected) < PICK_LIMIT:
        selected.append(place_id)
    st.session_state.place_picks = tuple(selected)


def ask_about(place_id: str, visit_day: date | None = None) -> None:
    # Prefill the context only. Opening another page never sends an API request.
    navigate("智能问答", qa_focus=place_id, qa_focus_day=visit_day)


def plan_together(places: tuple[str, ...], visit_day: str = "", via: str = "") -> None:
    """Take a selection to an editable preview without replacing the saved trip."""
    navigate("路线规划", route_picks=places, route_picks_day=visit_day, route_picks_via=via, route_edit=True)
