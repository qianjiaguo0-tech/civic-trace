# Civic Trace 开发接口手册

> 本页说明虚构数据实验。默认工作台请查阅[上海版的 State、工单、接口和数据维护](shanghai.md)。

版本 1.2.0　·　[Agent 共享 State](agent-state.md)　·　[OpenAPI 3.1 文件](openapi.json)　·　[可执行请求集](requests.http)　·　[启动方法](../README.md)

本地地址为 `http://127.0.0.1:8756`。本项目演示虚构的政务工单，不连接真实热线平台。业务接口同步返回 JSON，无登录、鉴权、持久化工单或自动派单功能。请只在本机使用合成数据。

## 1. 按开发任务选择入口

| 需要做什么 | 调用入口 | 成功响应 |
| --- | --- | --- |
| 研判一张工单，查看节点调用、补查和最终建议 | [POST /api/analyze](#analyze) | `AnalysisResult` |
| 单独看检索器的候选及分数 | [GET /api/search](#search) | `Evidence[]` |
| 加载样例、行政区、部门和离线评测 | [GET /api/demo](#demo) | `DemoResult` |
| 在 Python 中观察节点或调用检索工具 | [内部开发接口](#internal) | Python 对象或状态更新 |

[Swagger UI](http://127.0.0.1:8756/docs) 可选择请求示例执行。[ReDoc](http://127.0.0.1:8756/redoc) 用于查看模型。[在线规范](http://127.0.0.1:8756/openapi.json) 可导入接口调试工具。四个 Agent 通过进程内 State 传值，没有四个独立的 HTTP 路由。

**首次联调**　先运行后端。以下 Python 代码会获取一张样例、移除界面标签、提交研判，再列出每轮补查的发起方和新增证据。

```python
import httpx

with httpx.Client(base_url="http://127.0.0.1:8756", timeout=60) as client:
    demo = client.get("/api/demo").raise_for_status().json()
    item = next(t for t in demo["examples"] if t["label"] == "重复退单")
    ticket = {k: v for k, v in item.items() if k != "label"}
    result = client.post("/api/analyze", json=ticket).raise_for_status().json()
    print(result["manual"], result["verdict"], result["department"])
    for step in result["rounds"]:
        ids = [i for q in step["queries"] for i in q["added_ids"]]
        print(step["round"], step["requester"], step["return_to"], ids)
```

<a id="analyze"></a>
## 2. POST /api/analyze · 单张工单研判

请求头使用 `Content-Type: application/json`。请求体直接传 Ticket 对象，不加 `ticket` 或 `request` 外层。示例文件里的 `request` 和 `response` 仅用于一起保存输入与输出。

<a id="ticket"></a>
### 2.1 输入 Ticket

| JSON 字段 | 类型 | 必填 | 约束与用途 |
| --- | --- | --- | --- |
| `text` | string | 是 | 去除首尾空白后 2–800 个字符，填写原始诉求 |
| `district` | string | 是 | 演示辖区只接受 `澄东区`、`澄西区` |
| `date` | string | 是 | 受理日期，使用 `YYYY-MM-DD`，按此日期过滤证据 |
| `department` | string | 否 | 原承办部门，最多 40 字，默认 `""`。匹配时使用部门全名 |
| `reason` | string | 否 | 原承办部门提供的退单理由，最多 240 字，默认 `""` |
| `returns` | integer | 否 | 0–99，默认 0。达到 2 时标记重复退单 |

可选字段传空字符串或省略，次数传整数或省略。不要传 `null`。当前模型禁止额外字段，例如 `label`、`ticket_id`、`status`、`return_records`。如上游有工单号，应在调用方保留对应关系。当前请求可传次数与一条退单理由，未接收完整流转历史。

**首次派单**　最小请求只需要三个字段。[查看请求及完整响应](examples/dispatch.json)

```json
{
  "text": "云杉路的路灯不亮了。",
  "district": "澄东区",
  "date": "2026-10-16"
}
```

**重复退单**　原部门提出退单申请，系统核对其与政策职责是否一致。[查看请求及完整响应](examples/repeat.json)

```json
{
  "text": "新桥工地每天半夜打桩，声音很大，附近居民没法休息。",
  "district": "澄西区",
  "date": "2026-10-16",
  "department": "建设管理中心",
  "reason": "属于噪声，建议转其他部门。",
  "returns": 3
}
```

**字段组合如何影响分支**　下表假设诉求明确且主责条款与清单已匹配。歧义或职责证据不足优先转人工。

| 条件 | 处理方式 |
| --- | --- |
| 退单次数为 0，理由为空，原部门为空 | 首次派单，返回“建议派单” |
| 退单次数为 0，理由为空，提供了原部门 | 与匹配部门一致则“建议留办”，否则“建议转派” |
| 退单次数大于 0 **或** 理由非空 | 进入退单复核。原部门或理由缺失则转人工 |
| 退单复核且资料齐全 | 核对处置条款。依据充分时，原部门与匹配部门一致则“退单依据不足”，不同则“退单方向合理” |
| 退单次数至少为 2 | 再检查同类案例，无论建议如何均标记 `manual=true` |

默认规则只核对部门、字段和证据，不能验证现场事实。启用可选对话模型后，还会判断理由是否属于职责范围争议。结论始终是建议。

<a id="analysis"></a>
### 2.2 响应 AnalysisResult

HTTP 200 返回以下 12 个顶层字段。建议调用方**先读 `manual`，再展示 `verdict` 和 `department`**。例如，重复退单样例同时返回“退单依据不足”和 `manual=true`。

| 字段 | JSON 类型 | 说明 |
| --- | --- | --- |
| `verdict` | string | 建议派单、建议留办、建议转派、退单依据不足、退单方向合理、人工复核 |
| `department` | string 或 null | 推荐部门。无法确认主责时为 null，已有匹配但仍需人工审核时可能非空 |
| `explanation` | string | 依据摘要、待核实事项或人工复核原因 |
| `manual` | boolean | 是否需要人工复核 |
| `repeated` | boolean | 等价于输入的 `returns >= 2` |
| `topics` | string[] | 事项中文名称。内部图使用编号，接口转换为名称 |
| `query` | string | 初始查询文本。出现文本不能证明检索已执行 |
| `attempts` | integer | 检索轮数 0–3，等于 `rounds.length`，与退单次数无关 |
| `rounds` | RetrievalRound[] | 含发起方、检索原因、目标、辖区、日期、查询、新增 ID 和返回节点 |
| `trace` | TraceEntry[] | 实际执行顺序。一次检索、一次匹配分别对应一步 |
| `citations` | Evidence[] | 用于说明本次建议的引用，可能来自补查 |
| `ranking` | Evidence[] | 首轮前 10 条，跳过检索或未召回时为空 |

[轮次与节点字段](agent-state.md#rounds) 中描述了 `rounds` 和 `trace` 的嵌套结构。公共响应不含内部 `hits` 全量对象。按 `id` 关联引用与 `added_ids`，不要假设所有新增 ID 都能在最终引用或首轮前十中找到。

**信息不足时仍返回 200**。以下为[此示例](examples/unclear.json)的完整响应，`attempts=0` 表示直接进入人工复核。

```json
{
  "verdict": "人工复核",
  "department": null,
  "explanation": "无法确定具体事项，请补充地点、设施类型或干扰来源。",
  "manual": true,
  "repeated": false,
  "trace": [
    {"node": "诉求解析", "detail": "事项待确认"},
    {"node": "综合判责", "detail": "人工复核", "action": "finish"}
  ],
  "query": "家门口太吵了，晚上睡不着，请帮忙。",
  "topics": [],
  "attempts": 0,
  "rounds": [],
  "citations": [],
  "ranking": []
}
```

<a id="search"></a>
## 3. GET /api/search · 独立检索

用于排查召回、过滤与排序。传 URL 查询参数，客户端按 UTF-8 编码。接口调用一次 `Index.search`，不运行解析、职责匹配、补查或判责。

| 参数 | 必填 | 约束 |
| --- | --- | --- |
| `day` | 是 | 适用日期 `YYYY-MM-DD`。注意研判接口使用 `date` |
| `district` | 是 | 澄东区或澄西区 |
| `q` | 是 | 检索文本，1–800 字符 |
| `department` | 否 | 默认空字符串。填写后按部门全名精确过滤，最多 40 字 |
| `limit` | 否 | 1–24，默认 10。影响两路召回深度和最终条数，修改后结果顺序可能改变 |

```python
import httpx

params = {"q": "路灯", "district": "澄东区", "day": "2026-10-16", "limit": 1}
r = httpx.get("http://127.0.0.1:8756/api/search", params=params, timeout=30)
print(r.raise_for_status().json())
```

HTTP 200 直接返回数组，未命中时返回 `[]`。[查看实测参数与响应](examples/search.json)。本例的首条是权责清单，不能据此单独做出判责建议。

<a id="evidence"></a>
### 3.1 三处共用的 Evidence 结构

适用于搜索结果、研判响应的 `ranking[]` 与 `citations[]`。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | string | 片段唯一标识，如 `E-01-2026-D1`，按完整字符串关联 |
| `source` | string | 文档名称与版本 |
| `kind` | string | P 政策、D 权责清单、H 历史判责案例 |
| `topic` | string | 事项编号，如 `"01"`，保留前导零 |
| `district` | string | 证据适用辖区 |
| `department` | string | 该记录所指部门 |
| `start`、`end` | string | 生效和结束日期，首尾均包含在内 |
| `quote` | string | 命中的子片段原文 |
| `parent` | string | 父文档全文，用于查看上下文 |
| `bm25`、`dense` | integer 或 null | 从 1 开始的关键词、向量检索名次。该路未入榜时为 null |
| `rrf` | number | 两路名次融合分数 |
| `score` | number | 精排分值加 RRF 分数，仅在同一查询内比较，不能解释为置信概率 |

<a id="demo"></a>
## 4. GET /api/demo · 演示数据与配置

无需参数。[查看实际响应](examples/demo.json)。HTTP 200 返回一个对象。

| 字段 | 类型 | 内容 |
| --- | --- | --- |
| `examples` | DemoTicket[] | 六个样例，每项为 Ticket 加上界面用的 `label`。提交前移除该键 |
| `departments` | string[] | 跨版本部门全集，用于填充选项，不代表某日某区全部适用 |
| `regions` | string[] | 支持的辖区 |
| `count` | integer | 片段总数，当前示例为 136 |
| `encoder`、`ranker` | string | 当前编码器与排序器。分别为 LSA 或 Transformer、Pairwise 或 Cross-Encoder |
| `benchmark` | object | 默认离线基准，含 `queries, candidate_cutoff, encoder, ranker, scores`。切换模型后不会即时重算 |
| `benchmark.scores` | object | 按 bm25、dense、rrf、rewrite、rank 分组，每组含 Recall@1、Recall@5、Recall@10、MRR 四个数值 |

## 5. 错误处理

| 现象 | 调用方处理 |
| --- | --- |
| HTTP 422 | 请求校验失败。检查 `detail[].loc` 的位置、`type` 的错误类型和 `msg` 的提示，修正后再请求 |
| HTTP 200 且 `manual=true` | 已得业务结果，提交坐席或主管复核。不要当成网络故障重试 |
| HTTP 200 且搜索结果为 `[]` | 检查日期、辖区、部门全名与查询词。无适用证据时保留空结果 |
| 网络超时或 HTTP 5xx | 记录失败，检查服务、模型文件和配置。没有可依赖的业务结论，错误体不保证为 JSON |

例如，提交合法工单时额外附带 `"ticket_id": "X-1"`，会得到以下 422 响应。错误体有可能包含原始输入，应避免记录真实个人信息。

```json
{
  "detail": [{
    "type": "extra_forbidden",
    "loc": ["body", "ticket_id"],
    "msg": "Extra inputs are not permitted",
    "input": "X-1"
  }]
}
```

<a id="internal"></a>
## 6. 内部开发接口

以下是当前仓库的 Python 调用方式，接入网页只需使用前述 HTTP 接口。

| 函数及文件 | 输入 | 返回值和调用时机 |
| --- | --- | --- |
| [engine()](../civic/api.py) | 无 | 缓存的 `(Index, compiled_graph)`。修改语料或模型配置后重启服务 |
| [build(index)](../civic/graph.py) | 检索索引 | 编译后的 LangGraph，可传入定制索引进行测试 |
| [analyze(graph, ticket)](../civic/graph.py) | 编译图、Ticket 实例 | 返回与 HTTP 研判结果一致的字典。内部全量状态用 `graph.invoke({"ticket": ticket})` 获取 |
| [detect(text)、rewrite(text)](../civic/corpus.py) | 诉求字符串 | 依次提供事项编号数组及扩展查询文本 |
| [role(doc)](../civic/evidence.py) | 单个证据字典 | 返回 mandate、duty、procedure、history 或 None。示例按政策条号与来源识别 |
| [retrieve_evidence](../civic/evidence.py) | 见下方签名 | 返回三元组，由图中的 `retrieve` 节点负责写回 State |
| [Index.search](../civic/search.py) | 见下方签名 | 返回候选字典列表。默认执行混合召回、改写与精排 |

```python
hits, ranking, record = retrieve_evidence(
    index, ticket, topic, request, prior, initial_query=query, department=""
)

rows = index.search(
    text,
    region,
    day,
    dept="",
    mode="rank",
    limit=24,
    kind=None,
    topic=None,
    expand_query=True,
)
```

- `topic` 为编号字符串，`request` 为 [EvidenceRequest](agent-state.md#request)，`prior` 为旧证据池。首查传空列表。判责补查的 `department` 是已匹配的部门，用作查询词。
- 返回的 `hits` 已按 ID 合并。补查时局部返回值 `ranking=[]`，图节点保留旧排名。图节点为 `record` 加上 `round` 后再写入 `rounds`。
- `Index.search` 中 `day` 为 ISO 日期字符串，`dept` 为精确过滤条件，`kind` 和 `topic` 限定资料类型与事项。可用模式为 `bm25, dense, rrf, rewrite, rank`。图内查询已完成构造，调用时传 `expand_query=False`。HTTP 搜索仅公开上表列出的五个参数。

### 6.1 可选对话模型适配器

默认本地流程不调用对话模型。配置 `CIVIC_CHAT_URL` 后，[llm.py](../civic/llm.py) 向该完整地址发出 POST，使用 `CIVIC_CHAT_MODEL`、`temperature=0` 和 `messages`，可选 `CIVIC_CHAT_KEY` 作为 Bearer 凭证。超时配置为 20 秒。模型返回的 `choices[0].message.content` 需要是能解析为以下结构的 JSON 字符串。

| 调用 | 输入给模型的数据 | 输出约定 |
| --- | --- | --- |
| `classify(text)` | 事项目录与诉求文本 | 如 `{"topics":["03"]}`。最多 4 个编号，检查目录并去重。只有单一明确事项继续检索 |
| `review(ticket, matched)` | 诉求、原承办部门、退单理由和两条匹配证据 | 如 `{"reason":"scope","citations":["W-03-2026-P1","W-03-2026-D1"]}`。引用 ID 集合须与输入相同。分类限 scope、other、unclear，后两者需人工复核 |

模型响应不合规、请求失败或分类与词表冲突时，工作流转人工。接入外部服务前要确认数据可发送给该服务，演示时仅使用合成样例。

## 7. 可复现性

在仓库根目录使用默认离线配置执行 `python -m docs.export`，通过 FastAPI 测试客户端刷新 OpenAPI 文件和 JSON 样例。各样例以当时的语料、权重和检索结果为准。执行 `python -m pytest -q` 验证字段约定与回调路径。
