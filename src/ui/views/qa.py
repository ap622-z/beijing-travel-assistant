"""Travel questions that can refer to a selected place or the saved itinerary."""

from __future__ import annotations

import re
from datetime import date
from html import escape
from time import monotonic

import streamlit as st

from config import settings
from src.planner.route_planner import RoutePlan, clock, format_minutes
from src.rag.conversation import Conversation
from src.rag.day_trip import DayAdvice
from src.rag.qa import FALLBACK, OFFLINE, ONLINE, QAEngine, offline_answer, passage
from src.rag.selection import CALENDAR, OUTSIDE, ROUTE, WEEKDAY, normalize
from src.ui.forecast import forecast_reply
from src.weather.questions import ASK, TRIP
from src.ui.navigation import navigate, plan_together, show_place
from src.ui.places import month_day, photo_path, photos, price_label, source_links

SUGGESTIONS = (
    ("gugong", "开放与门票", "故宫周一开放吗？门票多少钱？"),
    ("tianwenguan", "雨天亲子游", "明天带孩子，只去室内，门票预算 100 元，怎么安排？"),
    ("jingshan", "进京一日游", "下周二 9 点到南站，逛故宫和景山，赶西站 17 点的高铁来得及吗？"),
    ("mutianyu", "长城怎么选", "八达岭长城和慕田峪长城有什么区别？"),
)
PLACE_QUESTIONS = ("几点停止入场？", "门票和预约有什么要求？", "主要看点有哪些？", "附近还有什么值得去的地方？")
PLAN_REFERENCE = re.compile(r"我的行程|本次行程|这[条趟次天].{0,4}(?:行程|路线|安排)|沿途|我[的这].{0,4}路线|这几个景点")
SPECIFIC_DATE = re.compile(r"今天|今早|今晚|明[天早晚]|后天|周末|[0-9]+月|淡季|旺季|暑期|暑假|寒假")


@st.cache_resource(show_spinner=False)
def _load_engine() -> QAEngine:
    return QAEngine()


def _remember_local() -> None:
    st.session_state.prefer_local = st.session_state.qa_local


def _queue(text: str = "") -> None:
    st.session_state.qa_pending = text or st.session_state.get("question_input", "")


def _clear() -> None:
    st.session_state.qa_messages = []
    st.session_state.pop("qa_pending", None)
    st.session_state.pop("qa_focus", None)
    st.session_state.pop("qa_focus_day", None)


def _focus_day(plan: RoutePlan | None, focus: str) -> date | None:
    if focus:
        if day := st.session_state.get("qa_focus_day"):
            return day
        if plan and any(stop.attraction["id"] == focus for stop in plan.attraction_stops):
            return plan.request.plan_date
    return None


def _compose(question: str, engine: QAEngine, plan: RoutePlan | None, focus: str,
             focus_day: date | None = None) -> tuple[str, str]:
    """Only attach the context the visitor selected. Never send stored route objects."""
    normalized = normalize(question)
    named = engine.retriever.catalog.match(normalized)
    own_date = CALENDAR.search(normalized) or SPECIFIC_DATE.search(normalized) or WEEKDAY.search(normalized)
    if plan and PLAN_REFERENCE.search(question) and not named:
        dated = "" if own_date else plan.request.plan_date.strftime("%Y年%m月%d日")
        path = " → ".join(
            f"{stop.name}（{clock(stop.arrival)}至{clock(stop.departure)}）" for stop in plan.attraction_stops
        )
        return f"{dated}我的行程是{path}。{question}", f"我的行程 · {month_day(plan.request.plan_date)}"
    if not focus or focus not in photos() or OUTSIDE.search(question) or (named and focus not in named):
        return question, ""
    name = photos()[focus]["place"]
    date_text = focus_day.strftime("%Y年%m月%d日") if focus_day and not own_date else ""
    prefix = "" if named else f"{name}，"
    return f"{date_text}{prefix}{question}", " · ".join(filter(None, [name, date_text]))


def _sources_payload(retrieval) -> list[dict]:
    result = []
    for hit in retrieval.hits:
        doc = hit.doc
        text = passage(doc)
        snippet = "　".join(text.splitlines())
        result.append({
            "title": hit.title.split("（开放时间")[0],
            "attraction_id": doc.get("attraction_id", ""),
            "source": doc.get("source", ""),
            "updated_at": doc.get("updated_at", ""),
            "source_urls": doc.get("source_urls", ""),
            "booking_url": doc.get("booking", {}).get("url", ""),
            "snippet": snippet[:230].rstrip() + ("…" if len(snippet) > 230 else ""),
        })
    return result


def _day_notes(advice: DayAdvice) -> str:
    """Keep decisions visible. Put accounting and calculation details with the sources."""
    plan = advice.plan
    items: dict[str, list[str]] = {}
    for note in advice.reminders:
        if note in {plan.station_note, plan.request.station_note}:
            label = "车站"
        elif "票估算，其他项目" in note or note.startswith(("当日普通成人门票合计", "交通为估算", "建议游览共")):
            continue
        elif re.search("预约|须提前|已持票", note):
            label = "预约"
        elif re.search("票|已计入|展厅", note):
            label = "票型"
        elif re.search("闭|停止入场|已过|开放", note):
            label = "时间"
        else:
            label = "提醒"
        items.setdefault(label, []).append(note)
    return "".join(
        f'<div class="day-note"><b>{label}</b><span>{escape(" ".join(phrases))}</span></div>'
        for label, phrases in items.items()
    )


def _day_reply(advice: DayAdvice) -> None:
    plan = advice.plan
    st.markdown(f"**{advice.headline}**\n\n{advice.detail}")
    if plan.stops:
        rows = []
        for stop in plan.stops:
            start = clock(stop.arrival)
            if stop.is_meal or stop.is_return:
                label = stop.name if stop.is_return else f"午餐与休息 · {stop.visit_minutes} 分钟"
                rows.append(f'<div class="day-rest"><time>{start}</time>{escape(label)}</div>')
                continue
            key = stop.attraction["id"]
            ref = advice.refs[key]
            focus = stop.sights if stop.uses_combo else stop.access.rstrip("。") or stop.sights
            info = " · ".join(filter(None, (focus, format_minutes(stop.visit_minutes))))
            rows.append(
                f'<div class="day-visit"><time>{start}<small>{clock(stop.departure)}</small></time>'
                f'<img src="{photo_path(key)}" alt=""><div><b>{escape(stop.name)}</b> <sup>[{ref}]</sup>'
                f'<small>{escape(info)}</small></div><span>{price_label(stop.ticket)}'
                + (f'<small>{escape(stop.ticket_kind)}</small>' if stop.ticket_kind else "") + '</span></div>'
            )
        charge = price_label(plan.total_ticket)
        st.html(
            f'<section class="day-draft">{"".join(rows)}'
            f'<footer><span>{len(plan.attraction_stops)} 处景点 · {format_minutes(plan.used_minutes)}</span>'
            f'<span>成人门票 <b>{charge}</b></span></footer></section>'
            f'<div class="day-notes">{_day_notes(advice)}</div>'
            '<small class="day-caveat">按常规开放时间试排，交通为估算。票价不含餐饮和未选项目。</small>'
        )
    elif advice.note:
        st.markdown(advice.note)


def _render_sources(message: dict, index: int) -> None:
    if message.get("forecast_source"):
        st.caption(message["forecast_source"])
        if day := message.get("day"):
            st.button(f"按{month_day(day)}规划", key=f"qa_weather_{index}", icon=":material/calendar_month:",
                      on_click=navigate, args=("路线规划",), kwargs={"route_edit": True, "preview_day": day})
    payload = message.get("sources", [])
    mode = message.get("mode", OFFLINE)
    if advice := message.get("day_advice"):
        plan = advice.plan
        label = "查看并调整这条路线" if plan.stops else "修改条件再试"
        st.button(label, icon=":material/route:", key=f"qa_plan_{index}", type="primary",
                  on_click=navigate, args=("路线规划",), kwargs={"route_from_qa": plan.request, "route_edit": True})
    elif message.get("picks"):
        picks = message["picks"]
        st.button(f"用这 {len(picks)} 处景点规划一天", icon=":material/route:", key=f"qa_plan_{index}",
                  on_click=plan_together, args=(picks, message.get("visit_day", "")))
    if message.get("weather"):
        st.caption(message["weather"])
    if message.get("relations"):
        with st.expander("景点图谱 · 关联信息"):
            for row in message["relations"]:
                st.text(row)
    if not payload:
        return
    if mode == FALLBACK:
        st.caption(FALLBACK)
        mode = OFFLINE
    with st.expander(f"参考资料 · {len(payload)} 条　{mode}"):
        if advice and advice.plan.stops:
            st.caption(advice.note)
        for number, item in enumerate(payload, 1):
            key = item["attraction_id"]
            thumb = f'<img src="{photo_path(key)}" alt="">' if key else ""
            links = source_links(item["source_urls"])
            if url := item.get("booking_url"):
                links += (f'<span class="link-set"><a target="_blank" rel="noopener noreferrer" '
                          f'href="{escape(url)}">官方预约指引 ↗</a></span>')
            st.html(
                f'<article class="source-item">{thumb}<div><strong>[{number}] {escape(item["title"])}</strong>'
                f'<small>{escape(item["source"])} · {escape(item["updated_at"])}</small>'
                f'<p>{escape(item["snippet"])}</p>{links}</div></article>'
            )
            if key:
                st.button("查看" + photos()[key]["place"], type="tertiary", icon=":material/arrow_outward:",
                          key=f"qa_go_{index}_{number}", on_click=show_place, args=(key,))


def _user_message(message: dict) -> None:
    context = message.get("context")
    tag = f'<small>{escape(context)}</small>' if context else ""
    st.html(f'<div class="user-bubble">{tag}{escape(message["content"])}</div>')


def _chat(engine, messages, question, plan, focus, day):
    full, context = _compose(question, engine, plan, focus, day)
    reference = full.removesuffix(question).strip("，。") if context else ""
    if context and not reference:
        reference = context
    if plan and not reference and TRIP.search(question) and ASK.search(question):
        reference = f"已保存行程日期 {plan.request.plan_date}"
        context = reference
    user = {"role": "user", "content": question, "chat_text": f"{reference} {question}".strip(), "context": context}
    _user_message(user)
    turn = Conversation(engine)
    with st.chat_message("assistant", avatar=":material/travel_explore:"):
        slot = st.empty()
        answer = ""
        mode = ONLINE
        try:
            last = 0.0
            with st.spinner("思考中…"):
                for token in turn.stream(messages, question, reference):
                    answer += token
                    if monotonic() - last > 0.06:
                        slot.markdown(answer + "▍")
                        last = monotonic()
            if not answer.strip():
                raise ValueError("empty reply")
        except Exception:
            mode = FALLBACK
            if not (turn.result.hits or turn.result.day_advice or turn.weather):
                turn.result = engine.retrieve(full)
            answer = "在线回答暂时中断。"
            if turn.result.hits and not turn.result.day_advice:
                answer += "\n\n" + offline_answer(full, turn.result)
            elif not turn.weather and not turn.result.day_advice:
                answer += "请稍后重试。"
        slot.markdown(answer)
        response = {
            "role": "assistant", "content": answer, "mode": mode, "conversational": True,
            "sources": _sources_payload(turn.result), "relations": turn.relations,
            "weather": turn.weather, "day_advice": turn.result.day_advice,
        }
        if turn.result.day_advice:
            _day_reply(turn.result.day_advice)
        messages.extend((user, response))
        _render_sources(response, len(messages) - 1)


def _reply(engine: QAEngine, messages: list[dict], question: str, plan: RoutePlan | None, local_only: bool) -> None:
    focus = st.session_state.get("qa_focus", "")
    day = _focus_day(plan, focus)
    if engine.llm_available and not local_only:
        return _chat(engine, messages, question, plan, focus, day)
    local_only = True
    planning = ASK.search(question) and not PLAN_REFERENCE.search(question) and re.search(
        r"规划|安排|设计|怎么[玩逛]|一日游|半日游", question
    )
    forecast = forecast_reply(question, trip=day or (plan.request.plan_date if plan else None),
                              followup=bool(messages and messages[-1].get("forecast")), local_only=local_only,
                              planning=bool(planning))
    if forecast and not planning:
        user = {"role": "user", "content": question, "local_only": local_only, "forecast": True}
        messages.extend((user, forecast))
        _user_message(user)
        with st.chat_message("assistant", avatar=":material/travel_explore:"):
            st.markdown(forecast["content"])
            _render_sources(forecast, len(messages) - 1)
        return
    full, context = _compose(question, engine, plan, focus, day)
    if forecast and forecast.get("prefer_indoor") and not re.search("室内|户外|室外", full):
        full += "，优先室内"
    history = [
        {"role": item["role"], "content": item.get("resolved", item["content"]),
         "trip": item.get("trip", ""), "trip_start": item.get("trip_start", "")}
        for item in messages[-6:] if not item.get("forecast") and (local_only or not item.get("local_only"))
    ]
    user = {"role": "user", "content": question, "resolved": full, "context": context, "local_only": local_only}
    _user_message(user)
    with st.chat_message("assistant", avatar=":material/travel_explore:"):
        slot = st.empty()
        result, mode, answer = None, OFFLINE, ""
        try:
            with st.spinner("正在查阅景点资料…"):
                stream, result, mode = engine.answer_stream(full, history=history, local_only=local_only)
            last_render = 0.0
            for token in stream:
                answer += token
                if mode == ONLINE and monotonic() - last_render >= 0.06:
                    slot.markdown(answer + "▍")
                    last_render = monotonic()
            if not answer.strip():
                answer = offline_answer(full, result)
                mode = FALLBACK
        except Exception:
            if result:
                answer, mode = offline_answer(full, result), FALLBACK
            else:
                answer = "景点资料暂时读不到，请稍后再试。"
        advice = result.day_advice if result else None
        if result and result.resolved_question:
            user["resolved"] = result.resolved_question
        if advice:
            if advice.plan.attraction_stops:
                day = advice.plan.request.plan_date.strftime("%Y年%m月%d日")
                names = " → ".join(stop.name for stop in advice.plan.attraction_stops)
                user["trip"] = f"{day}我的行程是{names}"
                user["trip_start"] = clock(advice.plan.start_dt)
            _day_reply(advice)
        else:
            slot.markdown(answer)
        response = {
            "role": "assistant", "content": answer, "mode": mode, "local_only": local_only,
            "sources": _sources_payload(result) if result else [],
            "weather": (forecast["content"] + " " + forecast.get("forecast_source", "")) if forecast else "",
        }
        if advice:
            response["day_advice"] = advice
        elif result and 2 <= len(result.named_facts) <= 5 and ROUTE.search(question):
            picks = tuple(hit.doc["attraction_id"] for hit in result.hits if hit.doc_id in result.named_facts)
            if len(picks) == len(result.named_facts) and not PLAN_REFERENCE.search(question):
                response["picks"] = picks
                response["visit_day"] = result.hits[0].doc.get("visit_day", "")
        messages.extend((user, response))
        _render_sources(response, len(messages) - 1)


def _input(focus: str) -> None:
    placeholder = "查询景点、天气或路线…" if st.session_state.get("qa_local") else "想聊点什么？"
    if focus in photos():
        placeholder = f"关于{photos()[focus]['place']}，想了解什么？"
    st.chat_input(placeholder, key="question_input", max_chars=2000, on_submit=_queue)


def _context(plan: RoutePlan | None, focus: str) -> None:
    state = st.session_state
    if focus in photos():
        day = _focus_day(plan, focus)
        status = "正在咨询" + (f" · {month_day(day)}" if day else "")
        with st.container(key="focus_chip", horizontal=True, vertical_alignment="center"):
            st.html(
                f'<div class="ask-focus"><img src="{photo_path(focus)}" alt=""><div><small>{status}</small>'
                f'<strong>{escape(photos()[focus]["place"])}</strong></div></div>'
            )
            st.button("取消关联", type="tertiary", key="focus_off", on_click=state.update,
                      args=({"qa_focus": "", "qa_focus_day": None},))
        with st.container(horizontal=True, key="place_questions"):
            for i, value in enumerate(PLACE_QUESTIONS):
                st.button(value, key=f"ask_place_{i}", on_click=_queue, args=(value,))
    elif plan:
        with st.container(key="plan_questions", horizontal=True, vertical_alignment="center"):
            st.html(f'<span class="ask-plan-label">我的行程 · {month_day(plan.request.plan_date)}</span>')
            for stop in plan.attraction_stops:
                key = stop.attraction["id"]
                st.button(stop.name, key=f"ask_{key}", on_click=state.update, args=({"qa_focus": key, "qa_focus_day": None},))
            st.button("出行那天天气如何？", key="ask_weather", type="tertiary", icon=":material/cloud:",
                      on_click=_queue, args=("出行那天天气如何？",))
            st.button("沿途哪些景点需要预约？", key="ask_trip", type="tertiary",
                      icon=":material/event_available:", on_click=_queue, args=("沿途哪些景点需要预约？",))


def _suggestions() -> None:
    st.html('<div class="ask-list-title">可以这样问</div>')
    with st.container(key="questions"):
        columns = st.columns(2, gap="medium")
        for i, (key, tag, question) in enumerate(SUGGESTIONS):
            with columns[i % 2], st.container(key=f"sample_{key}"):
                st.html(
                    f'<div class="sample"><img src="{photo_path(key)}" alt="">'
                    f'<div><small>{tag}</small><strong>{question}</strong></div><i>↗</i></div>'
                )
                st.button(question, key=f"qa_suggestion_{i}", on_click=_queue, args=(question,))


def render_qa_page() -> None:
    try:
        engine = _load_engine()
    except (FileNotFoundError, ValueError):
        st.error("暂时无法读取本地知识库，请检查景点资料是否齐全。")
        return
    state = st.session_state
    messages = state.setdefault("qa_messages", [])
    plan = state.get("route_plan")
    pending = state.pop("qa_pending", "").strip()
    focus = state.get("qa_focus", "")
    state.setdefault("qa_local", state.get("prefer_local", False) or not engine.llm_available)
    with st.container(key="qa_shell"):
        with st.container(key="qa_controls", horizontal=True, vertical_alignment="center"):
            st.html('<h1 class="qa-title">智能问答</h1>')
            local = st.toggle("仅查本地资料", key="qa_local", disabled=not engine.llm_available,
                              help="关闭时，问题和近期在线对话会发给 DeepSeek。开启后仅查询本地资料，本地问答不会发送给模型。",
                              on_change=_remember_local)
            if messages or pending:
                st.button("清空对话", key="clear_chat", type="tertiary", icon=":material/delete_sweep:", on_click=_clear)
        if not messages and not pending:
            with st.container(key="ask_welcome"):
                title = "想查哪些北京资料？" if local else "今天想聊点什么？"
                hint = ("查景点、门票和预约，也可以试排一天的行程。" if local else
                        "随便聊聊，或告诉我你的旅行想法。我可以查北京景点图谱、看天气、帮你排路线。")
                st.html(f'<div class="ask-intro"><h2>{title}</h2><p>{hint}</p></div>')
                _input(focus)
            st.caption(
                f"{len(engine.docs)} 条本地资料 · "
                + ("仅使用本地摘录" if local else "DeepSeek 在线对话，使用最近 12 轮在线上下文")
                + " · 可展开查看出处"
            )
        _context(plan, focus)
        if not messages and not pending and not focus:
            _suggestions()
        for index, message in enumerate(messages):
            if message["role"] == "user":
                _user_message(message)
            else:
                with st.chat_message("assistant", avatar=":material/travel_explore:"):
                    if message.get("conversational") or not message.get("day_advice"):
                        st.markdown(message["content"])
                    if advice := message.get("day_advice"):
                        _day_reply(advice)
                    _render_sources(message, index)
        if pending:
            _reply(engine, messages, pending, plan, local)
        st.caption(f"参观规则核对至 {settings.SNAPSHOT_DATE}。余票、临时闭馆与节假日安排请核实官方公告。")
    if messages:
        _input(focus)
