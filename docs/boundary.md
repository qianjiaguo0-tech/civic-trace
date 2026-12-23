# 上海职责边界困难负样本 v1

[下载后在浏览器打开复核页](results/boundary-v1/index.html) · [实测摘要](results/boundary-v1/report.json) · [逐题排名](results/boundary-v1/queries.jsonl) · [采样实现](../civic/sh_boundary.py)

本批实验回答一个窄问题。对给定的单一诉求，哪段公开依据比另一段更能直接回答问题？一条依据排在后面，不意味着该部门无权协办。标注单元是段落摘要，不推断具体派单单位、违法事实或处罚结论。

**状态为合成候选，已双审发布 0 对。** 无内部工单、真实判责、法务签字或运营验收。当前 16 个区各对应一个场景组，区名是提供的业务地。区级差异没有全面核验。不能把 16 个区理解成 16 套完整权责清单。2026-12-16 为本次实验观察日，其他日期需重新核实效力和适用范围。

## 职责边界精排实验

[训练程序](../civic/sh_boundary_train.py)先校验分组、来源和样本摘要。只用 [train 的 228 对](results/boundary-v1/train.candidates.jsonl)更新 9 → 12 → 1 MLP 的权重，初始化来自 1,696 对旧样本训练出的 [基础 MLP](../data/shanghai/semantic_ranker.json)。保持 BGE-M3 冻结。单条样本由问题、目标段落和竞争段落构成。输入只用工单正文改写后的词项特征、区和日期特征、BGE-M3 摘要余弦相似度。标签、原因和触发词不传给打分器。异区诊断和隔离样本不进入训练。

使用成对逻辑损失，并惩罚参数偏离基础权重的幅度。学习率 0.02、0.1、0.25，正则系数 0.001、0.01、0.1，步数 20、100、300。仅在 45 对开发候选上选择参数，先最大化原 RRF 前十重排后的 MRR@10，再按成对正确数、较低损失打破平局。本轮选中 0.25、0.001、300。测试集的 17 条查询对应 50 对，选完参数才计算测试指标。

| 指标 | 原 MLP | 边界 MLP |
|---|---:|---:|
| 边界测试集正例高于负例 | 50/50 | 50/50 |
| 边界测试集成对损失 | 0.10879 | 0.02613 |
| 边界测试集原前十重排后主条款第一 | 15/17 | 15/17 |
| 工作台常规题主条款第一 | 65/84 | 66/84 |
| 工作台挑战题主条款第一 | 16/24 | 16/24 |
| 工作台挑战题 Recall@5 | 98.96% | 97.92% |

前十中还包含未被选作负例的其他政策，成对全对仍可能有其他政策排在主条款前。[边界报告](results/boundary-v1/comparison.json)评估固定候选池内的独立精排。[工作台报告](results/boundary-v1/workbench.json)用同一 pgvector 快照跑两次完整工作流，包括 RRF 和元数据加分。132 题推荐部门没有变化，24 条范围外均未推荐。挑战题中一条餐饮选址咨询的 AIR4 掉出前五。合成小样本结果不足以证明整体排序或实际派单准确率提升。

### 复现

从项目根目录运行 `python -m civic.sh_boundary_train`。默认读取冻结的 [BGE-M3 余弦分数](results/boundary-v1/boundary_cosine.json)，输出到 `artifacts/boundary-training/`。如需重算向量，使用原模型版本和本机 Ollama，运行 `python -m civic.sh_boundary_train --refresh --output artifacts/recomputed`，选择新的输出目录。复现命令不会覆盖仓库权重。

项目 pg-bge 演示加载本次生成的 [boundary_ranker.json](../data/shanghai/boundary_ranker.json)，界面注明合成未双审。用 `CIVIC_SH_RANK=semantic` 切换回基础 MLP，`pairwise` 切回线性模型，修改环境变量后重启服务。外部 `CIVIC_SH_CROSS` 仍优先。离线模式不加载神经网络。配好工作台依赖、原文、数据库和模型后运行 `python -m civic.sh_boundary_eval` 可对照两份仓库权重。报告写入 `artifacts/boundary-training/workbench.json`。

本实验仅使用标记为 `synthetic_unreviewed` 的冻结合成数据。保留原有双审发布流程及 Cross-Encoder 训练入口的校验，不生成任何审核签名，没有微调预训练 Cross-Encoder。

## 可核对的失败案例

普陀区住宅工地来电先提及夜间证明的核发，再问谁对住建主管项目的连续施工工序必要性出具意见。融合排序把核发段排到第 1，目标意见段排到第 2。两段都来自[夜间作业证明管理办法](https://www.shanghai.gov.cn/gwk/search/content/88c480e139424317a6c7f0ac63502d16)第十二条，负例只限核发段。一般的噪声处罚问题需要补充依据。

运输车开出拆除工地后沿路掉碎料，目标是[市容环境卫生管理条例](https://cgzf.sh.gov.cn/channel_98/20240705/835fc5c0d8144fda8955f09800e8aefc.html)第四十五条的运输措施，实测排名第 3。排在前面的两个候选都针对[文明施工管理规定](https://www.shanghai.gov.cn/xxzfgzwj/20210608/9733fb9f85b84a9ebc1ceaf47ec2436a.html)第十四条中的场内管理。如果既反映场内又反映在途问题，就应当拆单或复核。街镇执行依据需同时核对[市政府决定](https://www.shanghai.gov.cn/nw12344/20260731/b5fd9151df4542108ef6365903458c5c.html)和[事项目录第 5 页](https://www.shanghai.gov.cn/cmsres/b8/b8538e85adb2488aba84d8bc431ea1c7/da573bf625ab290f7433039a3b1191f8.pdf#page=5)。

同一餐馆还可能涉及[餐饮业大气污染防治](https://www.shanghai.gov.cn/xxzfgzwj/20250320/ce013c40e74045dbad44d9a9ec3f0a52.html)、[食品经营许可及备案](https://www.shanghai.gov.cn/gwk/search/content/2c984a728ee0ba36018ee12e52fc0c63)和[建筑工程施工许可](https://www.shanghai.gov.cn/202311bmgfxwj/20230606/81243fa81e17464e9c3e5a7bc756a300.html)。用经营、选址、申请、延续等不同动作确定目标，不能仅凭餐馆名称确定职责。摘要均为改写，原文及适用条件以政府文件为准。

## 样本与结果

[场景与关键原话](../data/shanghai/boundary/scenes.json) 在检索前绑定分组和目标。[规则表](../data/shanghai/boundary/rules.json) 中 contrast 表示允许比较的条款，protect 表示需保留的关联依据。协同、未知、保护项均不得采为负例。独立[隔离清单](../data/shanghai/boundary/abstain.json)有 16 条，由样本作者预先分出，并未实测自动识别能力。

|分组|查询数|场景组数|候选对|跨职责对|负例领先对|受影响查询|目标第一|
|---|---:|---:|---:|---:|---:|---:|---:|
|[训练候选](results/boundary-v1/train.candidates.jsonl)|71|10|228|138|12|8|58|
|[开发](results/boundary-v1/dev.candidates.jsonl)|14|3|45|28|2|1|13|
|[测试](results/boundary-v1/test.candidates.jsonl)|17|3|50|28|1|1|15|

102 条合成查询共享 22 类目标与同一政策池。城区和场景组分开，任务类别可能跨组。先检查规范化重复和字符三元组 Jaccard ≥ 0.5 的跨组近重复，随后扫描跨组 BGE-M3 余弦 ≥ 0.90 的记录。此次没有触发阈值，仍不能排除语义复用。测过首版后仅训练组增加 25 条含干扰信息的单诉求。分组由同一作者设计，测试结果已经查看，后续正式验收需要另取独立盲测集。

49 条候选含 33 条实验摘要和 16 条原库背景资料。对文本及给定区、日期做 BM25、BGE-M3 各一次，按 1/(24+词法名次) + 1.2/(24+向量名次) 融合。不给模型提供触发词、标签或判责理由。仅从融合前十中取预先允许的候选。此实验不经过线上改写、补检、精排或判责链，独立于旧版 1,696 对，不直接合并，不写入 PostgreSQL。结果不代表热线端到端准确率。

- 15 对负例排在目标前，优先核查。另有 81 对进入前三且未领先，227 对位于第四至第十且未领先。后两类需核实是否具有训练价值。没有把 323 对都当成已确认误排。
- 194 对跨职责，129 对同职责不同事项。误排统计仅限规则许可的候选，其他高排名条款可能是相关背景，不能用目标未排第一的数量直接推算误排数。
- [区划诊断](results/boundary-v1/area.probes.jsonl) 单独在市监和生态环境共 32 条机构记录中，按给定业务地寻找同角色异区近邻，每题最多 2 条。52 对只用于区划过滤前诊断，机构名录不构成管辖依据。
- report 包含模型摘要、输入和样本哈希及方向矩阵。每对保留原话片段、条款来源、比较理由、双路位置、余弦值和融合名次。queries 记录未经过负例筛选的前十编号。

## 复现与审核

安装项目依赖和本机 Ollama，拉取 bge-m3。已冻结的 results/boundary-v1 可以离线阅读。重新计算在项目根目录运行以下命令。

```powershell
ollama pull bge-m3
python -m civic.sh_boundary
python -m pytest -q tests/test_sh_boundary.py
```

默认写入 artifacts/boundary-v1，重复运行复用输入匹配的本机向量。更换模型或材料时通过 --folder 选新目录。不同推理后端可能有浮点差异，核对 report 中的模型 digest。生成的 inspect.csv 供查阅，review.csv 仅含训练组。冻结的 HTML 为这次运行的静态副本。

请具有对应业务权限的两名复核人员各自复制空白 review.csv。对照原文核查地点、发生时间、事项、例外、协办及目标段能否直接解答。每行填写 reviewer、decision 和 note。accept 表示目标更直接且另一段不应作为本问的直接答案。若候选同样适用则 reject，信息不足则 unsure，并注明理由。未复核可留空。禁止使用个人身份信息作为标识。

```powershell
python -m civic.sh_boundary --reviews artifacts/a.csv artifacts/b.csv --release artifacts/approved-v1.jsonl
```

仅导出至少两个不同复核标识一致通过且无反对或存疑的训练对。重复标识、篡改的工单或证据、输入变更、相似度告警、无双审通过项会阻止发布。输出文件不可覆盖。训练入口会再次检查本批标识、分组、复核字段和内容哈希。原有无分组的旧数据格式保留兼容。CSV 标识仅用于本地协作，无法鉴别冒名或伪造，哈希用于发现意外改动。接入真实组织前仍需审计身份、权限隔离、授权脱敏数据和业务负责人签批。
