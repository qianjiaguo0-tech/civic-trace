"""Parse a pinned PDF or an operator-reviewed local HTML/PDF into clause records."""

import argparse
import hashlib
import itertools
import json
import re
from io import BytesIO
from pathlib import Path

import httpx

from .sh_kb import read
from .sh_store import RAW, digest


def extract(blob):
    if blob.startswith(b"%PDF"):
        from pypdf import PdfReader

        pages = PdfReader(BytesIO(blob)).pages
        cleaned = []
        for page in pages:
            block = re.sub(
                r"^\s*国家市场监督管理总局规章\s*X\s*国家市场监督管理总局发布\s*",
                "",
                page.extract_text(),
            )
            cleaned.append(re.sub(r"^\s*-?\s*\d+\s*-?\s*\n", "", block))
        return "\n".join(cleaned)
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(blob, "html.parser")
    for elem in soup(["script", "style", "nav", "footer"]):
        elem.decompose()
    return soup.get_text("\n", strip=True)


def parse(text, policy):
    def compact(s):
        return re.sub(r"\s+", "", s)

    if compact(policy["source"].split("（")[0]) not in compact(text):
        raise ValueError("未识别到文件标题")
    markers = list(
        re.finditer(
            r"(?m)^[ \t　]*(第[零一二三四五六七八九十百〇]+条)(?=[ \t　（\n])", text
        )
    )
    found = {}
    for row in policy["clauses"]:
        loc = re.match("第.+?条", row["locator"])
        if not loc:
            raise ValueError("非条号定位文件需要单独校对")
        choices = [(m, n) for m, n in itertools.pairwise(markers) if m[1] == loc[0]]
        if len(choices) != 1:
            raise ValueError(f"条款边界缺失或不唯一 {loc[0]}")
        m, n = choices[0]
        body = compact(text[m.start() : n.start()])
        if not 16 <= len(body) <= 5000:
            raise ValueError("条款长度异常")
        found[row["id"]] = {
            "url": policy["url"],
            "locator": row["locator"],
            "article": body,
            "hash": digest(body),
        }
    return found


def verified(anchor, source, local=None, expected=None):
    policy = next(
        p for p in read("policies") if any(c["id"] == anchor for c in p["clauses"])
    )
    if local:
        blob = local.read_bytes()
    elif source:
        blob = (
            httpx.get(source["url"], timeout=45, follow_redirects=True)
            .raise_for_status()
            .content
        )
    else:
        raise ValueError("没有登记该原文，请指定本地文件及其 SHA-256")
    sha = hashlib.sha256(blob).hexdigest()
    if sha != (expected or (source and source["sha256"])):
        raise ValueError("文件校验不符，请核实修订版本和内容")
    result = parse(extract(blob), policy)
    for row in result.values():
        row["file_sha256"] = sha
        row["anchor"] = anchor
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", type=Path)
    parser.add_argument("--anchor", default="HOME4")
    parser.add_argument("--sha256")
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()
    if args.all and (args.file or args.sha256):
        parser.error("--all cannot override file verification")
    if args.sha256 and not args.file:
        parser.error("--sha256 requires a local file")
    manifest = read("sources")
    # Verify the entire batch before replacing the previous register.
    data = json.loads(RAW.read_text(encoding="utf8")) if RAW.exists() else {}
    for key in list(manifest) if args.all else [args.anchor]:
        result = verified(key, manifest.get(key), args.file, args.sha256)
        data.update(result)
        print(key, {k: len(v["article"]) for k, v in result.items()})
    RAW.parent.mkdir(exist_ok=True, parents=True)
    temp = RAW.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
    temp.replace(RAW)


if __name__ == "__main__":
    main()
