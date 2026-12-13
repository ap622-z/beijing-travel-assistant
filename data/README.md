# 旅游数据

Git 只收录本说明和以下五个基准文件。无需复制本地模型、天气缓存或数据库。

| 文件 | 用途 |
| --- | --- |
| [raw/osm_attractions.json](raw/osm_attractions.json) | OpenStreetMap 候选地理对象、匹配结果与坐标来源 |
| [curated/attractions.csv](curated/attractions.csv) | 景点字段核对表 |
| [curated/attraction_intros.json](curated/attraction_intros.json) | 景点介绍和主要看点 |
| [curated/sources.csv](curated/sources.csv) | 初始快照的来源登记，状态反映采集时点 |
| [processed/attractions.json](processed/attractions.json) | 应用、图谱和检索使用的景点记录 |

[参观规则](../config/visit_rules.json) 按景点 ID 在加载时合并。运行时票价、开放时段等可能与早期快照不同。重新处理数据见[脚本说明](../scripts/README.md)。

地理数据来自 [OpenStreetMap 贡献者](https://www.openstreetmap.org/copyright)，遵循 [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/)。其他景点资料的出处见来源登记与各条记录，不能据此推定其沿用 OSM 许可。
