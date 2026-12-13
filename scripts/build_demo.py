"""Build a portable, offline gallery from the same answers and exports as the app."""

from __future__ import annotations

import sys
from base64 import b64encode
from html import escape
from pathlib import Path
from string import Template

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config import settings
from src.planner.route_planner import clock
from src.rag.qa import QAEngine
from src.ui.itinerary import itinerary_html
from src.ui.places import photo_credit, price_label
from src.ui.poster import itinerary_png

CASES = (
    ("宫城一日", "赶车前，逛完故宫和景山", "下周二 9 点到南站，故宫看珍宝馆和钟表馆，再去景山，赶西站 17:30 的高铁来得及吗？"),
    ("亲子一日", "上午看熊猫，下午看星空", "下周三 9 点从动物园站出发，去动物园看大熊猫，再去天文馆看球幕，帮我排一天。"),
    ("预约游览", "按国博的预约时间倒推", "下周二国博约了 11:00–13:30，帮我安排一天。"),
)


def encoded(content: bytes) -> str:
    return b64encode(content).decode("ascii")


def main() -> None:
    folder = settings.RUNTIME_DIR / "showcase"
    folder.mkdir(parents=True, exist_ok=True)
    engine = QAEngine(use_vector=False, use_llm=False)
    cards = []
    places = {}
    today = settings.beijing_now().date()
    for number, (name, title, question) in enumerate(CASES, 1):
        advice = engine.retrieve(question, today=today).day_advice
        if not advice or not advice.plan.attraction_stops:
            raise ValueError(f"请先核对{name}的开放与行程条件")
        plan = advice.plan
        image = itinerary_png(plan)
        page = itinerary_html(plan).encode("utf-8")
        (folder / f"{name}.png").write_bytes(image)
        (folder / f"{name}.html").write_bytes(page)
        itinerary = " → ".join(s.name for s in plan.attraction_stops)
        for stop in plan.attraction_stops:
            key = stop.attraction["id"]
            places[key] = photo_credit(key)
        finish = clock(plan.stops[-1].departure)
        cards.append(f"""
        <article id="sample{number}">
          <div class="summary">
            <div class="meta"><b>0{number}　{name}</b><span>{price_label(plan.total_ticket)} / 人</span></div>
            <h2>{escape(title)}</h2>
            <p>{escape(question)}</p>
          </div>
          <div class="actions">
            <a class="png" download="{name}.png">保存长图</a>
            <a download="{name}.html" href="data:text/html;charset=utf-8;base64,{encoded(page)}">下载随身行程</a>
          </div>
          <button aria-label="放大查看{name}的行程长图"><img src="data:image/png;base64,{encoded(image)}"
                  alt="{escape(itinerary)}，{clock(plan.start_dt)} 出发，预计 {finish} 结束"></button>
        </article>""")
        print(f"{name}　{itinerary}　{price_label(plan.total_ticket)}　{finish} 结束")

    template = Template(Path(__file__).with_name("demo_gallery.html").read_text(encoding="utf-8"))
    output = folder / "北京一日游样例.html"
    output.write_text(template.substitute(cards="".join(cards), credits="".join(places.values()),
                                          date=today.isoformat()), encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()
