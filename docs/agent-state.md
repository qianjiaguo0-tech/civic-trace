# 四个 Agent 如何传递工单与政策证据

> 本页说明虚构数据实验。默认工作台请查阅[上海版的 State、工单、接口和数据维护](shanghai.md)。

Civic Trace 1.2.0　·　[HTTP 接口](api.md)　·　[八步状态变化](examples/state-steps.json)　·　[完整研判返回值](examples/repeat.json)

**开发政策检索 Agent 时，先看 `request`、`hits` 和 `rounds`。** 上游把检索任务写进 `request`。检索节点读取任务，把新证据合入 `hits`，将实际查询和返回节点写入 `rounds`，最后清空 `request`。职责匹配和综合判责复用同一套检索逻辑。

四个 Agent 是同一个 LangGraph 工作流里的 Python 节点。上游系统只需调用一次 `POST /api/analyze`。所有补查都在这次调用内完成，调用方无需拼装 State 或轮询节点。

## 1. 先看一张工单如何走完八步

澄西区居民投诉工地半夜打桩。原承办部门是建设管理中心，退单理由为“属于噪声，建议转其他部门。”，退单次数为 3。以下过程来自默认离线配置的[实际运行记录](examples/state-steps.json)。

```mermaid
sequenceDiagram
    participant P as 诉求解析 parse
    participant R as 政策检索 retrieve
    participant M as 职责匹配 match
    participant J as 综合判责 judge
    P->>R: ① 施工噪声，澄西区，受理日期
    R->>M: ② 首轮前五条入池，含主责条款
    M->>R: ③ 缺权责清单，申请 duty
    R->>M: ④ 新增 W-03-2026-D1
    M->>J: ⑤ 条款与清单均指向建设管理中心
    J->>R: ⑥ 重复退单，申请 history
    R->>J: ⑦ 新增 W-03-2026-H1
    Note over J: ⑧ 退单依据不足，交主管复核
```

这里每条箭头表示一次节点间的数据交接。图执行中，节点把字段更新交给 LangGraph，由条件边决定下一步。

| 步骤 | 执行节点 | 该步的关键状态变化 |
| --- | --- | --- |
| 1 | `parse` | 写入 `topics=["03"]` 和初始查询，`request.requester="parse"` |
| 2 | `retrieve` | `ranking` 有 24 条，`hits` 取前 5 条，`rounds[0].return_to="match"` |
| 3 | `match` | 找到第一条主责政策，缺清单，写入 `request.targets=["duty"]` |
| 4 | `retrieve` | 加入清单，`hits` 增至 6 条。清空请求，回到 `match` |
| 5 | `match` | 写入 `matched=[主责条款, 权责清单]`，交给 `judge` |
| 6 | `judge` | 已有处置条款，仍缺案例，写入 `request.targets=["history"]` |
| 7 | `retrieve` | 加入同类案例，`hits` 增至 7 条，直接回到 `judge` |
| 8 | `judge` | 输出 4 条引用，`decision.verdict="退单依据不足"`，`decision.manual=true` |

**为什么排过序还要补查？** 本例中，案例在首轮排第 10，权责清单排第 11。职责匹配只读取进入证据池的前 5 条。补查按事项和资料类型重新搜，所以同一 ID 可能先出现在 `ranking` 中，后续才加入 `hits`。引用是在哪一轮取得的，应查 `rounds[].queries[].added_ids`。

## 2. 共享 State 的 12 个字段

[State 定义与路由](../civic/graph.py) 使用 `TypedDict(total=False)`。一次调用以 `{"ticket": Ticket(...)}` 启动。后续节点只返回自己修改的字段，其余字段沿用前值。当前各字段使用覆盖写入，追加记录时需要返回包含旧记录的新列表。每次调用重新初始化状态，索引和编译好的图可以复用。

| 字段 | Python 类型 | 写入方 | 读取方及用途 |
| --- | --- | --- | --- |
| `ticket` | `Ticket` | API 入口 | 解析原文、筛选辖区和日期、核验原部门与退单事实。字段定义见 [工单接口](api.md#ticket) |
| `topics` | `list[str]` | `parse` | 检索、匹配和判责使用事项编号，如 `["03"]`。仅单一明确事项进入检索 |
| `issue` | `str` | `parse`、`match` | 空字符串表示可继续。非空时 `judge` 直接给出人工复核原因 |
| `query` | `str` | `parse` | 首轮查询文本。后续各次查询单独记入 `rounds` |
| `request` | `EvidenceRequest 或 None` | 三个发起方写入，`retrieve` 清空 | 表示待执行的单个请求。条件边据此决定是否进入检索 |
| `rounds` | `list[dict]` | `parse` 初始化，`retrieve` 追加 | 记录检索历史。用于返回路由、检查调用次数、追溯证据 |
| `trace` | `list[dict]` | 所有节点 | 每次执行追加一条记录，供前端还原全过程 |
| `ranking` | `list[dict]` | `retrieve` | 固定保留首轮排序，默认最多 24 条。跳过检索时该键可缺失 |
| `hits` | `list[dict]` | `parse` 初始化，`retrieve` 合并 | 供 `match` 和 `judge` 使用的跨轮证据池，按片段 ID 去重 |
| `matched` | `list[dict]` | `match` 成功时 | 按顺序保存主责条款和权责清单。`judge` 从第一条获取匹配部门 |
| `citations` | `list[dict]` | `judge` 结束时 | 最终引用。可能为空，也可能包含主责、权责、处置和历史案例 |
| `decision` | `dict` | `judge` 结束时 | 最终建议及复核标志。API 将其中五个字段展开到响应顶层 |

`ranking`、`hits`、`matched`、`citations` 的每一项都是同一种 [Evidence 对象](api.md#evidence)。上面的示例文件为方便阅读，将这四组对象缩写为 ID，并仅保留每步最新的 `trace` 和 `rounds` 项。真实的图状态保留完整对象和累计记录。

## 3. 四个节点的读写约定

下表列出业务字段。所有节点都读取并更新 `trace`。

| 节点 | 主要读取 | 返回的字段更新 | 下一步 |
| --- | --- | --- | --- |
| 诉求解析 `parse` | `ticket.text`、`ticket.district` | `topics, query, issue, request, hits=[], rounds=[]` | 有任务走 `retrieve`。多事项、辖区冲突、部分否定表达、无法识别等情况直接走 `judge` |
| 政策检索 `retrieve` | `ticket, topics[0], query, request, hits, rounds`，可选 `matched, ranking` | `request=None, hits, ranking, rounds` | 读取最新一轮的 `return_to`。首查与职责补查回 `match`，判责补查回 `judge` |
| 职责匹配 `match` | `topics[0], hits, rounds` | 成功写 `matched`，需补查写 `request`，补查仍失败写 `issue` | 有请求走 `retrieve`，否则走 `judge` |
| 综合判责 `judge` | `ticket, issue`，通过前置检查后读 `topics[0], matched, hits, rounds` | 补查只写 `request`，结束写 `decision, citations` | 有请求走 `retrieve`，否则结束 |

<a id="request"></a>
### 3.1 检索请求 EvidenceRequest

[类型定义与检索实现](../civic/evidence.py)。三个键均必填，示例为第 3 步发出的内部请求。

```json
{
  "requester": "match",
  "targets": ["duty"],
  "reason": "缺少权责清单，请求核查同一事项的适用依据。"
}
```

| 字段 | 取值与含义 |
| --- | --- |
| `requester` | `parse` 首查、`match` 职责补查、`judge` 判责补查 |
| `targets` | 字符串数组。首查传 `[]`，补查按缺口填写一个或多个目标 |
| `reason` | 为什么需要检索。原部门的退单理由另存于 `ticket.reason` |

| 目标 | 发起方 | 资料类型 | 认定条件 |
| --- | --- | --- | --- |
| `mandate` | `match` | P | 示例政策第一条，确定牵头部门 |
| `duty` | `match` | D | 权责清单，用于交叉核对 |
| `procedure` | `judge` | P | 示例政策第二条，核验处置职责 |
| `history` | `judge` | H | 重复退单时参考同事项、同匹配部门的案例 |

初查使用已改写的诉求、辖区与受理日期。补查时，检索节点将事项名与每个目标的提示词组合，并按事项、资料类型、辖区和日期过滤，每个目标最多取 8 条再核对角色。判责补查会追加匹配部门及退单理由作为查询词。出现主责冲突时，同时补查主责和权责，保留已有冲突记录。

<a id="rounds"></a>
### 3.2 检索返回 RetrievalRound

```json
{
  "requester": "match",
  "targets": ["duty"],
  "reason": "缺少权责清单，请求核查同一事项的适用依据。",
  "return_to": "match",
  "district": "澄西区",
  "date": "2026-10-16",
  "queries": [{
    "target": "duty",
    "label": "权责清单",
    "query": "施工噪声 权责清单 职责范围 主要任务",
    "added_ids": ["W-03-2026-D1"]
  }],
  "round": 2
}
```

每轮保留原请求的三个键。其余字段如下。

| 字段 | 类型 | 读取方法 |
| --- | --- | --- |
| `round` | int | 从 1 开始的轮次。一轮中多个查询只计一次 |
| `return_to` | str | 下一节点，取 `match` 或 `judge` |
| `district`、`date` | str | 原工单辖区和受理日期，补查沿用相同范围 |
| `queries` | list | 实际执行的查询记录 |
| `queries[].target` | str | 首轮为 `initial`，补查取自 `targets` |
| `queries[].label` | str | 查询目的的中文名称 |
| `queries[].query` | str | 送入检索器的实际文本 |
| `queries[].added_ids` | list[str] | 本次新入池的片段 ID。空数组表示没有新增证据，也可能是候选已在池中 |

### 3.3 执行记录和终态

`trace[]` 始终有 `node` 和 `detail`，均为展示用中文字符串。检索节点另写整数 `round`。请求补查时写 `action="request"` 与 `targets`，结束时写 `action="finish"`。前端要按机器标识区分发起方时，读取 `rounds[].requester`。

`decision` 包含 `verdict, department, explanation, manual, repeated`。各字段含义见[研判响应](api.md#analysis)。`manual=true` 优先于建议的文字内容。原部门的退单理由是待核实的主张，系统不执行退单操作。

## 4. 循环边界和异常路径

- **首查一次，两个下游节点各最多补查一次**。`can_retry` 检查总轮次与发起方的历史。证据已满足条件时不再检索。首轮跳过时，`rounds=[]`。
- **主责不明**。同事项主责条款和清单必须指向唯一部门。补查后仍缺失或冲突，写入 `issue`，结束时无部门、无引用。
- **退单事实不全**。有退单信号但缺原部门或理由，保留已匹配部门和两条依据，交人工补充。不会通过政策检索猜测事实。
- **处置依据缺失或冲突**。缺失可补查。仍缺失或已发现与匹配部门不一致的处置条款时保留主责证据，交人工复核。历史案例不能替代主责证据。
- **重复退单**。次数达到 2 时标记 `repeated=true`，即使找到同类案例也需主管复核。

## 5. 开发时如何观察每一步

在仓库根目录运行下列 Python 代码。使用 `stream_mode="updates"` 观察节点写入的增量，用 `graph.invoke({"ticket": ticket})` 取得最终内部 State。仅用于本地合成工单调试。

```python
from civic.api import demo, engine
from civic.corpus import Ticket

sample = next(t for t in demo()["examples"] if t["label"] == "重复退单")
ticket = Ticket.model_validate({k: v for k, v in sample.items() if k != "label"})
_, graph = engine()
for event in graph.stream({"ticket": ticket}, stream_mode="updates"):
    for node, delta in event.items():
        print(node, delta["trace"][-1]["detail"])
        if delta.get("request"):
            print(delta["request"])
```

**常见字段误读**　内部 `topics` 是编号，HTTP 返回名称。`attempts` 在生成 HTTP 响应时由 `len(rounds)` 计算。当前没有独立的 `evidence_sufficient`、`candidate_departments` 或 `missing_evidence` 字段。判断是否继续检索应查看待处理的 `request`、匹配结果和 `issue`。
