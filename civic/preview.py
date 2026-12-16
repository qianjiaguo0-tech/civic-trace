"""Build a portable HTML replay from the sample tickets' graph responses."""

import json

from .corpus import ROOT
from .sh_kb import ShanghaiTicket
from .shanghai import analyze, demo


def export():
    data = demo()
    results = [
        analyze(
            ShanghaiTicket(**{k: v for k, v in t.items() if k != "label"})
        ).model_dump(mode="json")
        for t in data["examples"]
    ]
    payload = json.dumps(
        {"demo": data, "results": results}, ensure_ascii=False
    ).replace("<", r"\u003c")
    web = ROOT / "web"
    html = (web / "index.html").read_text(encoding="utf8")
    css = (web / "style.css").read_text(encoding="utf8")
    js = (web / "app.js").read_text(encoding="utf8")
    html = html.replace(
        '<link href="/style.css" rel="stylesheet">', f"<style>{css}</style>"
    )
    html = html.replace('<script defer src="/app.js"></script>', "")
    html = html.replace(
        "</body>",
        f"<script>window.civicPreview={payload};</script><script>{js}</script></body>",
    )
    target = ROOT / "artifacts/preview.html"
    target.parent.mkdir(exist_ok=True)
    target.write_text(html, encoding="utf8")
    print(target)


if __name__ == "__main__":
    export()
