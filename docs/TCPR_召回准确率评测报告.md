# TCPR 召回与准确率离线评测报告

评测状态：DONE  
评测日期：2026-08-17  
评测对象：根目录 \`src/tcpr\` 内存型 TCPR 参考实现  
评测方式：离线、固定种子、独立 Oracle、无网络/LLM/数据库服务

## 1. 需求与验收标准

本次自行设计的评测需求是：构造可复现的类型化商品属性数据与约束查询，用独立真值 Oracle 验证 TCPR 的候选召回、最终精确集合、Hard 约束保持、Soft 排序和 Top-K 完整性。

验收标准如下：

1. 商品固定为 10,000 条，其中 32 条是人工边界/缺失值锚点；
2. 审计查询 48 条，压力查询 200 条，压力查询按 Hard 原子数 1/2/4/8 各 50 条；
3. 真值不调用 \`full_scan\`、\`validator.validate\`、索引、引擎或优化器；
4. 候选召回率、最终全量 Precision/Recall/F1、ExactSetMatch、CSP、Top-K Completeness、Soft nDCG 达到 1；CVR 为 0；空真值查询准确率为 1；
5. \`Recall@K\`/\`F1@K\` 允许受 K 截断影响，但必须等于独立真值给出的理论上限；
6. 两次相同参数运行时，除 latency 外，哈希、逐查询结果和确定性摘要完全一致；
7. 标准库 \`unittest\` 全部通过。

评测只使用仓库内的合成属性数据与独立 Oracle；发布产物和外部服务均未参与评测。

## 2. 评测对象与集合定义

对每个查询 \`q\` 定义四个集合/序列：

- \`Gq\`：独立 Oracle 根据 Hard 约束计算出的真值集合，按 Oracle Soft gain 降序、商品 ID 升序形成理想序列；
- \`Cq\`：TCPR 索引召回的候选集合，只用于检查候选是否包含 \`Gq\`；
- \`Rq\`：TCPR 索引候选经过根实现精确验证后的最终返回序列；
- \`Tq,K\`：\`Gq\` 的理想前 K 项。

Hard、Soft、Missing 语义固定为：

- 所有 Hard 节点必须为 \`TRUE\` 才能进入 \`Gq\`/\`Rq\`；\`FALSE\` 和 \`UNKNOWN\` 都不能命中；
- Soft 不改变结果集合，只对 \`TRUE\` 条件按权重加分；\`FALSE\`/\`UNKNOWN\` 得分为 0；
- 属性缺失返回 \`UNKNOWN\`；Kleene 逻辑使用 \`UNKNOWN AND FALSE = FALSE\`、\`UNKNOWN OR TRUE = TRUE\`、\`NOT UNKNOWN = UNKNOWN\`；
- 显式空多值集合是存在的属性，缺失多值属性与显式空集合不同。

## 3. 实现与文件

新增内容：

- \`benchmarks/tcpr_eval_common.py\`：固定种子商品/查询生成器、独立 Oracle、规范化哈希；不导入 \`validator\`、\`index\`、\`engine\`、\`optimizer\`；
- \`benchmarks/retrieval_quality.py\`：评测执行器、指标、JSON/JSONL 输出；
- \`tests/test_retrieval_quality.py\`：指标手算、固定数据、Oracle 三值逻辑、全部操作符、候选包含真值、Soft 排序和回归测试；
- \`docs/evaluation/retrieval_quality_seed20260817.json\`：配置、查询定义、哈希、汇总、环境和耗时；
- \`docs/evaluation/retrieval_quality_seed20260817.jsonl\`：248 条逐查询结果记录；
- 本报告。

评测执行器只把独立数据转换为 \`SparseProduct\` 后交给 \`Retriever\`；真值始终由普通 Python 字典和独立三值 Oracle 计算。\`full_scan\` 只作为对照，不参与 \`Gq\` 的构造。

## 4. 数据集与可复现性

固定配置：

\`\`\`text
seed = 20260817
products = 10000
anchors = 32
random_products = 9968
audit_queries = 48
pressure_queries = 200
pressure strata = 1/2/4/8 Hard atoms, 50 each
K = 1, 3, 5, 10, 20
\`\`\`

商品字段分布如下；“缺失”是没有该属性键，“显式空 features”是有键但值为空集合。

| 字段 | 已存在 | 缺失 | 说明 |
|---|---:|---:|---|
| \`price_cny\` | 9,999 | 1 | 价格边界含 3,999/4,000/8,000/8,001/12,000 |
| \`ram_mb\` | 9,785 | 215 | 16/32/64/128 GB，统一存储为 MB |
| \`storage_gb\` | 9,999 | 1 | 512/1024/2048/4096 GB |
| \`gpu\` | 9,784 | 216 | \`rtx4060\`/\`rtx4070\`/\`integrated\` |
| \`brand\` | 9,999 | 1 | \`lenovo\`/\`dell\` |
| \`color\` | 9,803 | 197 | \`black\`/\`white\` |
| \`features\` | 9,784 | 216 | 多值属性；其中显式空集合 2,490 条 |
| \`os\` | 9,999 | 1 | \`windows\`/\`linux\` |

三个验收哈希均使用稳定 JSON、排序键和 UTF-8 SHA-256，输出为大写十六进制：

\`\`\`text
products_sha256 = 528C154D248F570394AD058F8CF8FC0E9858C9DB0FEC61A7CB87CA36AE5A468F
queries_sha256  = 9496E2CAE7E8317B1F94090D6236AC6F063083EBF7F44377FB668343801494D5
truth_sha256    = 5A64CE748BC17032A271BE33D0B7E79622AAC727165E907971562AAD8B11F087
deterministic_sha256 = 4D8414A2A8D8277B88D8A9F3897E43BE2AEFF2F84EA8EC6BA1C8EF94A06F06E1
\`\`\`

环境：CPython 3.11.15，Windows 10 build 26200。当前机器的 \`py -3.11\` 启动器没有可用运行时，因此按执行包使用等价的 \`python\` 3.11.15，并在此记录。

## 5. 查询设计

48 条审计查询分层如下：

| 查询类别 | 数量 | 覆盖内容 |
|---|---:|---|
| atomic | 16 | \`EQ/NEQ/IN/NOT_IN/RANGE/GE/LE/EXISTS/CONTAINS/SUPERSET\` |
| nested | 14 | \`AND/OR/NOT\`、嵌套组合、否定与多值逻辑 |
| boundary | 4 | 等号边界、范围端点、单位后的整数值 |
| missing | 4 | 缺失属性、\`EXISTS\`、否定下的 \`UNKNOWN\` |
| empty | 3 | 不存在枚举值、空价格区间、无命中 AND |
| unsat | 2 | \`RAM>=64GB AND RAM<=16GB\`、\`Storage>=2048GB AND Storage<=512GB\` |
| soft-only | 3 | 只有 Soft 的结果排序 |
| soft-mixed | 2 | Hard 集合不变、Soft 改变顺序 |
| **合计** | **48** | 全部人工审计查询 |

压力查询固定生成 200 条：Hard 原子数为 1、2、4、8 的四组，每组 50 条。压力查询覆盖范围、存在性、枚举集合、否定和边界值，主要用于验证索引候选不会出现假阴性。

## 6. 指标公式与分母

### 6.1 候选质量

对每条查询：

\`\`\`text
candidate_tp = |Cq ∩ Gq|
candidate_recall = candidate_tp / |Gq|
candidate_precision = candidate_tp / |Cq|
candidate_reduction = 1 - |Cq| / |Products|
\`\`\`

\`|Gq|=0\` 时，召回不贡献真值分母；候选是否包含空真值仍单独检查。最终汇总的候选召回分母是全部真值商品数，候选精确率分母是全部候选数。

### 6.2 最终集合

\`\`\`text
TP = |Rq ∩ Gq|
FP = |Rq - Gq|
FN = |Gq - Rq|
Precision = TP / (TP + FP)
Recall = TP / (TP + FN)
F1 = 2 * Precision * Recall / (Precision + Recall)
JaccardSetError = 1 - |Rq ∩ Gq| / |Rq ∪ Gq|
\`\`\`

### 6.3 Hard 保持与空结果

\`\`\`text
CSP = 返回项中 Oracle Hard 全 TRUE 的数量 / 全部实际返回项数量
CVR = 返回项中 Oracle Hard 为 FALSE 或 UNKNOWN 的数量 / 全部实际返回项数量
EmptyResultAccuracy = 空真值查询中 Rq 为空的数量 / 空真值查询总数
\`\`\`

空真值查询从 Precision/Recall/F1 的宏平均中排除，并单列 \`EmptyResultAccuracy\`。无实际返回项时定义 \`CSP=1\`、\`CVR=0\`，因为没有违反项。

### 6.4 Top-K 与 Soft nDCG

\`Precision@K\` 的分母严格为 \`K\`，即使实际返回少于 K；\`Recall@K\` 的分母为 \`|Gq|\`。理论召回上限为 \`min(K, |Gq|) / |Gq|\`。\`TopKCompleteness\` 为返回 Top-K 中命中的理想 Top-K 真值数除以 \`min(K, |Gq|)\`，并另外记录严格的 Top-K 顺序完全一致率。

Soft nDCG 使用 Oracle 的 Soft gain 作为 relevance；没有任何正 Soft gain 时，所有真值排序等价，若返回集合与理想 Top-K 集合一致则 nDCG 记为 1。

报告中的终端原始输出、汇总表与机器可读 JSON 对 K=20 Precision@K 使用同一权威数值：`4840/4960 = 0.9758064516129032`。

## 7. 运行命令与原始输出

评测命令（运行两次，参数完全相同）：

\`\`\`powershell
python -B benchmarks\retrieval_quality.py --products 10000 --queries 200 --seed 20260817 --k 1,3,5,10,20
\`\`\`

### 7.1 第一次修复后全量运行原始输出

\`\`\`text
TCPR_RETRIEVAL_QUALITY
config={\"audit_queries\":48,\"k\":[1,3,5,10,20],\"pressure_hard_atom_strata\":{\"1\":50,\"2\":50,\"4\":50,\"8\":50},\"pressure_queries\":200,\"products\":10000,\"seed\":20260817,\"total_queries\":248}
hashes={\"products_sha256\":\"528C154D248F570394AD058F8CF8FC0E9858C9DB0FEC61A7CB87CA36AE5A468F\",\"queries_sha256\":\"9496E2CAE7E8317B1F94090D6236AC6F063083EBF7F44377FB668343801494D5\",\"truth_sha256\":\"5A64CE748BC17032A271BE33D0B7E79622AAC727165E907971562AAD8B11F087\"}
deterministic_sha256=4D8414A2A8D8277B88D8A9F3897E43BE2AEFF2F84EA8EC6BA1C8EF94A06F06E1
summary={\"candidate\":{\"candidate_reduction_mean\":0.13914153225806442,\"precision\":{\"denominator\":2134929,\"numerator\":2046123,\"value\":0.9584033005313057},\"recall\":{\"denominator\":2046123,\"numerator\":2046123,\"value\":1.0},\"recall_on_nonempty_truth_only\":{\"denominator\":2046123,\"numerator\":2046123,\"value\":1.0},\"truth_subset_count\":248},\"constraint_satisfaction\":{\"CSP\":{\"denominator\":2046123,\"numerator\":2046123,\"value\":1.0},\"CVR\":{\"denominator\":2046123,\"numerator\":0,\"value\":0.0},\"returned_total\":2046123,\"returned_valid_hard\":2046123},\"empty_result_accuracy\":{\"denominator\":6,\"numerator\":6,\"value\":1.0},\"final_full_result\":{\"exact_set_match\":{\"denominator\":248,\"numerator\":248,\"value\":1.0},\"full_scan_set_match\":{\"denominator\":248,\"numerator\":248,\"value\":1.0},\"jaccard_set_error_mean\":0.0,\"macro_f1_nonempty_truth\":1.0,\"macro_precision_nonempty_truth\":1.0,\"macro_recall_nonempty_truth\":1.0,\"micro_f1\":1.0,\"micro_precision\":{\"denominator\":2046123,\"numerator\":2046123,\"value\":1.0},\"micro_recall\":{\"denominator\":2046123,\"numerator\":2046123,\"value\":1.0}},\"nonempty_truth_query_count\":242,\"query_count\":248,\"topk\":{\"1\":{\"f1_at_k_mean\":0.00026148013508271186,\"precision_at_k\":{\"denominator\":248,\"numerator\":242,\"value\":0.9758064516129032},\"recall_at_k\":{\"denominator\":2046123,\"numerator\":242,\"value\":0.00011827245967129053},\"recall_gap\":0.0,\"soft_nDCG_mean\":1.0,\"theoretical_f1_at_k_mean\":0.00026148013508271186,\"theoretical_recall_at_k\":{\"denominator\":2046123,\"numerator\":242,\"value\":0.00011827245967129053},\"topk_completeness_mean\":1.0,\"topk_exact_order\":{\"denominator\":248,\"numerator\":248,\"value\":1.0}},\"10\":{\"f1_at_k_mean\":0.0026091756043454214,\"precision_at_k\":{\"denominator\":2480,\"numerator\":2420,\"value\":0.9758064516129032},\"recall_at_k\":{\"denominator\":2046123,\"numerator\":2420,\"value\":0.0011827245967129052},\"recall_gap\":0.0,\"soft_nDCG_mean\":1.0,\"theoretical_f1_at_k_mean\":0.0026091756043454214,\"theoretical_recall_at_k\":{\"denominator\":2046123,\"numerator\":2420,\"value\":0.0011827245967129052},\"topk_completeness_mean\":1.0,\"topk_exact_order\":{\"denominator\":248,\"numerator\":248,\"value\":1.0}},\"20\":{\"f1_at_k_mean\":0.005206025390658464,\"precision_at_k\":{\"denominator\":4960,\"numerator\":4840,\"value\":0.9758064516129032},\"recall_at_k\":{\"denominator\":2046123,\"numerator\":4840,\"value\":0.0023654491934258105},\"recall_gap\":0.0,\"soft_nDCG_mean\":1.0,\"theoretical_f1_at_k_mean\":0.005206025390658464,\"theoretical_recall_at_k\":{\"denominator\":2046123,\"numerator\":4840,\"value\":0.0023654491934258105},\"topk_completeness_mean\":1.0,\"topk_exact_order\":{\"denominator\":248,\"numerator\":248,\"value\":1.0}},\"3\":{\"f1_at_k_mean\":0.0007840633702828808,\"precision_at_k\":{\"denominator\":744,\"numerator\":726,\"value\":0.9758064516129032},\"recall_at_k\":{\"denominator\":2046123,\"numerator\":726,\"value\":0.0003548173790138716},\"recall_gap\":0.0,\"soft_nDCG_mean\":1.0,\"theoretical_f1_at_k_mean\":0.0007840633702828808,\"theoretical_recall_at_k\":{\"denominator\":2046123,\"numerator\":726,\"value\":0.0003548173790138716},\"topk_completeness_mean\":1.0,\"topk_exact_order\":{\"denominator\":248,\"numerator\":248,\"value\":1.0}},\"5\":{\"f1_at_k_mean\":0.0013061457947812674,\"precision_at_k\":{\"denominator\":1240,\"numerator\":1210,\"value\":0.9758064516129032},\"recall_at_k\":{\"denominator\":2046123,\"numerator\":1210,\"value\":0.0005913622983564526},\"recall_gap\":0.0,\"soft_nDCG_mean\":1.0,\"theoretical_f1_at_k_mean\":0.0013061457947812674,\"theoretical_recall_at_k\":{\"denominator\":2046123,\"numerator\":1210,\"value\":0.0005913622983564526},\"recall_gap\":0.0,\"topk_completeness_mean\":1.0,\"topk_exact_order\":{\"denominator\":248,\"numerator\":248,\"value\":1.0}},\"zero_truth_query_count\":6}
latency_ms={\"full_scan_total\":5341.016,\"indexed_total\":5448.608}
artifacts={\"json\":\"docs/evaluation/retrieval_quality_seed20260817.json\",\"jsonl\":\"docs/evaluation/retrieval_quality_seed20260817.jsonl\"}
\`\`\`

### 7.2 第二次全量运行原始输出

第二次输出的 \`config\`、三项哈希、\`deterministic_sha256\` 和 \`summary\` 与第一次逐字一致；唯一变化是计时：

\`\`\`text
TCPR_RETRIEVAL_QUALITY
config={\"audit_queries\":48,\"k\":[1,3,5,10,20],\"pressure_hard_atom_strata\":{\"1\":50,\"2\":50,\"4\":50,\"8\":50},\"pressure_queries\":200,\"products\":10000,\"seed\":20260817,\"total_queries\":248}
hashes={\"products_sha256\":\"528C154D248F570394AD058F8CF8FC0E9858C9DB0FEC61A7CB87CA36AE5A468F\",\"queries_sha256\":\"9496E2CAE7E8317B1F94090D6236AC6F063083EBF7F44377FB668343801494D5\",\"truth_sha256\":\"5A64CE748BC17032A271BE33D0B7E79622AAC727165E907971562AAD8B11F087\"}
deterministic_sha256=4D8414A2A8D8277B88D8A9F3897E43BE2AEFF2F84EA8EC6BA1C8EF94A06F06E1
latency_ms={\"full_scan_total\":5519.589,\"indexed_total\":5590.322}
artifacts={\"json\":\"docs/evaluation/retrieval_quality_seed20260817.json\",\"jsonl\":\"docs/evaluation/retrieval_quality_seed20260817.jsonl\"}
\`\`\`

机器可读 JSONL 共 248 行；JSON/JSONL 的确定性内容在第二次运行后仍由同一 \`deterministic_sha256\` 标识，\`timing_ms\` 单独排除在确定性摘要之外。

## 8. 评测结果

### 8.1 全量结果

| 指标 | 分子/分母 | 值 | 验收 |
|---|---:|---:|---|
| Candidate Recall | 2,046,123 / 2,046,123 | 1.000000 | 通过 |
| Candidate Precision | 2,046,123 / 2,134,929 | 0.958403 | 观察值 |
| Candidate truth subset | 248 / 248 查询 | 1.000000 | 通过 |
| Final micro Precision | 2,046,123 / 2,046,123 | 1.000000 | 通过 |
| Final micro Recall | 2,046,123 / 2,046,123 | 1.000000 | 通过 |
| Final micro F1 | — | 1.000000 | 通过 |
| Final macro Precision（排除空真值） | — | 1.000000 | 通过 |
| Final macro Recall（排除空真值） | — | 1.000000 | 通过 |
| Final macro F1（排除空真值） | — | 1.000000 | 通过 |
| ExactSetMatch | 248 / 248 | 1.000000 | 通过 |
| JaccardSetError mean | — | 0.000000 | 通过 |
| CSP | 2,046,123 / 2,046,123 | 1.000000 | 通过 |
| CVR | 0 / 2,046,123 | 0.000000 | 通过 |
| EmptyResultAccuracy | 6 / 6 | 1.000000 | 通过 |
| Full scan 与 Oracle 集合一致 | 248 / 248 | 1.000000 | 仅对照 |
| Candidate reduction mean | — | 0.139142 | 观察值 |

248 条查询中 242 条有非空真值、6 条真值为空；根实现计划状态为 \`OK=246\`、\`UNSAT=2\`。6 条空真值查询均返回空结果。

### 8.2 Top-K

下表中 Recall 分母固定为全部非空真值商品数 2,046,123；Precision 分母严格为 \`K*248\`。\`Recall gap\` 为理论上限减实际值。

| K | Precision@K | Recall@K | 理论 Recall@K | F1@K mean | 理论 F1@K mean | TopKCompleteness | Top-K 顺序完全一致 | Soft nDCG |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 242/248 = 0.975806 | 242/2,046,123 = 0.000118 | 同左 | 0.000261 | 0.000261 | 1.000000 | 248/248 | 1.000000 |
| 3 | 726/744 = 0.975806 | 726/2,046,123 = 0.000355 | 同左 | 0.000784 | 0.000784 | 1.000000 | 248/248 | 1.000000 |
| 5 | 1,210/1,240 = 0.975806 | 1,210/2,046,123 = 0.000591 | 同左 | 0.001306 | 0.001306 | 1.000000 | 248/248 | 1.000000 |
| 10 | 2,420/2,480 = 0.975806 | 2,420/2,046,123 = 0.001183 | 同左 | 0.002609 | 0.002609 | 1.000000 | 248/248 | 1.000000 |
| 20 | 4,840/4,960 = 0.975806 | 4,840/2,046,123 = 0.002365 | 同左 | 0.005206 | 0.005206 | 1.000000 | 248/248 | 1.000000 |

Recall@K 和 F1@K 较小是因为查询平均真值集合很大且 K 被限制为最多 20；它们等于理论截断上限，不表示系统漏召回。

## 9. 回归测试与其他命令

测试命令：

\`\`\`powershell
python -B -m unittest discover -s tests -v
\`\`\`

原始输出摘要：

\`\`\`text
Ran 16 tests in 0.022s

OK
\`\`\`

覆盖内容包括：固定数据哈希、32 锚点、1/2/4/8 查询分层、指标手算、Kleene Missing、嵌套逻辑、全部原子操作符、独立 Oracle 集合、候选包含真值、Soft 不改变成员、Soft 改变排序、原有 TCPR 功能和投影/UNSAT 回归。

旧复杂度基准命令：

\`\`\`powershell
python -B benchmarks\constraint_scaling.py --products 10000 --seed 42
\`\`\`

原始输出：

\`\`\`text
constraints,full_scan_ms,indexed_ms,final_set_precision,jaccard_set_error
1,17.134,14.611,1.000,0.000
2,18.073,20.241,1.000,0.000
4,27.514,36.721,1.000,0.000
8,40.415,36.117,1.000,0.000
16,60.426,60.979,1.000,0.000
\`\`\`

旧基准现在明确把输入 RAM 写成 \`16/32/64 GB\`、约束转换成 \`16*1024/64*1024 MB\`，并将原先容易误解的 \`CSP/CVR\` 列更名为 \`final_set_precision/jaccard_set_error\`；集合一致性仍保留为硬断言。

PDF 风格 CLI Demo：

\`\`\`powershell
$env:PYTHONPATH=(Resolve-Path '.\src').Path
python -B -m tcpr.cli --help
\`\`\`

结果为 \`laptop-b\`（价格 7,999，Soft score 1.0）优先于 \`laptop-c\`（价格 8,999，Soft score 0.0），两项均满足 Hard 条件。

## 10. 失败记录与局部修复

1. 初始生成器列表误含 33 条锚点；测试暴露后删除一条重复边界样本，固定为严格 32 条。
2. 首轮全量评测的无 Soft gain 查询被 nDCG 分支错误记为 0.0443548；修正为“无正 Soft gain 且 Top-K 集合正确时 nDCG=1”，修复后 nDCG@1/3/5/10/20 均为 1。
3. 独立审计覆盖 \`CONTAINS\`/\`SUPERSET\` 多值操作时发现 parser 会把单个多值成员错误包装成嵌套集合；在 \`src/tcpr/parser.py\` 做了局部 canonical member 修复，未改变检索架构。16 项回归测试和两次全量评测均通过。

没有发现候选假阴性、最终 Hard 违规或需要改变架构的关键问题，因此没有进入 PLAN_GAP。

## 11. 局限与后续

当前结论适用于本报告定义的属性语义。尚未评测分布式并发、在线数据漂移、Cross-Encoder、学习型排序和生产级 SLA。后续应补充跨版本回放集、索引构建失败恢复、并发一致性、持久化重启恢复和线上延迟基线。

## 12. 交付入口

- [README.md](../README.md)
- [评测执行器](../benchmarks/retrieval_quality.py)
- [独立生成器与 Oracle](../benchmarks/tcpr_eval_common.py)
- [回归测试](../tests/test_retrieval_quality.py)
- [机器可读汇总](evaluation/retrieval_quality_seed20260817.json)
- [逐查询 JSONL](evaluation/retrieval_quality_seed20260817.jsonl)
