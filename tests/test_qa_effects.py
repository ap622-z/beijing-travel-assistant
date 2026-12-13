"""Real mistakes from comparison, follow-up and combined-constraint questions."""

from datetime import date

import pytest

from src.rag.knowledge import build_knowledge_docs
from src.rag.qa import QAEngine, build_messages, offline_answer
from src.rag.retriever import HybridRetriever


@pytest.fixture(scope="module")
def engine():
    return QAEngine(use_vector=False, use_llm=False)


def test_station_to_station_keeps_the_arrival_deadline(engine):
    result = engine.retrieve("9:12 到北京南站，逛故宫和景山，17:10 前赶到北京西站来得及吗？", today=date(2026, 12, 15))
    plan = result.day_advice.plan
    assert plan.request.duration_min == 478 and plan.request.origin_id == "rail_south"
    assert plan.return_stop.attraction["address"] == "北京西站附近"
    assert plan.return_stop.arrival <= plan.end_dt and "候车" in result.day_advice.note


def test_default_engine_reads_reviewed_facts(engine):
    result = engine.retrieve("天坛周一能看到祈年殿吗？")
    answer = offline_answer("天坛周一能看到祈年殿吗？", result)
    assert "祈年殿" in answer and "周一关闭" in answer and "公园仍开放" in answer
    assert "28 元" in answer


def test_only_related_passages_for_comparison(engine):
    q = "八达岭长城和慕田峪长城有什么区别？"
    result = engine.retrieve(q, top_k=4)
    assert [h.doc_id for h in result.hits[:2]] == ["attraction:badaling:facts", "attraction:mutianyu:facts"]
    assert {h.doc["attraction_id"] for h in result.hits} == {"badaling", "mutianyu"}
    assert len(result.hits) == 4
    response = offline_answer(q, result)
    assert "35 元" in response and "40 元" in response
    assert "数据来源：" not in response


def test_fast_path_skips_models_and_index_io():
    class Spy:
        calls = 0
        def count(self):
            self.calls += 1
            return 0

    spy = Spy()
    retriever = HybridRetriever(build_knowledge_docs(), vector_store=spy, embedder=spy)
    result = retriever.retrieve("请问紫禁城的预约要求？")
    assert spy.calls == 0 and retriever._bm25 is None
    assert {hit.doc["attraction_id"] for hit in result.hits} == {"gugong"}


def test_follow_up_resolves_latest_place_and_beijing_date(engine):
    history = [
        {"role": "user", "content": "北海公园几点开门"},
        {"role": "user", "content": "故宫需要提前预约吗？"},
        {"role": "assistant", "content": "需要。"},
    ]
    result = engine.retrieve("明天几点开门？", history=history, today=date(2026, 12, 13))
    assert result.hits[0].doc["attraction_id"] == "gugong"
    text = offline_answer("明天几点开门？", result)
    assert "12月14日" in text and "周一" in text and "闭馆" in text
    prompt = build_messages("明天几点开门？", result, history)[-1]["content"]
    assert "12月14日" in prompt and "故宫" in prompt and "http" not in prompt
    assert engine.retrieve("国博呢？", history=history).hits[0].doc["attraction_id"] == "guobo"
    assert not engine.retrieve("上海高铁票多少钱？", history=history).hits


def test_two_constraints_are_an_intersection(engine):
    result = engine.retrieve("天气有雨，带小孩适合去哪里玩？")
    assert len(result.hits) >= 2
    assert all(h.doc.get("indoor") == "室内" and "亲子" in h.doc.get("suitable_for", []) for h in result.hits)
    monday = engine.retrieve("周一有哪些免费开放且不需要预约的博物馆？")
    assert [h.doc["attraction_id"] for h in monday.hits] == ["shoubo"]
    assert "首都博物馆" in offline_answer("周一免费免预约", monday)


def test_nearby_is_anchored_and_constrained(engine):
    result = engine.retrieve("前门附近有什么免费的地方？")
    assert result.hits[0].doc["attraction_id"] == "qianmen"
    assert any(h.doc["attraction_id"] == "dashilan" for h in result.hits[1:])
    assert all(h.doc.get("price") == 0 for h in result.hits[1:])


@pytest.mark.parametrize("text", [
    "北京最便宜的酒店是哪家？", "上海迪士尼门票多少钱？", "北京到上海高铁多少钱？",
    "北京环球影城有余票吗？", "zzzeroresultxyz",
])
def test_uncovered_query_rejects_spurious_vector_match(text):
    class Vector:
        def count(self):
            return 5
        def encode(self, *_args, **_kwargs):
            return [[1.0]]
        def query(self, *_args, **_kwargs):
            return ["attraction:gugong:facts"]
    retriever = HybridRetriever(build_knowledge_docs(), vector_store=Vector(), embedder=Vector())
    assert not retriever.retrieve(text).hits


def test_materialization_is_independent_per_user(engine):
    winter = engine.retrieve("12月8日故宫票价", today=date(2026, 8, 12))
    summer = engine.retrieve("2027年4月1日故宫票价", today=date(2026, 8, 12))
    assert "当日大门票 40 元" in offline_answer("故宫票价", winter)
    assert "当日大门票 60 元" in offline_answer("故宫票价", summer)
    assert "当日大门票" not in engine.retriever.doc_map["attraction:gugong:facts"]["text"]


def test_regular_weekday_is_explicit_without_assuming_today(engine):
    q = "周一有哪些免费又无需预约的博物馆？"
    result = engine.retrieve(q)
    prompt = build_messages(q, result)[-1]["content"]
    assert "周一通常开放" in prompt and "北京时间" not in prompt
    assert "周一通常开放" in offline_answer(q, result)
    q = "天坛周一能看到祈年殿吗"
    assert "部分区域" in engine.retrieve(q).hits[0].text
    result = engine.retrieve("12月故宫多少钱")
    assert "北京时间" not in build_messages("12月故宫多少钱", result)[-1]["content"]


def test_pure_weather_does_not_imply_indoor_recommendations(engine):
    assert not engine.retrieve("北京明天会下雨吗").hits
    assert engine.retrieve("北京明天下雨能去哪玩？").hits


def test_empty_and_interrupted_generation_use_non_sensitive_fallback(engine, monkeypatch):
    from src.rag import llm_client
    from src.rag.qa import FALLBACK
    monkeypatch.setattr(engine, "use_llm", True)

    def broken(*args):
        yield "此段回复未完成"
        raise RuntimeError("secret-token")

    monkeypatch.setattr(llm_client, "stream_chat", broken)
    answer = engine.answer("首博免费吗？")
    assert answer.mode == FALLBACK
    assert "首都博物馆" in answer.text and "secret-token" not in answer.text
    assert "未完成" not in answer.text
    monkeypatch.setattr(llm_client, "stream_chat", lambda *_: iter(()))
    assert engine.answer("首博免费吗？").mode == FALLBACK
    stream, _, mode = engine.answer_stream("故宫门票", local_only=True)
    assert mode == "离线摘录" and "故宫" in "".join(stream)


@pytest.mark.parametrize(("question", "target"), [
    ("想看古代天文仪器和星空科普", "guguanxiangtai"),
    ("有没有能俯瞰紫禁城全景的地方", "jingshan"),
    ("我想看球幕", "tianwenguan"),
    ("想看大熊猫", "dongwuyuan"),
    ("哪里能看湖景和划船", "beihai"),
])
def test_highlight_retrieval(engine, question, target):
    hits = engine.retrieve(question).hits
    assert target in [h.doc["attraction_id"] for h in hits[:2]]
    if target == "dongwuyuan":
        assert all(h.doc["attraction_id"] == target for h in hits)


@pytest.mark.parametrize("query", ["我想了解量子力学", "北京大学和清华大学参观", "介绍一下兵马俑"])
def test_general_uncovered_questions_are_not_answered_from_generic_words(engine, query):
    assert not engine.retrieve(query).hits


def test_closed_today_and_unique_match_skip_generation(engine, monkeypatch):
    from src.rag.qa import DIRECT
    from src.rag import llm_client
    monkeypatch.setattr(engine, "use_llm", True)
    monkeypatch.setattr(llm_client, "stream_chat", lambda *_: pytest.fail("不应调用 API"))
    result = engine.answer("2026年12月14日故宫几点开门？")
    assert result.mode == DIRECT and "闭馆" in result.text and "08:30" not in result.text
    result = engine.answer("周一有哪些免费且不需要预约的博物馆？")
    assert "首都博物馆" in result.text and "周一通常开放" in result.text and result.mode == DIRECT


def test_compared_pricing_and_duration_match_underlying_places(engine):
    q = "想去颐和园和圆明园，一天时间够吗，门票一共多少钱？"
    result = engine.retrieve(q)
    answer = offline_answer(q, result)
    assert "4–10月 40 元" in answer and "11月至次年3月 30 元" in answer
    assert result.day_advice.plan.total_visit == 420 and "一天够用" in answer
    assert len(result.day_advice.plan.attraction_stops) == 2 and result.day_advice.plan.meal_stop
    assert "东宫门" in answer and "南门" in answer
    context = build_messages(q, result)[-1]["content"]
    assert "420 分钟" in context and "2.64 公里" in context


def test_compatible_client_initializes_without_network(monkeypatch):
    from config import settings
    from src.rag import llm_client
    monkeypatch.setattr(settings, "DEEPSEEK_API_KEY", "unit-test")
    monkeypatch.setattr(settings, "DEEPSEEK_BASE_URL", "https://example.invalid")
    llm_client._client.cache_clear()
    client = llm_client._client()
    try:
        assert client.max_retries == 0
        assert client is llm_client._client()
    finally:
        client.close()
        llm_client._client.cache_clear()
