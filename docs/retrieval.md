# 上海政策检索 · 运行与复现

入口为 [ShanghaiIndex](../civic/sh_kb.py)、[存储适配器](../civic/sh_store.py)、[LangGraph](../civic/shanghai.py)、[训练脚本](../civic/sh_rank.py)。使用合成输入。建议只在本机运行。

最新[元数据筛选与增量检索对照](shanghai.md#元数据筛选与增量更新)单独评估。下文旧版本的数字以当时的代码和快照为准。

## 1.4 版 · 口语识别与排序实测

先在工作台点「口语来电」，或向 /api/shanghai/analyze 提交[这张合成工单](examples/shanghai-voice.json)。该样例出自开发题，展示“快餐铺排风口让窗台积油”如何被识别为餐饮油烟问题。点击「执行记录」查看原话、候选核验说明和证据链。

[解析器](../civic/sh_intent.py) 优先使用受控规则。规则未命中时，检查原文是否明确支持一个业务对象与动作组合，再用 BGE-M3 对事项描述做语义检索。候选必须在前三且相似度不低于 0.48。阈值为开发设置，不能解读成概率。Qwen3:4b 从三个候选和 other 中选择，需提供原文中存在的连续字串。模型与原文条件不一致、缺少唯一候选、格式错误、聊天模型超时都保留人工核实。模型只接收正文和事项描述。即使候选通过，仍要满足辖区、时间窗口与证据检查。该路径仍需要原话中的可识别信号，不能涵盖所有方言和隐含表达。BGE-M3 同时供全文检索使用，整个 Ollama 服务离线时需切离线模式。

与前版 0934628 对照。每题的参考证据覆盖比例先单独计算，再按题取平均。所有 Recall 指标只计算首次检索。分母只含范围内查询。

| 数据与运行版本 | 唯一事项正确 | 输出部门方向 | 前五集齐 | 主条款第一 | Recall@10 |
|---|---:|---:|---:|---:|---:|
| [原版 84 题](results/pg-bge.json) | 53 | 48 | 75 | 63 | 99.11% |
| [新解析与原文 + 线性精排](results/intent-pairwise.json) | 78 | 71 | 77 | 64 | 99.40% |
| [新解析与原文 + 神经精排](results/semantic.json) | 78 | 71 | 80 | 66 | 100% |
| [原版 24 题](results/challenge.json) | 11 | 9 | 19 | 16 | 92.71% |
| [新解析与原文 + 线性精排](results/intent-pairwise-challenge.json) | 22 | 20 | 22 | 19 | 98.96% |
| [新解析与原文 + 神经精排](results/semantic-challenge.json) | 22 | 20 | 22 | 16 | 100% |
| [冻结后另写 12 题](results/holdout.json) | 9 | 8 | 11 | 11 | 100% |

前两组用于开发和模型选择，均不能视为独立盲测。新旧版之间同时修改了解析、原文和排序。比较两个新版本时只更换排序器。下游使用前五条，神经精排在 84 题上多集齐 3 题，24 题持平，但 24 题的主条款置顶少了 3 题。保留线性版本作为对照。预先指定业务地点依据使任务更简单，且单次检索只有 25 条可选记录。模型输出可能因运行环境而有变化。

[冻结后样本](../data/shanghai/holdout.json) 另含 12 条范围外干扰问题，无一获得部门建议。范围内漏识别的 3 条分别涉及烤串店油烟、工厂欠薪、商店退鞋。这些例子说明能召回证据也可能因对象表达不足而无法给出方向。样本均为作者编写，缺少外部复核和真实热线数据，结果不等于实际判责准确率。

### 训练和对照

当前 pg-bge 演示默认用 [职责边界二阶段模型](boundary.md)。下方 1,696 对实验对应基础 MLP。复现历史基线时先设 `$env:CIVIC_SH_RANK="semantic"`。离线模式仍使用线性排序器。

数据库模式加载 [9 → 12 → 1 的小型排序网络](../civic/sh_semantic.py)。保留 BGE-M3 编码器权重不变，在原 8 个特征中加入摘要的向量余弦相似度，使用同一批 1,696 组困难样本对训练。模型文件在 [semantic_ranker.json](../data/shanghai/semantic_ranker.json)。BGE-Reranker-v2-m3 未进行微调。执行以下命令需先启动数据库与 Ollama，准备好 bge-m3、qwen3:4b 和原文。

```powershell
$env:CIVIC_SH_PROFILE="pg-bge"
python -m civic.sh_rank
python -m civic.sh_semantic
python -m civic.sh_eval
python -m civic.sh_check
python -m civic.sh_check --set holdout
```

如需对照，把 CIVIC_SH_RANK 设为 pairwise 后重跑。将 CIVIC_SH_INTENT 设为 rules 可单独关闭 Qwen3 回退。CIVIC_SH_CROSS 若已设置，则外部排序器优先，复现前请取消该设置。评测输出位于 artifacts/pg-bge，同名文件会更新。Git 中保留每个版本的实测摘要。

## 1.3 版历史基线

受理日 2026-12-10，同一批 [100 个问题](../data/shanghai/benchmark.json) 包含 84 条范围内问题、16 条范围外干扰项。改造前基线来自提交 48574cd。下面按每题命中的参考证据比例取平均，每题有 1 至 4 个参考条款。主条款由样本 main 指定。所有检索指标均在首轮计算，排除补查，未将匹配的机构名称计入条款召回。

| 方案 | Recall@5 | Recall@10 | 主条款第一 | MRR@10 | 前五证据齐全 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 旧版 | 79.56% | 82.24% | 38/84 | 0.6122 | 62/84 |
| [新版离线 LSA](results/offline.json) | 94.84% | 97.32% | 61/84 | 0.8363 | 74/84 |
| [新版 pgvector + BGE-M3](results/pg-bge.json) | 95.14% | 99.11% | 63/84 | 0.8524 | 75/84 |
| [新增问题，数据库版](results/challenge.json) | 87.50% | 92.71% | 16/24 | 0.7847 | 19/24 |

回归集的表达参与过词典开发，语料规模小。每次首查按辖区与程序类型过滤后最多 25 条，不能外推到真实万级知识库。数据库版同时增加了 3 条原文和 BGE-M3，表格不能单独证明某个组件的增益。分别用 [sh_eval](../civic/sh_eval.py) 和 [sh_check](../civic/sh_check.py) 复现。没有用题库中的标准条款编号生成检索词。

在 84 条回归题上，数据库版 6 次补查后共有 81 条集齐参考证据。唯一事项识别正确 53 条，输出部门方向 48 条。16 条干扰项均未输出部门方向。评测已给出正确的业务辖区依据，结果不覆盖地域推断能力。

开发完成后另写了 [32 条合成问题](../data/shanghai/challenge.json)，在当时未据其结果调参，1.4 版已用作开发题。范围内 24 条中 23 条的主条款进入前十，21 条前十证据齐全，11 条唯一事项识别正确，9 条输出方向。8 条范围外均无部门建议。题型和参考标签仍由项目作者设计，缺少业务人员独立盲标。**下一处瓶颈是口语诉求识别。** 需要分开衡量查到证据、识别事项和正确派单。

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

当前快照含 112 条部门记录、27 条政策摘要（含 3 条历史版）、2 条程序摘要、16 条区级文件索引。45 个摘要向量，加上 23 个原文片段，共 68 个 1024 维向量。通过 [SHA-256 来源表](../data/shanghai/sources.json) 导入[住宅物业规定](https://static.shcn.gov.cn/cncms/2024/01/08/6bb70b03-bbcd-4cf5-b413-42d13561d2f0.pdf#page=4)第四、九、十条、[劳动保障监察条例](https://xzfg.moj.gov.cn/law/download?LawID=128&t=1794542833478&type=pdf)第十一、十三条、[市场监督管理投诉举报处理办法](https://www.jingyuan.gov.cn/cms_files/filemanager/947189616/attach/20263/4f8abef090cc455e8d4b344e6fd2b7e0.pdf?fileName=%E5%B8%82%E5%9C%BA%E7%9B%91%E7%9D%A3%E7%AE%A1%E7%90%86%E6%8A%95%E8%AF%89%E4%B8%BE%E6%8A%A5%E5%A4%84%E7%90%86%E5%8A%9E%E6%B3%95.pdf)第三、十三、二十九条。第十一条的定位指向其中第六项，展示时保留整条。其中住宅物业原文仅限 2026-10-31 及以前的覆盖日期。其余 37 条是摘要或索引。运行 `python -m civic.sh_import --all` 验证全部登记源，整批成功后才替换原文缓存，失败时沿用原缓存。

[导入器](../civic/sh_import.py) 支持带清晰条号边界的 PDF 和 HTML。默认校验上述 PDF 的 SHA-256，仅提取已登记的条款。导入其他文件时先由维护者核对版本、条号、内容与哈希，再执行 `python -m civic.sh_import --file 本地文件 --anchor AIR4 --sha256 已核验哈希`。标题不符、重复条号或缺少下一条边界会停止。非条号文件需要专门处理。更新本地文件后，下次请求自动校验并加载新快照。

### 排名与训练

1. 原问与扩词分别召回。每路按条款去重后再做加权 RRF。原问权重 1、扩词 1.35、向量通道另乘 1.2，平滑常数 24。没有字面重合的候选仍可进入精排。
2. 运行 `python -m civic.sh_rank` 从 12 个事项标题与 16 区生成训练查询。以必需条款为正例，采样 864 组其他事项、368 组同文件难例、32 组错区和 432 组合成过期对照。1,696 为训练对总数，存在跨区复用，不能当作独立工单数。训练八特征的 pairwise logistic 模型并保存到 data/shanghai/ranker.json。此模型与虚构数据实验相互隔离。
3. 可选交叉编码器需要另装 requirements-neural.txt 和本地单 logit 模型。先训练轻量模型生成样本，再运行 `python -m civic.neural 本地模型目录 --pairs artifacts/sh_pairs.jsonl --output artifacts/sh-cross`。将 CIVIC_SH_CROSS 指向训练输出后重启。1.3 版实测使用线性精排，未下载或微调 BGE-Reranker。
4. 前五条进入证据检查。缺证据时按职责与例外扩词重检，回溯首轮靠前的文件。程序补查隔离在房管转派范围内。规则中的必需 ID 用于判定资料是否齐备，补查查询不传目标 ID。引用的 child_id、passage 指示命中的片段，parent_id 标识文件，context 在有原文时给出整条内容，否则展示同源的已收录摘要。
