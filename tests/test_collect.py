"""오프라인 자체 검사: python3 tests/test_collect.py"""
import datetime as dt, json, pathlib, sys, tempfile
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import collect as c

raw = json.loads((pathlib.Path(__file__).parent / "fixture.json").read_text("utf-8"))
items = c.pick([c.normalize(r, r["_kind"]) for r in raw])
cats = {it["no"]: it["cat"] for it in items}

assert cats["R26BK01000001"] == "it", cats
assert [it["ord"] for it in items if it["no"] == "R26BK01000001"] == ["001"], "마지막 차수만 남아야 함"
assert cats["R26BK01000002"] == "design"
assert cats["R26BK01000003"] == "facility"
assert "R26BK01000004" not in cats, "AIR가 AI로 잡히면 안 됨"
assert "R26BK01000005" not in cats, "취소 공고 제외"
assert cats["R26BK01000006"] == "office"
assert "R26BK01000007" not in cats, "업종 밖 물품 제외"
assert cats["R26BK01000008"] == "works"
assert "R26BK01000009" not in cats, "3억 넘는 공사 제외"
assert cats["R26BK01000010"] == "design"
assert items[0]["no"] == "R26BK01000006", "마감 임박 순"
assert c.won(45000000) == "4,500만 원" and c.won(820000000) == "8.2억 원" and c.won(0) == "금액 미공개"
assert c.dday("2026-12-24 10:00:00", dt.date(2026, 12, 23)) == "D-1"

with tempfile.TemporaryDirectory() as d:
    out = pathlib.Path(d)
    c.build(items, dt.date(2026, 12, 22), out)
    idx = (out / "index.html").read_text("utf-8")
    assert "12월 22일 새 입찰공고 6건" in idx, idx[:500]
    assert "<script>alert" not in idx and "javascript:alert" not in idx, "이스케이프·위험 링크 차단"
    assert "1억 이하" in idx and "부산 업체만" in idx and "D-1" in idx
    assert (out / "works" / "index.html").exists() and (out / "archive" / "2026-12-22.html").exists()
    assert "archive/2026-12-22.html" in (out / "sitemap.xml").read_text("utf-8")
    assert "<item>" in (out / "feed.xml").read_text("utf-8")
    assert json.loads((out / "data" / "2026-12-22.json").read_text("utf-8"))[0]["no"]
print("자체 검사 통과:", len(items), "건")
