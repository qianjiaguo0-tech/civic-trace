# 上海政策检索 · 运行与复现

入口为 [ShanghaiIndex](../civic/sh_kb.py)、[存储适配器](../civic/sh_store.py)、[LangGraph](../civic/shanghai.py)、[训练脚本](../civic/sh_rank.py)。使用合成输入。建议只在本机运行。

## 实测

受理日 2026-12-10，同一批 [100 个问题](../data/shanghai/benchmark.json) 包含 84 条范围内问题、16 条范围外干扰项。改造前基线来自提交 48574cd。下面按每题命中的参考证据比例取平均，每题有 1 至 4 个参考条款。主条款由样本 main 指定。所有检索指标均在首轮计算，排除补查，未将匹配的机构名称计入条款召回。

| 方案 | Recall@5 | Recall@10 | 主条款第一 | MRR@10 | 前五证据齐全 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 旧版 | 79.56% | 82.24% | 38/84 | 0.6122 | 62/84 |
| [新版离线 LSA](results/offline.json) | 94.84% | 97.32% | 61/84 | 0.8363 | 74/84 |
| [新版 pgvector + BGE-M3](results/pg-bge.json) | 95.14% | 99.11% | 63/84 | 0.8524 | 75/84 |
| [新增问题，数据库版](results/challenge.json) | 87.50% | 92.71% | 16/24 | 0.7847 | 19/24 |

回归集的表达参与过词典开发，语料规模小。每次首查按辖区与程序类型过滤后最多 25 条，不能外推到真实万级知识库。数据库版同时增加了 3 条原文和 BGE-M3，表格不能单独证明某个组件的增益。分别用 [sh_eval](../civic/sh_eval.py) 和 [sh_check](../civic/sh_check.py) 复现。没有用题库中的标准条款编号生成检索词。

在 84 条回归题上，数据库版 6 次补查后共有 81 条集齐参考证据。唯一事项识别正确 53 条，输出部门方向 48 条。16 条干扰项均未输出部门方向。评测已给出正确的业务辖区依据，结果不覆盖地域推断能力。

开发完成后另写了 [32 条合成问题](../data/shanghai/challenge.json)，此次未据其结果调整词典或参数。范围内 24 条中 23 条的主条款进入前十，21 条前十证据齐全，11 条唯一事项识别正确，9 条输出方向。8 条范围外均无部门建议。题型和参考标签仍由项目作者设计，缺少业务人员独立盲标。**下一处瓶颈是口语诉求识别。** 需要分开衡量查到证据、识别事项和正确派单。

## 本机数据库

1. 按 [README](../README.md) 安装依赖并使用脚本。首次生成随机数据库凭据。已有 .env 时保留它，需含 CIVIC_DB_PASSWORD。数据库容器仅监听 127.0.0.1:55436，数据保存到 Compose 命名卷。
2. 也可手动执行下列命令。已存在外部数据库时可设置 CIVIC_DATABASE_URL，需预装 vector 扩展或有权限创建。不要提交连接字符串。脚本默认的 Ollama 端点为 127.0.0.1:11434。
3. 测试时用 GET /api/shanghai/demo 查看 storage、encoder、snapshot_id、originals 和 chunks；profile 选择 pg-bge 后，连接失败会报错，没有静默切换。
4. 通过 docker compose stop db 停止本项目的数据库并保留数据卷。退出应用后，关闭该终端或清除 CIVIC_SH_PROFILE 即可切回默认的 JSON + LSA 离线模式。

```powershell
.\scripts\shanghai.ps1 -IndexOnly -FetchPdf
$env:CIVIC_SH_PROFILE="pg-bge"
python -m civic.sh_kb
python -m civic.sh_eval
python -m civic.sh_check
python -m pytest -q tests/test_shanghai.py tests/test_sh_retrieval.py
python -m uvicorn civic.api:app --host 127.0.0.1 --port 8756
```

评测输出在 artifacts/pg-bge，包含逐条排名和汇总。数据库版未导入原文时分块数和分数会变化。Git 只追踪公开摘要、配置、合成数据、轻量排序权重及评测结果。

### 表结构与导入

| 表 | 用途 |
| --- | --- |
| civic_snapshots | 按目录、文件、切片和 BGE 模型摘要生成版本，保存区划与事项配置 |
| civic_parents | 父文件标题、来源、标识，按来源与属地分组 |
| civic_evidence | 条款、机构和区级文件的元数据，以及已解析的条款原文 |
| civic_chunks | 可检索片段和 vector(1024)，关联条款和快照 |

初始化用事务和 advisory lock 防止并发重复导入。JSON 是校验和构建新快照的来源，服务从数据库加载当前版本的证据与角色。BM25 常驻内存，向量检索实时执行带区划、日期、版本和程序条件的余弦距离 SQL。小库走精确扫描。数据库不持久化市民输入、工单或查询向量。

```sql
SELECT version, kind, count(*) AS records, count(article) AS originals
FROM civic_evidence GROUP BY version, kind;
SELECT version, count(*) AS vectors, min(vector_dims(embedding)) AS dims
FROM civic_chunks GROUP BY version;
```

本次有 112 条部门记录、24 条政策摘要、2 条程序摘要、16 条区级文件索引。42 个可检索记录各有摘要向量，另有 12 个原文片段。10 份全国和市级资料中有 9 个链接自动下载返回 403。成功导入[住宅物业规定 PDF](https://static.shcn.gov.cn/cncms/2024/01/08/6bb70b03-bbcd-4cf5-b413-42d13561d2f0.pdf#page=4) 第四、九、十条。其余资料仅用已核对摘要或通知索引。缺原文的上下文不会标成原文。

[导入器](../civic/sh_import.py) 支持带清晰条号边界的 PDF 和 HTML。默认校验上述 PDF 的 SHA-256，仅提取已登记的条款。导入其他文件时先由维护者核对版本、条号、内容与哈希，再执行 `python -m civic.sh_import --file 本地文件 --anchor AIR4 --sha256 已核验哈希`。标题不符、重复条号或缺少下一条边界会停止。非条号文件需要专门处理。更新后重启服务以构建新快照。

### 排名与训练

1. 原问与扩词分别召回。每路按条款去重后再做加权 RRF。原问权重 1、扩词 1.35、向量通道另乘 1.2，平滑常数 24。没有字面重合的候选仍可进入精排。
2. 运行 `python -m civic.sh_rank` 从 12 个事项标题与 16 区生成训练查询。以必需条款为正例，采样 864 组其他事项、368 组同文件难例、32 组错区和 432 组合成过期对照。1,696 为训练对总数，存在跨区复用，不能当作独立工单数。训练八特征的 pairwise logistic 模型并保存到 data/shanghai/ranker.json。此模型与虚构数据实验相互隔离。
3. 可选交叉编码器需要另装 requirements-neural.txt 和本地单 logit 模型。先训练轻量模型生成样本，再运行 `python -m civic.neural 本地模型目录 --pairs artifacts/sh_pairs.jsonl --output artifacts/sh-cross`。将 CIVIC_SH_CROSS 指向训练输出后重启。此次实际分数使用轻量精排，未下载或微调 BGE-Reranker。
4. 前五条进入证据检查。缺证据时按职责与例外扩词重检，回溯首轮靠前的文件。程序补查隔离在房管转派范围内。规则中的必需 ID 用于判定资料是否齐备，补查查询不传目标 ID。引用的 child_id、passage 指示命中的片段，parent_id 标识文件，context 在有原文时给出整条内容，否则展示同源的已收录摘要。
