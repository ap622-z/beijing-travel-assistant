"""Streamlit entrypoint for the Beijing travel assistant."""

import streamlit as st

from src.ui.theme import inject_theme, masthead

st.set_page_config(
    page_title="漫游北京 · 北京智能旅游助手",
    layout="wide",
    initial_sidebar_state="collapsed",
    page_icon="🏯",
)

inject_theme()
page = masthead()

# Graph and language-model dependencies are unnecessary on the landing page.
if page == "总览":
    from src.ui.views.home import render_home_page

    render_home_page()
elif page == "知识图谱":
    from src.ui.views.graph import render_graph_page

    render_graph_page()
elif page == "路线规划":
    from src.ui.views.planner import render_planner_page

    render_planner_page()
elif page == "智能问答":
    from src.ui.views.qa import render_qa_page

    render_qa_page()
