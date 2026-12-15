# Civic Trace · 12345 政务热线工单研判

**同样是路灯不亮，为什么一张工单应转派，另一张需要留办？** 输入诉求、辖区、受理日期及退单情况，工作台会给出建议承办部门，并展示支撑结论的条款、权责清单和检索记录。

这是面向个人作品展示的独立实现。行政区、部门、政策、历史判责和工单全部虚构，不含企业源码、生产接口或真实业务记录。系统只生成建议，不执行派单。

## 快速开始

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

运行 `python -m civic.preview`，可将五张样例的实际结果导出到 `artifacts/preview.html`，方便无服务环境下展示。离线文件只支持样例回放。

## 两分钟演示

| 操作 | 观察点 |
| --- | --- |
| 打开「路灯报修」，展开第一条证据 | 市政养护中心负责公共路灯。命中的子条款有自己的 ID，还能回看含第二条的父文档 |
| 保持描述不变，将辖区改为澄西区 | 同一诉求改由街区设施中心牵头，候选只包含澄西区记录 |
| 将日期改为 2025-12-31，再改为 2026-01-01 | 旧版道路管理所职责与新版分工在日期边界切换 |
| 切换「重复退单」 | 原部门与权责主体一致，第三次退单触发主管复核 |
| 切换「信息不足」或「多项诉求」 | 系统说明需要补充或拆分的原因，停止推荐 |
| 打开「候选排序」「执行记录」「检索评测」 | 对照首轮排序、补检索路径和离线实验结果 |

## 一张工单如何流转

```mermaid
flowchart LR
  A[工单] --> B[诉求解析]
  B -->|单一事项| C[证据检索]
  B -->|歧义或冲突| F[综合判责]
  C --> D[职责匹配]
  D -->|缺少印证且首次检索| E[按事项与来源补检索]
  E --> D
  D -->|证据充分或已补检索| F
  F --> G[建议与引用 / 人工复核]
```

[LangGraph 编排](civic/graph.py) 用共享 State 传递解析结果、候选、证据、轮数和执行记录。四个角色默认由词表、检索工具和规则实现。可选模型参与诉求分类与退单理由核验。程序始终从有效证据读取部门和引文。

- **知识库** · [事项表](data/topics.tsv) 包含 16 类事项及两区职责。[编译器](civic/corpus.py) 生成 136 个片段。按条号拆分政策，保留原文、来源、有效区间和辖区。起止日期均包含在内。
- **召回与排序** · [检索器](civic/search.py) 先限制辖区、日期和可选部门，再对改写查询执行中文单字及双字 BM25 与 32 维 LSA 余弦检索。各路最多取 24 条，以 Σ 1/(60 + rank) 融合。轻量精排将学习到的分值和 RRF 相加，分数没有概率含义。
- **判责门槛** · 初查读前 5 条，缺证据时再按事项和来源查一次。主责条款和权责清单须指向同一部门。历史案例只作参考。退单两次及以上需要主管复核。默认版按部门是否匹配、理由是否缺失分析退单方向，无法核实现场事实。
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

## 训练与评测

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

## 可选模型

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
