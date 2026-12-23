# 上海热线工单研判 · 开发手册

[服务启动](../README.md) · [输入工单](examples/shanghai-ticket.json) · [十组可执行请求](shanghai.http) · [OpenAPI](openapi.json) · [工作流实现](../civic/shanghai.py) · [知识库编译器](../civic/sh_kb.py)

本地原型只给出建议核实方向。公开文件能支持部分职责判断，实际承办权限还需要内部派单目录、授权事项和个案事实。演示输入全部为人工编写。运行时没有访问真实热线、在线搜索、持久化工单或发起派单的操作。

## 第一次调用

在项目根目录启动服务后执行

```python
import json
from pathlib import Path
import httpx

ticket = json.loads(Path("docs/examples/shanghai-ticket.json").read_text(encoding="utf8"))
r = httpx.post("http://127.0.0.1:8756/api/shanghai/analyze", json=ticket, timeout=30)
result = r.raise_for_status().json()
print(result["site"]["display"], result["site"]["status"])
print(result["office_location"])  # 未推荐时为 None
print(result["manual"], result["department"], result["gaps"])
for item in result["citations"]:
    print(item["scope"], item["source"], item["locator"], item["url"])
```

示例是浦东新区的餐馆油烟投诉。检查输出应包含 AIR4、AIR9、AIR18、AIR16 与 ORG-310115-environment。部门名录用于核对机构和公开地址。检查来源时请点击原文，摘要未包含全文和全部例外。

## HTTP 接口

| 方法与路径 | 输入 | 返回 |
| --- | --- | --- |
| GET /api/shanghai/demo | 无 | window_start、snapshot、code_source、districts、regions、count、office_count、address_count、subdistricts、issues、encoder、ranker、intent_parser、storage、snapshot_id、chunks、originals、parents、examples。部门可单独指定来源，否则继承区级出处。提交 examples 前删除 label |
| GET /api/shanghai/search | q 为 2 至 800 字，district 为区全名，day 为 YYYY-MM-DD，limit 默认 10，范围 1 至 24 | 条款候选列表。按全国、上海和本区筛选。排除办理程序和部门名录。可选 role、department、business_category、policy_level。快照后到上海当日仅返回参考条目。语义通道允许没有字面重合的候选，返回条款不代表可派单 |
| POST /api/shanghai/analyze | 下表中的标准工单，JSON 请求体 | Result。缺少业务证据返回 200 和人工核实提示。字段格式、区名、枚举、条数不符合契约返回 422 |

| 字段 | 规则 |
| --- | --- |
| text | 必填，2 至 800 字。诉求识别只读取正文，不把原部门、退单理由拼入检索词 |
| district | 必填，使用目录中的区全名，例如浦东新区。按业务地点选择 |
| subdistrict | 选填，最长 40 字。街道、镇或乡全名，取自 /demo 的 subdistricts[district] |
| address | 选填，最长 160 字。与 basis 对应的具体地点，可填路名门牌、交叉口、楼栋或地标，避免输入个人信息 |
| date | 必填，受理日。用于筛选资料版本。历史事件须另行核实 |
| basis | 默认事发地。还可选服务场所、用工地或单位住所、经营地或经营者住所、拟入学区、待确认。与事项不一致时停止推荐 |
| channel | 默认普通。市房管局转派仅在房管退单复核时启用专用办理程序 |
| department | 原承办部门，默认空字符串，最长 40 字。首次派单留空 |
| returns | 0 至 99，默认 0。达到 2 次时提示主管复核，属于原型工作流设置 |
| reason | 退单说明，默认空字符串，最长 240 字。它与退单次数任一非空或非零时进入复核，均不自动认定理由成立 |

读取结果时先检查 `manual`、`gaps` 和 `verdict`。人工复核的退单可能仍有 `department` 供比对。只有部门与职责证据齐备才展示建议。所有响应均需坐席核实。排序的 `score` 是检索分而非概率。其他输出包括 `district_code`、`topics`、`repeated`、`explanation`、`citations`、`query`、`ranking`、`attempts`、`rounds`、`trace`。

### 两类地点

`site.display` 是工单填报的地点。示例中的门牌、楼栋和事件是合成数据。变更区或辖区依据时，工作台清空原街镇和门牌。请按事项填写事发地、实际用工地、服务场所或拟入学地址。结构化地点单独参与辖区检查，检索词仍使用诉求正文。正文自身包含的地址不会被自动脱敏。

- `已填报` 表示填了地点描述，系统没有联网核验门牌或定位坐标。
- `待补充` 表示缺少具体地点，仍可查区级职责方向。
- `待核实` 表示命中其他区、街镇不匹配、街镇不在目录或命中特殊区域等情况。系统保留填报内容，阻止推荐。文本规则无法覆盖所有异地地址和边界情形。

[街镇名录](../data/shanghai/subdistricts.json)基于[上海市民政局行政区划表](https://www.shanghai.gov.cn/nw12344/20230105/6c75c59dad84431a8ad49a9c8f2ca8cb.html?siteId=1)，增补[奉贤区头桥街道](https://www.shanghai.gov.cn/gwk/search/content/de9f1f55d21246c9836fa54047388fef)，按[2025 年末统计表](https://mzj.sh.gov.cn/MZ_zhuzhan1539_0-2-8-1459/20250701/fbd1ad7315b4496397ae7bb5e8ee2f7c.html)复核各区数量。更新名录后重启服务。

`office_location` 来自[部门名录](../data/shanghai/directory.json)，含 `kind`、`address`、`source`、`url`。112 条角色映射含 25 条办公地址、74 条联系地址、13 条信息公开地址。来源包括机关介绍、主管部门通讯录、公告、采购文件与信息公开指南。各来源日期不同，地址可能变更。请查看所附原文并另行确认业务窗口。未推荐部门或地址未收录时返回 null。部门地址仅供查阅，不影响职责排序或派单权限。

## LangGraph 共享 State

```mermaid
flowchart LR
  A[诉求解析] --> B[政策证据检索]
  B -->|首查或职责补查| C[职责匹配]
  C -->|缺条款| B
  C --> D[综合判责]
  D -->|符合范围的程序复核| B
  B -->|程序补查结果| D
  D --> E[人工核实建议]
```

| 字段 | 写入及读取 |
| --- | --- |
| intent | parse 写入识别方式、说明和原文片段，judge 将审计信息写入响应。method 取 rules、bge-qwen 或 abstain。相似度只供检查 |
| ticket | 调用方传入 ShanghaiTicket，四节点共享 |
| site | parse 记录 district、basis、subdistrict、address、display、status。judge 返回给调用方 |
| issues | parse 识别受控事项，match 再据此核对证据与职责 |
| gaps | parse 记录辖区、年度、特殊区域等问题，match 追加证据缺口，judge 汇总到 result.gaps |
| query | parse 保留原文，语义回退成功会附加事项标题，retrieve 并行使用查询和规则扩展词，改写内容记录在 rounds 中 |
| hits | retrieve 按证据 ID 合并首轮前五名和补查结果，match 和 judge 按必需 ID 取证 |
| ranking | retrieve 保存首轮最多十条候选供调试 |
| request | 当前检索请求方为 parse、match 或 judge。用于限定回调方向和次数 |
| missing | match 或 judge 写入待查条款 ID。补查后由请求方清空 |
| office | match 依据业务区和角色核验公开机构记录，包含 office_location。证据不足时为空 |
| rounds | retrieve 追加 round、requester、return_to 和 queries，每条查询记录新增 ID。证据 pdf_url 为已核验的原文链接，可能为空 |
| trace | 各节点按执行顺序追加说明，不包含隐式推理内容 |
| result | judge 输出 Result，工作流结束 |

首轮不限制候选部门。原问和扩词分别做 BM25 与稠密召回，按条款去重，加权 RRF 融合并用上海成对排序模型精排。职责补查会扩展职责、管辖与例外条件，回看首轮高排名来源的兄弟条款。程序补查单独检索房管办理规范。两个节点最多各补查一次，整图最多三轮。缺口 ID 只用于检查证据是否齐全。规则未命中时数据库版可用本地 BGE-M3 与 Qwen3 复核候选，职责关联仍由受控规则约束。详见[数据库、训练和检索实测](retrieval.md)。

## 元数据筛选与增量更新

工作台选择「按职责与分类查政策」，按当前工单的文字、区和受理日发起独立查询。筛选控件只影响该弹窗。以下请求的预期命中为 AIR4 和 AIR7，角色包含协同方向，不表示市场监管负责处理所有油烟投诉。

```http
GET /api/shanghai/search?q=餐饮油烟&district=浦东新区&day=2026-12-10&role=market&business_category=餐饮大气&policy_level=地方政府规章
```

- [标签表](../data/shanghai/metadata.json)与政策 ID 一一校验，district 为区级招生索引的公共标签。roles 是多值职责标签。夜间噪声处罚 NIGHT13 无明确实施主体，保留在不限定角色的检索中。住建、房管、城管等标签与已有的七种区级部门目录映射分开。仅带角色标签不会新增派单权限。
- role、business_category 和 policy_level 支持同名参数重复，组内取并集，组间取交集。department 必须与本区名录全名或所列简称相符，按角色映射，与 role 取交集。未知取值返回 422，范围内无匹配返回空列表。/demo 的 filters 提供可选值。SQL 对 payload 的 JSONB 字段使用参数绑定，词法候选、向量候选、同源摘要与补查遵守相同条件。
- /analyze 的 department 仍只代表原承办单位。首轮仅按识别出的事项生成偏好，不使用退单理由、预设部门或参考条款 ID 缩小召回范围。类别匹配加 0.08，角色有交集加 0.04。同类行政法规和地方性法规再加 0.018，部门规章和地方政府规章再加 0.012。其余不增分。文件层级仅用于小幅排序调整，不裁定法源效力冲突。metadata_boost 展示实际加分。单事项有确定方向且缺证据时，同一次回调中先按角色补查再跨角色回溯。房管专用程序查询同时限定办理类型、房管角色和退单分类。rounds[].queries[] 增加 filters 和 preferences。
- 服务每次处理请求前检查本地目录、元数据、权重和原文缓存的内容摘要。变化后重新校验并加载，已开始的图执行保持原版本。pg-bge 使用事务与同库互斥锁创建快照，按模型摘要与完整切片文本复用旧向量，不删除旧版。首次升级实测复用 65 条，仅编码 3 条。embedded_on_load 与 reused_on_load 只统计该进程本次加载，复用已有完整快照时均为零。外部站点的法规变更仍需人工核对并更新本地登记，不能通过刷新快照自动认定政策有效。
- snapshot 是人工维护的资料核对日。超过该日且不晚于上海当日，命中条目标记 reference_only，工单强制人工复核，不推荐部门。早于窗口起点或晚于可查询截止日 retrieval_through 则不召回。2026 年招生索引及市级招生文件限本年度。空有效期代表未录入单独限制。
- [房管部门解读](https://shpt.gov.cn/fgj-zfbm/xwdt-fgj/20261209/975074.html)确认修改自 2026-11-01 施行。根据[上海人大公布的修改决定](https://m.thepaper.cn/newsDetail_forward_34104313)第二、三、五项，旧第四条变为第六条，旧第九、十条按新增三条换算为第十二、十三条。新增[修订版摘要](../data/shanghai/housing_2026.json)沿用逻辑 ID HOME4、HOME9、HOME10，实际条号读取 locator。旧版内部编号有 -2023 后缀，含原文的缓存只挂接到旧版。新条号按修正决定换算，未收录完整新版原文。困难负样本 v1 沿用冻结时的原始资料，不能当作现行法规清单。

### 同一快照的合成题对照

本节保留原 MLP 的历史实验。复现时请显式设置 `CIVIC_SH_RANK=semantic`。当前 pg-bge 演示默认启用[职责边界模型](boundary.md)，`GET /api/shanghai/demo` 的 `ranker` 和 `boundary_training_pairs` 可核对实际模型和训练对数。

2026-12-18 在 pg-bge 模式运行原 100 题，受理日保持 2026-12-10，84 题范围内，16 题范围外。仅切换 Filters.boost 的返回值。两次都启用硬筛选和新补查。下表是首次检索，数据用于开发，不能据此推算真实业务准确率。

| 模式 | 主条款第一 | Recall@5 | 前五证据集齐 | Recall@10 | 发起补查 |
| --- | ---: | ---: | ---: | ---: | ---: |
| [加分为零](results/metadata-no-boost.json) | 65/84 | 97.62% | 80/84 | 100% | 4 |
| [启用加分](results/metadata.json) | 65/84 | 98.21% | 81/84 | 100% | 3 |

两次提供部门方向均为 71/84。范围外均为 0/16。重跑使用 `python -m civic.sh_eval`，对照可在同一环境运行以下独立进程。每次先保存 artifacts/pg-bge/metrics.json，避免被后续实验覆盖。

```powershell
$env:CIVIC_SH_PROFILE="pg-bge"
python -c "from unittest.mock import patch; from civic.sh_eval import evaluate; patch('civic.sh_metadata.Filters.boost', return_value=0.0).start(); evaluate()"
```

## 知识库与适用边界

[行政区代码表](https://www.shanghai.gov.cn/cmsres/a2/a29e8e1ead694bc3b5fcfa2c8f25acb1/e23ff47a54e4002e1357b799a1c502fb.pdf#page=1)作为 16 区编码依据。[部门目录](../data/shanghai/directory.json)包含 112 个区与角色组合，使用公开全名或常用简称，部分取自较早年度的公报、预算、工作分工或公开活动，不能替代当前机构编制和热线承办清单。例如[浦东新区主体清单](https://www.shanghai.gov.cn/gwk/search/content/405e05dc51b64e889861dbe6c3c4d9cf)列出的多块牌子分别映射业务方向。收录范围外停止推荐。

| 资料或业务方向 | 已支持事项 | 仍需核对 |
| --- | --- | --- |
| 生态环境 | 餐饮油烟、餐饮选址、夜间施工证明 | 街镇赋权、特殊管理区域、具体执法主体。夜间施工噪声查处单独转人工 |
| 绿化市容 | 生活垃圾收运监管、道路等公共场所无主生活垃圾 | 建筑垃圾、医疗废物及小区内部保洁不在此范围 |
| 住房 | 住宅物业管理区域核定调整、住宅物业企业行业监管 | 合同、收费、维修争议需另查。房管程序限特定转派来源 |
| 人社 | 一般用人单位欠薪监察 | 工程欠薪、劳动关系争议、仲裁等须分流 |
| 民政 | 已登记养老机构备案 | 变更、日间照护、医养结合等另核 |
| 市场监管 | 线下个人商品消费争议投诉 | 网络交易、举报、特殊行业等另核 |
| 教育 | 2026 年公办小学入学政策咨询 | 各区文件仅摘选部分场景，浦东仅收录印发通知，崇明资料限本市户籍。请另查学区、学额与具体资格 |

[政策登记表](../data/shanghai/policies.json)保存 10 个文件和 26 条人工摘要。[区级招生资料](../data/shanghai/school.json)单独存放 16 条文件索引及提示。检索范围为已收录的全国规章法规、上海市级文件和所选区资料。日期窗口 2026-08-15 至 2026-12-16 是本项目设置的快照范围，起点与[第 26 号政府令](https://www.shanghai.gov.cn/nw12344/20260810/32d22bd306a74d59824a6f0d0b930d2d.html)施行日对齐。valid_from 可以是当前修正版的起始日，空日期代表未单独记录边界。窗口终点不代表所有文件同时失效。

### 更新与验证

1. 核查政府官网原文、修正决定、失效记录、适用年度和授权范围。录入来源、链接、定位、摘要及有效期，为新版本分配新 ID。核验区级机构名称和挂牌关系。
2. 在[事项配置](../data/shanghai/issues.json)填写部门角色、属地依据、每组至少命中一词的 groups、排除词 exclude、必需条款 required 及核实提示。只有确定适用范围后再更新快照窗口。跨年度应分版维护，不能直接把 2026 年招生规则沿用到下一年。
3. 执行 `python -m civic.sh_kb` 校验目录结构、引文 ID、政府域名、区划和日期字段。离线模式不联网。pg-bge 模式会连接本地数据库和 Ollama，按版本建立或复用快照。两种模式均不自动判断官网是否变更。
4. 运行 `python -m pytest -q`、`python -m docs.export` 和 `python -m civic.preview`。检查新旧区划、跨区、时间边界、例外、缺证和退单回调路径。

[测试](../tests/test_shanghai.py)包含同一组七个方向在十六区的重放。它验证映射和隔离逻辑。上线前仍需按授权接入最新受理清单、街镇权限和分派规则，用独立脱敏工单做盲评，分别记录主责命中、证据召回、误派和人工复核比例，并补齐身份认证、访问审计和隐私保护。不要将本地服务暴露到公网。
