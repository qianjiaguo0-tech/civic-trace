"""Location controls for the Shanghai desk and its public register."""

from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient

from civic.api import app
from civic.sh_kb import ShanghaiTicket, read
from civic.shanghai import analyze, demo, resolve_site

client = TestClient(app)


def ticket(**changes):
    sample = read("examples")[0]
    sample.pop("label")
    sample.update(changes)
    return ShanghaiTicket(**sample)


def test_site_and_office_have_independent_provenance():
    t = ticket()
    response = client.post("/api/shanghai/analyze", json=t.model_dump(mode="json"))
    assert response.status_code == 200
    r = response.json()
    assert r["site"]["display"] == "上海市浦东新区花木街道" + t.address
    assert r["site"]["status"] == "已填报"
    location = r["office_location"]
    assert location["address"].startswith("上海市浦东新区成山路990号")
    assert location["kind"] == "办公地址"
    assert location == r["citations"][-1]["office_location"]
    assert t.address not in r["query"]
    assert all(
        t.address not in q["query"] for step in r["rounds"] for q in step["queries"]
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"address": "上海市虹口区示例路45号"},
        {"address": "江苏省苏州市示例街9号"},
        {"address": "临港新片区示例路22号"},
        {"subdistrict": "曲阳路街道"},
        {"subdistrict": "未核对街道"},
        {"subdistrict": "", "address": "曲阳路街道示例路88号"},
        {"address": "洋泾街道示例路21号"},
    ],
)
def test_conflict_hides_department_and_office(changes):
    r = analyze(ticket(**changes))
    assert r.manual and not r.department and r.office_location is None
    assert r.site.status == "待核实"
    assert all(h.kind != "directory" for h in r.citations)


def test_no_invented_location_or_repeated_prefix():
    r = analyze(ticket(address="", subdistrict=""))
    assert r.site.display == "上海市浦东新区"
    assert r.site.status == "待补充" and r.department
    address = "上海市浦东新区花木街道示例路35号"
    assert resolve_site(ticket(address=address)).display == address
    assert resolve_site(ticket(address="上海市浦东新区花木街道")).status == "待补充"
    assert (
        resolve_site(
            ticket(address="北京西路11号", district="静安区", subdistrict="")
        ).status
        == "已填报"
    )


def test_directory_coverage_and_demo_locations():
    data = demo()
    assert data["address_count"] == data["office_count"] == 112
    assert sum(map(len, data["subdistricts"].values())) == 216
    for d in data["districts"]:
        for office in d["offices"]:
            loc = office["office_location"]
            assert loc["address"].startswith("上海市" + d["district"])
            assert urlparse(loc["url"]).hostname.endswith(".gov.cn")
    for sample in read("examples") + [read("voice")]:
        label = sample.pop("label")
        s = resolve_site(ShanghaiTicket(**sample))
        assert s.address and s.status == ("待核实" if label == "跨区争议" else "已填报")
