"""Published add-on prices for the palace and planetarium, per adult visitor."""

from __future__ import annotations

import re
from dataclasses import dataclass


def wants_sight(text: str, names: list[str]) -> bool:
    """Match the specific sight outside a negative clause or an exterior-only visit."""
    if not names:
        return False
    pattern = "|".join(map(re.escape, sorted(names, key=len, reverse=True)))
    for match in re.finditer(pattern, text, re.IGNORECASE):
        if re.search(r"(?:不|没|无[意需]|跳过|放弃)(?:想|要|用|打算)?(?:看|进|去|参观|逛|玩|含|包括)?(?:大)?$", text[:match.start()]):
            continue
        if not re.match(r"(?:外观|外面|不去|不看|不进)", text[match.end():]):
            return True
    return False


def asked_options(text: str, records: list[dict]) -> tuple[str, ...]:
    if re.search(r"只(?:买|算|计|参观|看|逛)(?:大?门票|展厅)|不用?算另购|不含另购", text):
        return ()
    return tuple(item["name"] for record in records for item in record.get("ticket_options", ())
                 if wants_sight(text, [item["name"], *item.get("aliases", [])]))


@dataclass(frozen=True, slots=True)
class OptionPrice:
    price: int
    kind: str
    explanation: str
    names: tuple[str, ...]


def option_price(place: dict, base: int, chosen: tuple[str, ...]) -> OptionPrice | None:
    options = [item for item in place.get("ticket_options", ()) if item["name"] in chosen]
    if not options:
        return None
    names = tuple(item["name"] for item in options)
    breakdown = "、".join(f"{item['name']} {item['price']} 元" for item in options)
    total = sum(item["price"] for item in options)
    if place.get("options_include_entry"):
        label = names[0] + "票" if len(names) == 1 else f"{len(names)} 场剧场票"
        detail = f"{breakdown}。已含当日展厅，请按实际放映场次安排行程"
    else:
        total += base
        label = "门票＋" + (names[0] if len(names) == 1 else f"{len(names)} 馆")
        detail = f"大门票 {base} 元，另计{breakdown}"
    return OptionPrice(total, label, detail, names)


def price_for(place: dict, base: int, chosen: tuple[str, ...]) -> int:
    extra = option_price(place, base, chosen)
    return extra.price if extra else base
