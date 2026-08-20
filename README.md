# TCPR：类型化约束保持检索

这是一个 Python 3.11、标准库优先的 TCPR 核心库，使用三个能力完成完整流程：
`build_index(index_json) -> index_id`、`build_database(file, index_id) -> database_id`、
`search(query_json, index_id, database_id) -> JSON dict`。索引与数据库均以版本化
快照写入，全部成功后才原子切换活动指针；失败不会破坏已激活快照。

逻辑索引完全由用户填写，不读取数据文件来推导字段。`index_json` 至少包含主键和每个
属性的类型；数值属性可填写允许的单位及换算倍数。主键必须是 `string` 类型。示例：

```python
index_definition = {
    "primary_key": "id",
    "attributes": {
        "id": {"kind": "string"},
        "color": {"kind": "enum"},
        "price": {"kind": "numeric", "units": {"": 1, "元": 1}},
    },
}
```

`build_database` 才读取 CSV/XLSX/JSON/JSONL，严格按上述定义规范化数据、补齐类型化缺失
值、校验字段集合和唯一主键，并生成持久化 postings/ranges。缺失值不是业务字符串，而是在
Hard 约束中按 `UNKNOWN` 处理。

```python
from tcpr import build_index, build_database, search

index_id = build_index(index_definition)
database_id = build_database("products.jsonl", index_id)
result = search('{"hard":[{"attr":"color","op":"EQ","value":"black"}]}',
                index_id, database_id)
```

## 运行

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[test]"
$env:PYTHONPATH = (Resolve-Path .\src).Path
@'
{"primary_key":"id","attributes":{"id":{"kind":"string"},"color":{"kind":"enum"},"price":{"kind":"numeric","units":{"":1,"元":1}}}}
'@ | Set-Content .\index.json -Encoding utf8
py -3.11 -m tcpr.cli --state-dir .\.tcpr-state build-index .\index.json
py -3.11 -m tcpr.cli --state-dir .\.tcpr-state build-database .\examples\products.jsonl <index-id>
py -3.11 -m tcpr.cli --state-dir .\.tcpr-state search .\query.json <index-id> <database-id>
py -3.11 -m pytest -q -p no:cacheprovider
py -3.11 benchmarks\constraint_scaling.py --products 10000 --seed 42
python -B benchmarks\retrieval_quality.py --products 10000 --queries 200 --seed 20260817 --k 1,3,5,10,20
```

安装后也可直接使用 `tcpr` console script；`python -m tcpr.cli` 与该入口等价。

召回/准确率评测的需求、独立 Oracle、固定种子数据、查询分层、指标公式、精确分母、哈希、原始输出、结果解读和局限见
[`docs/TCPR_召回准确率评测报告.md`](docs/TCPR_召回准确率评测报告.md)。机器可读结果位于 `docs/evaluation/`；重复运行时除 `timing_ms` 和终端 `latency_ms` 外应完全一致。

查询 JSON 支持 Hard/Soft、`EQ/NEQ/IN/NOT_IN/RANGE/GE/LE/EXISTS/CONTAINS/SUPERSET`
以及 `AND/OR/NOT`，值会按用户手工定义的类型归一化。Soft 约束只影响稳定排序，Hard
约束必须为 `TRUE`；缺失值按 Kleene 三值逻辑处理。

## 保证与边界

索引只产生候选，不是最终判定；无法安全索引的否定条件退化为全集候选，避免假阴性。
搜索会 hydrate 已持久化的 postings/range index，不会按请求临时重建。Hard/Soft、
`EQ/NEQ/IN/NOT_IN/RANGE/GE/LE/EXISTS/CONTAINS/SUPERSET` 与 `AND/OR/NOT` 均保留，
采用 Kleene 三值逻辑并按 Soft 分数、主键稳定排序。根库默认使用内存 KV；根 CLI
使用可配置的 JSON 文件 KV（默认 `.tcpr-state`），因此三个
独立进程可以共享同一状态目录。未建资源、未知属性、格式错误、重复主键、快照不匹配都会返回确定的
错误状态。

## 目录

- `src/tcpr/core_api.py`：共享三操作核心、手工 Schema、文件解析、快照与检索
- `src/tcpr/api.py`：三操作公共 API
- `src/tcpr/model.py`、`index.py`、`engine.py`：内部类型、索引与验证实现
- `examples/products.jsonl`：端到端样例
- `tests/`、`benchmarks/`：验收测试与固定种子复杂度实验
