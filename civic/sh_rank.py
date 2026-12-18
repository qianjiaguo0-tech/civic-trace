"""Query expansion is independent of the evidence labels. Pairwise Shanghai ranker."""

import json
import re
from collections import Counter
from datetime import timedelta

import numpy as np

from .corpus import ROOT
from .search import HybridIndex, tokens

ALIASES = [
    ("炒菜|烧烤|餐馆|饭店|饭馆|面馆|餐厅|餐饮", "餐饮"),
    ("油味|油烟|排烟|烟.{0,12}飘", "油烟排放"),
    ("开店|开.{0,4}(馆|饭店)|租.{0,8}商铺|选址", "餐饮项目选址咨询"),
    ("施工|工地|建筑作业|建筑项目", "建设工程施工"),
    ("凌晨|通宵|夜里|半夜|夜间|深夜", "夜间"),
    ("批文|报批|施工申请|许可|证明", "申请核发证明"),
    ("吵|噪音|噪声|轰隆|扰民|制止", "噪声违法查处"),
    ("垃圾|厨余|剩饭菜|日用废物|废物|环卫车", "生活垃圾"),
    ("混装|混运|混收|分类|分好类|混到|倒在一起", "分类收运作业单位监督检查"),
    ("无人认领|没人认领|无主|找不到是谁|路边|马路|人行道", "公共场所道路无主清运"),
    ("老人院|敬老院|养老院|养老机构|养老服务机构", "养老机构"),
    ("备案|报备|报给|接收老人", "备案服务场所民政"),
    ("物业|物管", "住宅物业管理"),
    ("边界|划清|划分|调整|核定|片区", "物业管理区域核定划分"),
    ("物管公司|物业公司|物业服务商|物业企业", "物业企业监督管理"),
    ("薪水|薪资|欠薪|劳动报酬|工钱|工资", "用人单位劳动保障监察工资支付用工所在地管辖"),
    ("店铺|柜台|门店|商场|实体店|百货店|线下", "经营者实际经营地消费争议"),
    ("退钱|退款|退换|不给换|退货|拒退|调解", "消费者投诉市场监管部门"),
    ("一年级|小学|幼升小", "小学义务教育招生入学"),
    ("投诉|反映|举报", "投诉举报监管部门"),
]
# Only high-specificity aliases are used to classify tickets. Broad expansions
# are for retrieval, and never establish jurisdiction.
NORMALIZE = [
    ("薪水|薪资|工钱|劳动报酬", "工资"),
    ("私企", "企业"),
    ("工地|建筑作业", "施工"),
    ("通宵|半夜|凌晨|深夜", "夜间"),
    ("报批|批文", "许可"),
    ("轰隆", "噪声"),
    ("一年级", "小学"),
    ("老人院|敬老机构", "养老机构"),
    ("报备", "备案"),
    ("物管", "物业"),
    ("饭馆|面馆|川菜馆", "餐馆"),
    ("退钱", "退款"),
    ("百货店|线下店铺", "实体店"),
    ("没人认领", "无人认领"),
    ("马路旁", "路边"),
]
RANK_FILE = ROOT / "data/shanghai/ranker.json"


def normalize(text):
    extra = []
    for pattern, word in NORMALIZE:
        if re.search(pattern, text):
            text = re.sub(pattern, word, text)
    if re.search(
        "工资.{0,8}(没到账|未到账|不给发|没有发)|一直压着.{0,10}工资|没给.{0,5}发工资",
        text,
    ):
        extra.append("拖欠工资")
    if re.search("油味|排出.{0,4}烟|烟气", text) and re.search("餐|烧烤", text):
        extra.append("油烟")
    if re.search("能不能开|开一家|商铺.*合规", text):
        extra.append("选址")
    if re.search("物业(公司|服务企业).{0,10}(归哪个|主管单位|受谁监督)", text):
        extra.append("谁监管")
    return text + " " + " ".join(extra)


def rewrite(text):
    return " ".join(
        dict.fromkeys(
            [text] + [word for pattern, word in ALIASES if re.search(pattern, text)]
        )
    )


def followup(text, issues, procedure):
    if procedure:
        return "市房管局 市民服务热线 转派 适用范围 退单申请 办理条件"
    return " ".join(
        [rewrite(text)]
        + [i.title for i in issues]
        + ["主管部门 职责 管辖 监督管理 例外 适用范围"]
    )


def weighted(routes):
    scores = Counter()
    for route, weight in routes:
        for rank, item in enumerate(route, 1):
            scores[item] += weight / (24 + rank)
    return scores


def features(q, d, region, day):
    words = set(tokens(q))
    pairs = {w for w in words if len(w) == 2}
    title = set(tokens(d.source))
    body = set(tokens(d.summary))
    return np.array(
        [
            len(words & title) / max(len(words), 1),
            len(pairs & title) / max(len(pairs), 1),
            len(words & body) / max(len(words), 1),
            len(pairs & body) / max(len(pairs), 1),
            len(pairs & body) / max(len(body), 1),
            float(d.scope not in ("上海市", "全国", region)),
            float(
                bool(
                    (d.valid_from and d.valid_from > day)
                    or (d.valid_until and d.valid_until < day)
                )
            ),
            float(d.scope == region and "入学" in q),
        ]
    )


def pair_text(d):
    return f"{d.scope} {d.valid_from} 至 {d.valid_until} {d.source} {d.locator} {d.summary}"


def fit(register, docs, issues):
    # One generated brief per issue and region. No benchmark queries in training.
    corpus = [
        d
        for d in docs
        if d.kind not in ("directory", "procedure")
        and (not d.valid_from or d.valid_from <= register.snapshot)
        and (not d.valid_until or d.valid_until >= register.snapshot)
    ]
    index = HybridIndex(
        corpus, [d.source + " " + d.summary for d in corpus], sparse_only=True
    )
    rows = []
    provenance = []
    day = register.snapshot
    for area in register.districts:
        for issue in issues:
            q = rewrite(issue.title)
            relevant = set(issue.references(area.code))
            scores = index.bm @ (index.vector(q) > 0)
            ranked = [corpus[j] for j in np.argsort(-scores, kind="stable")]
            for pos in (d for d in ranked if d.id in relevant):
                used = Counter()
                for neg in ranked:
                    if neg.id in relevant:
                        continue
                    if neg.scope not in ("上海市", "全国", area.district):
                        if pos.scope != area.district:
                            continue
                        tag = "other_district"
                    elif neg.url == pos.url:
                        tag = "same_source"
                    else:
                        tag = "other_issue"
                    if used[tag] >= 2:
                        continue
                    used[tag] += 1
                    rows.append(
                        features(q, pos, area.district, day)
                        - features(q, neg, area.district, day)
                    )
                    provenance.append([area.code, issue.id, pos.id, neg.id, tag])
                stale = pos.model_copy(update={"valid_until": day - timedelta(days=1)})
                rows.append(
                    features(q, pos, area.district, day)
                    - features(q, stale, area.district, day)
                )
                provenance.append(
                    [area.code, issue.id, pos.id, pos.id, "synthetic_expired"]
                )
    matrix = np.array(rows)
    weights = np.zeros(matrix.shape[1])
    for _ in range(240):
        weights += 0.6 * (
            (1 / (1 + np.exp(matrix @ weights))) @ matrix / len(rows) - 0.006 * weights
        )
    model = {
        "method": "pairwise-logistic-v1",
        "pairs": dict(Counter(p[-1] for p in provenance)),
        "weights": weights.tolist(),
    }
    RANK_FILE.write_text(json.dumps(model, indent=2) + "\n", encoding="utf8")
    folder = ROOT / "artifacts"
    folder.mkdir(exist_ok=True)
    (folder / "sh_pairs.json").write_text(
        json.dumps(provenance, ensure_ascii=False), encoding="utf8"
    )
    by_id = {d.id: d for d in corpus}
    by_topic = {i.id: i for i in issues}
    names = {d.code: d.district for d in register.districts}
    with (folder / "sh_pairs.jsonl").open("w", encoding="utf8") as stream:
        for code, topic, positive, negative, tag in provenance:
            neg = by_id[negative]
            if tag == "synthetic_expired":
                neg = neg.model_copy(update={"valid_until": day - timedelta(days=1)})
            sample = {
                "query": f"{names[code]} {day} {rewrite(by_topic[topic].title)}",
                "positive": pair_text(by_id[positive]),
                "negative": pair_text(neg),
                "kind": tag,
            }
            stream.write(json.dumps(sample, ensure_ascii=False) + "\n")
    print(model)


if __name__ == "__main__":
    from .sh_kb import compile_register

    register, issues, docs, _ = compile_register()
    fit(register, docs, issues)
