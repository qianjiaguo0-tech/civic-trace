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

HOME_SHA = "7045039e867059777ce955eb054d71fc6b0a3e3a660f251a500ea3d48fb5f304"


def extract(blob):
    if blob.startswith(b"%PDF"):
        from pypdf import PdfReader

        pages = PdfReader(BytesIO(blob)).pages
        return "\n".join(re.sub(r"^\s*\d+\s*\n", "", p.extract_text()) for p in pages)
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", type=Path)
    parser.add_argument("--anchor", default="HOME4")
    parser.add_argument("--sha256")
    args = parser.parse_args()
    policy = next(
        p for p in read("policies") if any(c["id"] == args.anchor for c in p["clauses"])
    )
    if args.anchor != "HOME4" and not (args.file and args.sha256):
        parser.error("Other documents require --file and a reviewed --sha256")
    if args.file:
        blob = args.file.read_bytes()
    else:
        blob = httpx.get(policy["url"], timeout=45).raise_for_status().content
    if hashlib.sha256(blob).hexdigest() != (args.sha256 or HOME_SHA):
        raise ValueError("文件校验不符，请核实修订版本和内容")
    result = parse(extract(blob), policy)
    data = json.loads(RAW.read_text(encoding="utf8")) if RAW.exists() else {}
    data.update(result)
    RAW.parent.mkdir(exist_ok=True, parents=True)
    temp = RAW.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
    temp.replace(RAW)
    print({k: len(v["article"]) for k, v in result.items()})


if __name__ == "__main__":
    main()
