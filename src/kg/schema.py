"""Knowledge-graph schema: node types, relation types and visual tokens."""

from __future__ import annotations

NODE_TYPES = {
    "attraction": {
        "label": "景点",
        "color": "#A63A2B",
        "shape": "dot",
        "size": 24,
    },
    "district": {
        "label": "区域",
        "color": "#1C1C1A",
        "shape": "box",
        "size": 20,
    },
    "category": {
        "label": "类型",
        "color": "#6E7B73",
        "shape": "ellipse",
        "size": 17,
    },
    "tag": {
        "label": "标签",
        "color": "#8FA6A3",
        "shape": "dot",
        "size": 10,
    },
    "suitable": {
        "label": "适宜人群",
        "color": "#B08A4F",
        "shape": "dot",
        "size": 10,
    },
    "indoor": {
        "label": "室内外",
        "color": "#7A786F",
        "shape": "dot",
        "size": 12,
    },
    "station": {"label": "公共交通站点", "color": "#34707C", "shape": "box", "size": 15},
}

RELATIONS = {
    "LOCATED_IN": {"label": "位于", "color": "#B9B2A4", "dashes": False},
    "HAS_CATEGORY": {"label": "属于类型", "color": "#B9B2A4", "dashes": False},
    "HAS_TAG": {"label": "具有标签", "color": "#C9C2B4", "dashes": False},
    "SUITABLE_FOR": {"label": "适宜人群", "color": "#C9C2B4", "dashes": False},
    "INDOOR_TYPE": {"label": "室内外", "color": "#D8D3C6", "dashes": False},
    "ARRIVE_VIA": {"label": "参考下车站", "color": "#729CA3", "dashes": False},
    "NEAR": {"label": "邻近", "color": "#8FA6A3", "dashes": True},
    "RECOMMEND_WITH": {"label": "推荐组合", "color": "#A63A2B", "dashes": True},
}

# Curated pairs that make sense as a same-day combination.
RECOMMENDED_PAIRS = [
    ("gugong", "jingshan", "故宫登高看中轴线"),
    ("gugong", "tiananmen", "经典中轴线组合"),
    ("gugong", "beihai", "皇家建筑与园林"),
    ("tiananmen", "guobo", "广场与国家博物馆"),
    ("tiananmen", "qianmen", "广场与前门大街"),
    ("qianmen", "dashilan", "前门老字号街区"),
    ("dashilan", "beijingfang", "大栅栏与北京坊"),
    ("nanluoguxiang", "shichahai", "胡同与湖景"),
    ("shichahai", "gongwangfu", "什刹海与恭王府"),
    ("beihai", "jingshan", "北海与景山"),
    ("tiantan", "qianmen", "天坛与前门"),
    ("yiheyuan", "yuanmingyuan", "颐和园与圆明园"),
    ("badaling", "mingtombs", "长城与十三陵"),
    ("niaochao", "shuilifang", "鸟巢与水立方"),
    ("niaochao", "aolinpike", "奥林匹克公园场馆群"),
    ("xiangshan", "zhiwuyuan", "香山与国家植物园"),
    ("chaoyangpark", "sanlitun", "公园与三里屯商圈"),
    ("798", "sanlitun", "艺术区与商圈"),
    ("mingtombs", "juyongguan", "十三陵与居庸关"),
]


def attraction_node_id(attraction_id: str) -> str:
    return f"attraction:{attraction_id}"


def relation_node_id(node_type: str, value: str) -> str:
    return f"{node_type}:{value}"
