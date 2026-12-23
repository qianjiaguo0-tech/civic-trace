# Civic Trace · 12345 政务热线工单研判

**一张热线工单需要哪些证据，才能确定谁来承办？** 输入诉求、辖区、具体地点和受理日期，工作台先检索政策，再匹配部门职责。审核退单时，还可以查看综合判责节点为什么发起补查、找到了哪些证据。

默认页面使用上海公开资料和合成工单，面向坐席提供有出处的核实方向。独立实现，不含企业源码、真实工单或内部派单规则。项目另有一套独立的虚构数据用于训练与回归实验。

## 上海试点

[职责边界困难负样本实验](docs/boundary.md) · [下载离线复核页](docs/results/boundary-v1/index.html) · [运行报告](docs/results/boundary-v1/report.json)

上海 pg-bge 演示默认使用[职责边界 MLP](data/shanghai/boundary_ranker.json)。先用 1,696 对旧样本训练基础模型，再用 228 对合成边界样本更新权重，45 对选参数，50 对测试。样本尚未双审。可查看[训练代码](civic/sh_boundary_train.py)、[27 组参数与测试结果](docs/results/boundary-v1/comparison.json)及[工作台同快照对照](docs/results/boundary-v1/workbench.json)。

运行 `python -m civic.sh_boundary_train` 可离线复现第二阶段。测试集主条款第一仍为 15/17。工作台常规题主条款第一由 65/84 增到 66/84，挑战集 Recall@5 由 98.96% 降至 97.92%。这些数据只用于演示和开发。设 `CIVIC_SH_RANK=semantic` 后重启可回到原 MLP。

[工作台](http://127.0.0.1:8756/) · [上海 Agent 的 State、接口与数据维护](docs/shanghai.md) · [标准工单](docs/examples/shanghai-ticket.json) · [政策与条款](data/shanghai/policies.json) · [16 区部门出处](data/shanghai/directory.json)

- 16 区 × 7 个职责方向。112 条机构映射包含合署挂牌与公开简称，数量按区和角色统计。
- 支持街镇联动选择、门牌或地标录入和地点冲突核查。推荐结果分别展示工单地点与部门的办公、联系或信息公开地址，可点击核对来源。演示门牌为虚构，办理窗口需另行确认。
- 收录 26 条全国和市级摘要、3 条物业修订版摘要和 16 条区级招生文件索引。11 类事项支持核实建议，另有夜间施工噪声查处的人工复核路径。
- 已核对的受理日窗口为 2026-08-15 至 2026-12-16。窗口后至上海当日仍可查参考资料，须人工核验，不输出建议部门。请勿使用含个人信息的真实工单。

| 尝试操作 | 核对结果 |
| --- | --- |
| 选「餐饮油烟」，展开「查看标准工单 JSON」 | 首次工单的原部门与理由为空，查看原问和扩词召回及证据来源 |
| 选「小学入学」，将虹口区改为嘉定区，重新研判 | 区级招生文件、部门名录和行政区代码一同切换 |
| 对比徐汇「施工证明」与「噪声查处」 | 证明核发与查处权限分开判断，缺指定执法依据时保留人工核实 |
| 选「退单复核」，再将工单来源改成「普通」 | 只有市房管局转派的对应工单会补查该系统的办理规范 |
| 在「餐饮油烟」点「按职责与分类查政策」，选市场监管、餐饮大气、地方政府规章后检索 | 只展示带市场监管相关标签的 AIR4、AIR7。协同标签不代表主责 |
| 选「部门与事项」 | 切换 16 区并查看每个角色的来源链接和支持范围 |

## PostgreSQL 与 BGE-M3 模式

[检索设计、启动与实测](docs/retrieval.md) · [元数据检索实测](docs/results/metadata.json) · [关闭加分对照](docs/results/metadata-no-boost.json) · [冻结后测试](docs/results/holdout.json)

在 Windows 上启动 Docker Desktop 和 Ollama，建议在 Python 3.10 或 3.11 虚拟环境执行。服务仅在本机使用，数据库密码保存在不纳入 Git 的 .env 中。

```powershell
python -m pip install -r requirements-shanghai.txt
ollama pull bge-m3
ollama pull qwen3:4b
.\scripts\shanghai.ps1 -FetchPdf
```

选择「口语来电」可以看到 BGE-M3、Qwen3 和原话核验如何处理规则未识别的工单。数据库版默认使用基于冻结向量训练的神经排序网络。当前 45 条记录中，8 条有完整条文，其中 3 条物业原文仅用于历史日期。其他 37 条提供摘要或文件索引。

脚本拉起 PostgreSQL 16，准备 pgvector 数据与向量，启动 8756 工作台。首次 PDF 下载失败时可去掉 -FetchPdf 运行摘要版。界面会显示实际后端。前五条用于初次职责核验。展开证据卡片可检查对应原文条款或同文件摘要。

## 开发文档

| 开发任务 | 从这里开始 |
| --- | --- |
| 理解四个 Agent 如何交接数据 | [共享 State 的 12 个字段与节点读写约定](docs/agent-state.md) · [重复退单的八步更新](docs/examples/state-steps.json) |
| 接入工单、检索和演示接口 | [HTTP 接口、内部 Python 方法与模型适配器](docs/api.md) · [六个联调请求](docs/requests.http) |
| 导入接口定义或核对返回值 | [OpenAPI 3.1](docs/openapi.json) · [首次派单](docs/examples/dispatch.json) · [重复退单](docs/examples/repeat.json) · [人工复核](docs/examples/unclear.json) |

## 快速开始 · 不依赖数据库的离线模式

使用 Python 3.10 或 3.11。默认模式在安装依赖后可离线运行，无需 GPU、密钥或外部数据库。在仓库根目录的 PowerShell 中执行

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn civic.api:app --host 127.0.0.1 --port 8756
```

进入 [工作台](http://127.0.0.1:8756/) 或 [接口文档](http://127.0.0.1:8756/docs)。macOS 和 Linux 将上面的解释器路径换成 `.venv/bin/python`。以下命令中的 `python` 指安装了项目依赖的解释器。

也可用 Docker 运行

```sh
docker build -t civic-trace .
docker run --rm -p 127.0.0.1:8756:8000 civic-trace
```

运行 `python -m civic.preview`，可将当前模式的上海样例的实际结果导出到 `artifacts/preview.html`，方便无服务环境下展示。离线文件只支持样例回放。

## 虚构数据实验与训练

以下章节仅适用于[虚构数据工作台](http://127.0.0.1:8756/?mode=demo)和原有的三个 `/api` 接口。上海试点使用独立语料、规则和 `/api/shanghai` 命名空间。此处实验指标不能外推到上海。

### 两分钟演示

| 操作 | 观察点 |
| --- | --- |
| 打开「首次派单」，展开「查看标准工单 JSON」 | 原部门、退单理由为空，退单次数为零。系统先查政策，再提出承办建议 |
| 打开「路灯报修」，展开第一条证据 | 市政养护中心负责公共路灯。命中的子条款有自己的 ID，还能回看含第二条的父文档 |
| 保持描述不变，将辖区改为澄西区 | 同一诉求改由街区设施中心牵头，候选只包含澄西区记录 |
| 将日期改为 2025-12-31，再改为 2026-01-01 | 旧版道路管理所职责与新版分工在日期边界切换 |
| 切换「重复退单」，打开「执行记录」 | 默认模型先查施工噪声政策，再由职责匹配补查权责清单，最后由综合判责补查历史案例。重复退单交主管复核 |
| 切换「信息不足」或「多项诉求」 | 系统说明需要补充或拆分的原因，停止推荐 |
| 打开「候选排序」「执行记录」「检索评测」 | 对照首轮排序、补检索路径和离线实验结果 |

### 一张工单如何流转

```mermaid
flowchart TD
  A[工单] --> B[诉求解析]
  B -->|单一事项| C[政策证据检索]
  B -->|歧义或冲突| F[综合判责]
  C -->|首查或职责补查完成| D[职责匹配]
  D -->|缺主责依据或部门冲突| C
  D -->|匹配完成或仍无法确认| F
  F -->|退单复核缺处置条款或案例| C
  C -->|判责补查完成| F
  F -->|完成或达到上限| G[建议与引用 / 人工复核]
```

[LangGraph 编排](civic/graph.py) 中只有一个[政策证据检索节点](civic/evidence.py)。四个角色默认由词表、检索工具和规则实现。可选模型参与诉求分类与退单理由核验。程序始终从有效证据读取部门和引文。

| 发起节点 | 何时检索 | 检索结果交给 |
| --- | --- | --- |
| 诉求解析 `parse` | 能识别单一事项时，用诉求和事项名首查，保留辖区与日期约束，避免由原承办部门或退单理由预先限定责任主体 | 职责匹配 |
| 职责匹配 `match` | 缺主责条款或权责清单时只查缺项。出现部门冲突时重查两类资料 | 职责匹配 |
| 综合判责 `judge` | 审核退单时缺处置条款，或重复退单时缺同类案例。补查词包含已匹配部门和退单理由 | 综合判责 |

**最多三轮检索**，包括首查和每个下游节点各一次按需补查。一轮可以有多个查询。每轮沿用工单辖区和受理日期，补查还限定事项和来源，证据按 ID 去重。缺少地点、原部门或退单理由等工单事实时，由人工补充。默认策略下，补查后主责依据仍冲突、缺失或无法核实处置条款时会交人工复核。历史案例仅供参考，不能单独确定责任部门。

`POST /api/analyze` 的 `trace` 按顺序记录节点，`rounds` 记录各轮的发起方 `requester`、原因 `reason`、补查目标 `targets`、查询与新增证据 ID `queries`、返回节点 `return_to`。首轮排序 `ranking` 和最终引用 `citations` 分开返回。见[回调测试](tests/test_callbacks.py)。

- **知识库** · [事项表](data/topics.tsv) 包含 16 类事项及两区职责。[编译器](civic/corpus.py) 生成 136 个片段。按条号拆分政策，保留原文、来源、有效区间和辖区。起止日期均包含在内。
- **召回与排序** · [检索器](civic/search.py) 先限制辖区、日期和可选部门，再对改写查询执行中文单字及双字 BM25 与 32 维 LSA 余弦检索。各路最多取 24 条，以 Σ 1/(60 + rank) 融合。轻量精排将学习到的分值和 RRF 相加，分数没有概率含义。
- **判责门槛** · 初查读前 5 条。主责条款和权责清单须指向同一部门。退单两次及以上需要主管复核。默认版按部门是否匹配、理由是否缺失和证据是否齐全分析退单方向，无法核实现场事实。
- **替换数据** · `POST /api/analyze` 接受单张工单，`GET /api/search` 支持部门过滤。接入其他授权语料时可通过 `Index(docs=...)` 传入 Chunk 对象，同时调整事项表、辖区枚举和主责条款判定。当前示例约定第一条是主责条款，第二条是处置流程。

```python
import httpx

ticket = {
    "text": "云杉路路灯一周没亮了",
    "district": "澄东区", "date": "2026-10-16",
    "department": "物业服务中心", "returns": 1,
    "reason": "该路段在小区物业范围外"
}
r = httpx.post("http://127.0.0.1:8756/api/analyze", json=ticket, timeout=30)
r.raise_for_status()
print(r.json()["verdict"], [d["id"] for d in r.json()["citations"]])
```

### 训练与评测

```sh
python -m civic.experiment train
python -m civic.experiment eval
python -m pip install pytest
python -m pytest -q
```

[训练程序](civic/experiment.py) 从未过滤的召回池挖掘 109 个困难负样本对，涵盖同事项跨辖区、失效版本、同部门不同职责及相似事项。输出 `artifacts/pairs.jsonl`。轻量模型额外加入同事项不同来源样本，以成对逻辑损失学习 8 个特征的权重。用开发集 MRR 在 3 个学习率与 3 个 L2 系数之间选择，权重保存在 [ranker.json](data/ranker.json)。

[查询集](data/queries.tsv) 按表述划分训练、开发、测试。每组 16 种表述各套用两个区，共 32 条。每条只标注一条主责政策 P1，故 Recall@K 等于前 K 命中率。MRR 在最终前 24 条内计算，未命中计 0。[默认离线实测](data/metrics.json) 如下。

| 方法 | Recall@1 | Recall@5 | Recall@10 | MRR |
| --- | ---: | ---: | ---: | ---: |
| BM25 | 6.25% | 31.25% | 56.25% | 0.1847 |
| LSA | 6.25% | 37.50% | 71.88% | 0.2325 |
| 双路 RRF | 6.25% | 37.50% | 65.62% | 0.2099 |
| 改写 + 双路 RRF | 0% | 87.50% | 90.62% | 0.3782 |
| 改写 + 双路 RRF + 轻量精排 | 87.50% | 93.75% | 100% | 0.9006 |

**如何理解这些数字**　融合在本组数据上没有超过单独 LSA 的 Recall@10。改写后更易找对事项，但权责清单往往排在政策之前，导致首位主责条款命中率很低。精排显式学习了来源和条号偏好。人工词表与测试表述有重合，合成文档格式固定，两个区重复使用同一组问法。该实验仅用于检索回归，无法推断真实热线的判责正确率或生产召回率。

### 可选模型

默认设置不发送网络推理请求。以下选项均独立生效，改变配置后重启服务。

**向量编码与 Cross-Encoder 微调**　安装 `python -m pip install -r requirements-neural.txt`。先执行默认训练生成样本对，再使用本地 SentenceTransformer 目录和输出单个 logit 的序列分类模型。以下路径需换成本机模型目录。

```powershell
python -m civic.neural ./models/base-reranker --epochs 2 --batch 4 --lr 0.00002
$env:CIVIC_CROSS = "./artifacts/cross"
$env:CIVIC_ENCODER = "./models/encoder"
python -m civic.experiment eval
```

[神经精排](civic/neural.py) 联合编码带辖区、日期的查询与条款，最小化 softplus(负例分数 − 正例分数)。训练输出目录须为空缺路径。自定义模型评测保存至 `artifacts/metrics.json`，页面展示的仍是默认离线基准。仓库不分发预训练权重。

**对话模型**　设置 `CIVIC_CHAT_URL` 为兼容 Chat Completions 的完整接口地址、`CIVIC_CHAT_MODEL` 为模型名，按需设置 `CIVIC_CHAT_KEY`。[结构化调用](civic/llm.py) 只接受目录内事项及所给证据 ID。超时、无效 JSON、引文不符或与词表冲突时转人工。启用后诉求、退单理由和相关证据可能传给配置的服务，请仅使用合成数据。

本项目是本地教学演示，未配置身份认证、生产数据治理或真实政务系统连接。请勿直接暴露在公网。
