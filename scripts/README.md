# 脚本入口

以下命令在仓库根目录的 PowerShell 中运行。先安装 uv，准备 Python 3.11 环境。

```powershell
.\scripts\start.cmd --setup-only
$py = '.\.venv311\Scripts\python.exe'
```

## 常用命令

| 命令 | 用途 |
| --- | --- |
| `.\scripts\start.cmd` | 安装或复用依赖，启动 Streamlit。根目录的 `启动.cmd` 转发至此 |
| `& $py scripts\build.py` | 离线校验数据，导出图谱与文档。有一步失败就停止 |
| `& $py scripts\build.py --vectors` | 完整构建，含向量索引和可选的 ONNX 加速缓存 |
| `& $py scripts\build_demo.py` | 生成可离线打开的行程样例，写入 `.runtime/showcase/` |
| `& $py -m pytest -q` | 运行回归测试 |

## 单步构建

| 脚本 | 输入与输出 |
| --- | --- |
| [validate_dataset.py](validate_dataset.py) | 核对源数据、坐标、参观规则、票型及交通站点 |
| [build_kg.py](build_kg.py) | 在 `.runtime/kg/` 导出 GraphML、JSON、统计和 HTML 预览 |
| [build_rag_index.py](build_rag_index.py) | 生成 `.runtime/knowledge_docs.jsonl` 和 `.runtime/chroma/`。加 `--skip-vector` 只生成文档 |

向量模型默认保存在 `.runtime/models/`，也可以复用已有的 `data/cache/models/`。下载或索引失败时脚本返回非零退出码，应用仍能用 BM25 检索。模型更新后重启服务。

## 数据处理

1. 可选执行 `& $py scripts\fetch_osm.py`，通过 Overpass API 获取目标景点候选。联网结果写入 `.runtime/snapshot/raw/`。
2. 执行 `& $py scripts\build_curated_dataset.py`，将候选和 [人工维护字段](curated_metadata.py) 合并。优先使用上一步的快照，没有时读取仓库中的地理快照。
3. 在 `.runtime/snapshot/` 核对生成的 CSV、JSON 与质量报告。该步骤不会直接更改 [data/](../data/) 中的基准数据。正式构建仍读取仓库基准，更新时需先核对差异和来源。

底图单独维护。下载 [Geofabrik 北京数据](https://download.geofabrik.de/asia/china/beijing.html)，运行 `uv run scripts/build_local_map.py 路径\beijing-latest.osm.pbf`。该操作会重建已跟踪的 `static/beijing-map.json.gz`。

[is_running.py](is_running.py) 是启动器使用的本地服务检查工具，验证当前端口提供的项目图片后再打开浏览器。
