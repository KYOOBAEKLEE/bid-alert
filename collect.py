#!/usr/bin/env python3
"""나라장터 하루치 입찰공고를 모아 소기업용 업종 5개로 나누고 정적 페이지를 만든다.

사용: DATA_GO_KR_KEY=... python3 collect.py [--date 2026-12-22] [--fixture tests/fixture.json]
데이터: 조달청_나라장터 입찰공고정보서비스(공공데이터포털 15129394, 이용허락범위 제한 없음)
"""
import argparse, datetime as dt, html, json, os, pathlib, re, sys, urllib.parse, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
KST = dt.timezone(dt.timedelta(hours=9))
SITE_URL = "https://kyoobaeklee.github.io/bid-alert/"
SUBSCRIBE_URL = os.environ.get("SUBSCRIBE_URL", "")  # 뉴스레터 구독 주소(4단계에서 채움)
# 공식 문서 End Point는 02, 예전 주소는 접미사 없음 → 앞에서부터 시도
BASES = ["https://apis.data.go.kr/1230000/ad/BidPublicInfoService02",
         "https://apis.data.go.kr/1230000/ad/BidPublicInfoService"]
OPS = {"용역": "getBidPblancListInfoServc", "물품": "getBidPblancListInfoThng",
       "공사": "getBidPblancListInfoCnstwk"}
SMALL = 100_000_000          # '1억 이하' 배지
SMALL_WORKS = 300_000_000    # 소규모 공사 기준 3억 이하(가정)

# (주소, 이름, 키워드). 위에서부터 먼저 맞는 업종 하나에만 넣는다.
CATS = [
    ("it", "IT·소프트웨어", ["시스템", "소프트웨어", "SW", "S/W", "정보화", "전산", "홈페이지", "누리집",
                          "플랫폼", "어플리케이션", "애플리케이션", "모바일앱", "데이터", "AI", "인공지능",
                          "클라우드", "네트워크", "정보보안", "보안관제", "서버", "DB", "키오스크", "ISP", "ISMP"]),
    ("design", "디자인·인쇄·홍보·행사", ["디자인", "인쇄", "홍보", "영상제작", "영상 제작", "홍보영상", "콘텐츠",
                                  "컨텐츠", "행사", "축제", "이벤트", "기념품", "광고", "리플릿", "리플렛",
                                  "책자", "현수막", "촬영", "브랜드", "캐릭터", "굿즈", "전시", "SNS",
                                  "유튜브", "간행물", "소식지", "출판"]),
    ("facility", "청소·경비·시설관리", ["청소", "미화", "경비", "시설관리", "시설물관리", "방역", "소독", "위탁관리",
                                "주차관리", "승강기", "조경관리", "당직", "급식", "세탁", "폐기물"]),
    ("office", "사무용품·가구·전산장비", ["사무용품", "소모품", "토너", "복사", "복합기", "프린터", "가구", "책상",
                                  "의자", "캐비닛", "노트북", "컴퓨터", "PC", "모니터", "태블릿", "문구",
                                  "비품", "용지", "전산장비", "전자칠판"]),
    ("works", "소규모 공사(3억 이하)", []),
]
CAT_NAME = {s: n for s, n, _ in CATS}


def _pattern(words):
    # 영문 약어는 단어 경계로(예: AI가 AIR에 걸리지 않게), 한글은 부분 일치
    parts = [rf"(?<![A-Za-z]){re.escape(w)}(?![A-Za-z])" if w.isascii() else re.escape(w) for w in words]
    return re.compile("|".join(parts), re.I) if parts else None


PATTERNS = [(s, _pattern(ws)) for s, _, ws in CATS]


def num(v):
    try:
        return int(float(str(v).replace(",", "")))
    except (TypeError, ValueError):
        return 0


def classify(it):
    if it["kind"] == "공사":
        return "works" if 0 < it["price"] <= SMALL_WORKS else None
    for slug, pat in PATTERNS:
        if pat and pat.search(it["name"]):
            if slug == "office" and it["kind"] != "물품":
                continue  # 사무용품은 물품 공고만
            return slug
    return None


def normalize(raw, kind):
    return {
        "no": raw.get("bidNtceNo", ""), "ord": raw.get("bidNtceOrd", ""),
        "name": (raw.get("bidNtceNm") or "").strip(), "kind": kind,
        "org": raw.get("ntceInsttNm", ""), "demand": raw.get("dminsttNm", ""),
        "price": num(raw.get("presmptPrce")) or num(raw.get("asignBdgtAmt")) or num(raw.get("bdgtAmt")),
        "posted": raw.get("bidNtceDt", ""), "close": raw.get("bidClseDt", ""), "open": raw.get("opengDt", ""),
        "method": raw.get("cntrctCnclsMthdNm", ""), "notice_kind": raw.get("ntceKindNm", ""),
        "region": raw.get("prtcptLmtRgnNm", "") or raw.get("rgnLmtBidLocplcJdgmBssNm", ""),
        "url": raw.get("bidNtceDtlUrl") or raw.get("bidNtceUrl") or "",
    }


def pick(items):
    """취소 공고를 빼고, 같은 공고번호는 마지막 차수만 남긴 뒤 업종을 붙인다."""
    latest = {}
    for it in items:
        if "취소" in it["notice_kind"] or not it["name"]:
            continue
        key = (it["kind"], it["no"])
        if key not in latest or str(it["ord"]) > str(latest[key]["ord"]):
            latest[key] = it
    out = []
    for it in latest.values():
        it["cat"] = classify(it)
        if it["cat"]:
            out.append(it)
    out.sort(key=lambda x: (x["close"] or "9999", x["name"]))
    return out


def fetch(day, key):
    key = urllib.parse.unquote(key)  # 인코딩 키를 넣어도 두 번 인코딩되지 않게
    d = day.strftime("%Y%m%d")
    items = []
    for kind, op in OPS.items():
        page, got = 1, 0
        while True:
            q = urllib.parse.urlencode({"serviceKey": key, "pageNo": page, "numOfRows": 500, "type": "json",
                                        "inqryDiv": 1, "inqryBgnDt": d + "0000", "inqryEndDt": d + "2359"})
            body = _get_json([f"{b}/{op}?{q}" for b in BASES])["response"]["body"]
            rows = body.get("items") or []
            if isinstance(rows, dict):
                rows = rows.get("item") or []
            if isinstance(rows, dict):
                rows = [rows]
            items += [normalize(r, kind) for r in rows]
            got += len(rows)
            if not rows or got >= int(body.get("totalCount") or 0):
                break
            page += 1
    return items


def _get_json(urls):
    last = ""
    for url in urls:
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                text = r.read().decode("utf-8")
        except Exception as e:  # 주소 하나가 죽어도 다음 주소로
            last = f"{type(e).__name__}"
            continue
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            last = re.sub(r"\s+", " ", text)[:200]  # 키 오류는 XML로 옴(키 값은 응답에 없음)
            continue
        code = data.get("response", {}).get("header", {}).get("resultCode")
        if code == "00":
            return data
        last = json.dumps(data.get("response", {}).get("header", {}), ensure_ascii=False)
    raise RuntimeError(f"API 호출 실패: {last}")


# ---------- 페이지 ----------
def won(p):
    if not p:
        return "금액 미공개"
    return f"{p / 1e8:.1f}억 원" if p >= 1e8 else f"{p / 1e4:,.0f}만 원"


def dday(close, today):
    try:
        c = dt.datetime.strptime(close[:10], "%Y-%m-%d").date()
    except ValueError:
        return ""
    n = (c - today).days
    return "오늘 마감" if n == 0 else (f"D-{n}" if n > 0 else "마감")


def card(it, today):
    e = html.escape
    badges = [f'<span class="b k">{e(it["kind"])}</span>']
    if 0 < it["price"] <= SMALL:
        badges.append('<span class="b s">1억 이하</span>')
    if it["region"]:
        badges.append(f'<span class="b r">{e(it["region"])} 업체만</span>')
    d = dday(it["close"], today)
    if d:
        badges.append(f'<span class="b d">{d}</span>')
    link = it["url"] if it["url"].startswith("http") else "https://www.g2b.go.kr/"
    return (f'<li><a href="{e(link)}" rel="nofollow noopener" target="_blank">{e(it["name"])}</a>'
            f'<div class="m">{" ".join(badges)}</div>'
            f'<div class="m">{e(it["demand"] or it["org"])} · 추정 {won(it["price"])} · 마감 {e(it["close"][:16] or "-")}'
            f'{" · " + e(it["method"]) if it["method"] else ""} · 공고번호 {e(it["no"])}</div></li>')


CSS = """body{font-family:-apple-system,'Apple SD Gothic Neo','Malgun Gothic',sans-serif;max-width:760px;margin:0 auto;padding:16px;line-height:1.55;color:#1d2433}
h1{font-size:1.45rem;margin:.4em 0}h2{font-size:1.15rem;margin:1.4em 0 .4em;border-bottom:2px solid #1f6feb;padding-bottom:4px}
ul{list-style:none;padding:0}li{padding:10px 0;border-bottom:1px solid #e4e7ec}li a{font-weight:600;color:#0b3d91;text-decoration:none;word-break:keep-all}
.m{font-size:.86rem;color:#566;margin-top:2px}.b{display:inline-block;padding:0 6px;border-radius:4px;font-size:.78rem;margin-right:4px;background:#eef2f7}
.s{background:#e6f6ea;color:#17692f}.r{background:#fff4e5;color:#8a4b00}.d{background:#fdecec;color:#a31515}
nav a{margin-right:10px;font-size:.92rem}.sub{background:#f1f6ff;border:1px solid #c9dafc;border-radius:8px;padding:12px;margin:14px 0}
footer{font-size:.8rem;color:#667;margin-top:28px;border-top:1px solid #e4e7ec;padding-top:10px}.more{font-size:.9rem}"""


def page(title, desc, body, path):
    nav = " ".join(f'<a href="{SITE_URL}{s}/">{html.escape(n)}</a>' for s, n, _ in CATS)
    sub = (f'<div class="sub">매주 업종별 주요 공고를 메일로 받아 보세요(무료). <a href="{html.escape(SUBSCRIBE_URL)}">'
           f'구독하기</a></div>') if SUBSCRIBE_URL else ""
    return f"""<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title>
<meta name="description" content="{html.escape(desc)}"><link rel="canonical" href="{SITE_URL}{path}">
<link rel="alternate" type="application/rss+xml" title="오늘의 입찰공고" href="{SITE_URL}feed.xml">
<style>{CSS}</style></head><body><p><a href="{SITE_URL}">오늘의 입찰공고</a> — 소기업을 위한 나라장터 공고 정리</p>
<nav>{nav}</nav>{sub}{body}
<footer>자료: 조달청 나라장터 입찰공고정보서비스(공공데이터포털). 공고 원문과 자격 요건은 반드시 나라장터에서 확인하세요.
이 사이트는 조달청과 관계없는 개인 운영 정보 페이지입니다. · <a href="{SITE_URL}privacy.html">개인정보처리방침</a> · <a href="{SITE_URL}feed.xml">RSS</a></footer>
</body></html>"""


def build(items, day, out=ROOT):
    today = day + dt.timedelta(days=1)  # 전날 공고를 다음 날 아침에 보여 준다
    label = f"{day.month}월 {day.day}일"
    groups = {s: [it for it in items if it["cat"] == s] for s, _, _ in CATS}
    (out / "data").mkdir(exist_ok=True)
    (out / "archive").mkdir(exist_ok=True)
    (out / "data" / f"{day}.json").write_text(json.dumps(items, ensure_ascii=False, indent=1), "utf-8")

    def section(s, limit=None):
        rows = groups[s][:limit] if limit else groups[s]
        more = (f'<p class="more"><a href="{SITE_URL}{s}/">{CAT_NAME[s]} {len(groups[s])}건 모두 보기</a></p>'
                if limit and len(groups[s]) > limit else "")
        lis = "".join(card(it, today) for it in rows) or "<li>이날 새로 올라온 공고가 없습니다.</li>"
        return f'<h2>{CAT_NAME[s]} {len(groups[s])}건</h2><ul>{lis}</ul>{more}'

    counts = ", ".join(f"{CAT_NAME[s]} {len(groups[s])}건" for s, _, _ in CATS)
    intro = (f"<h1>{label} 새 입찰공고 {len(items)}건</h1><p>나라장터에 {label} 올라온 용역·물품·공사 공고 중 "
             f"소기업이 많이 찾는 5개 업종만 골라 마감 임박 순으로 정리했습니다. {counts}.</p>")
    index = page(f"오늘의 입찰공고 {label} — 업종별 나라장터 공고 정리", f"{label} 나라장터 새 입찰공고 {len(items)}건. {counts}.",
                 intro + "".join(section(s, 10) for s, _, _ in CATS), "")
    (out / "index.html").write_text(index, "utf-8")
    (out / "archive" / f"{day}.html").write_text(
        page(f"{label} 나라장터 입찰공고 {len(items)}건", f"{day} 나라장터 새 입찰공고 업종별 정리. {counts}.",
             intro + "".join(section(s) for s, _, _ in CATS), f"archive/{day}.html"), "utf-8")
    for s, n, _ in CATS:
        (out / s).mkdir(exist_ok=True)
        (out / s / "index.html").write_text(
            page(f"{n} 입찰공고 {label} {len(groups[s])}건 — 나라장터", f"{label} 나라장터 {n} 입찰공고 {len(groups[s])}건, 마감 임박 순.",
                 f"<h1>{label} {n} 입찰공고</h1>" + section(s), f"{s}/"), "utf-8")
    _feed_and_sitemap(out)


def _feed_and_sitemap(out):
    days = sorted((p.stem for p in (out / "archive").glob("*.html")), reverse=True)
    e = html.escape
    rss_items = "".join(f"<item><title>{d} 나라장터 입찰공고 업종별 정리</title><link>{SITE_URL}archive/{d}.html</link>"
                        f"<guid>{SITE_URL}archive/{d}.html</guid><pubDate>{e(_rfc822(d))}</pubDate></item>" for d in days[:30])
    (out / "feed.xml").write_text(
        f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>오늘의 입찰공고</title>'
        f"<link>{SITE_URL}</link><description>소기업을 위한 나라장터 입찰공고 업종별 정리</description>{rss_items}</channel></rss>", "utf-8")
    urls = [SITE_URL] + [f"{SITE_URL}{s}/" for s, _, _ in CATS] + [f"{SITE_URL}archive/{d}.html" for d in days]
    (out / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + "".join(f"<url><loc>{u}</loc></url>" for u in urls) + "</urlset>", "utf-8")


def _rfc822(d):
    t = dt.datetime.strptime(d, "%Y-%m-%d").replace(hour=8, tzinfo=KST) + dt.timedelta(days=1)
    return t.strftime("%a, %d %b %Y %H:%M:%S +0900")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="공고 게시일(기본: 어제, 한국시간)")
    ap.add_argument("--fixture", help="API 대신 읽을 JSON(시험용)")
    a = ap.parse_args()
    day = dt.date.fromisoformat(a.date) if a.date else (dt.datetime.now(KST).date() - dt.timedelta(days=1))
    if a.fixture:
        raw = json.loads(pathlib.Path(a.fixture).read_text("utf-8"))
        items = [normalize(r, r.get("_kind", "용역")) for r in raw]
    else:
        key = os.environ.get("DATA_GO_KR_KEY")
        if not key:
            sys.exit("DATA_GO_KR_KEY 환경변수가 없습니다.")
        items = fetch(day, key)
    picked = pick(items)
    build(picked, day)
    print(f"{day}: 전체 {len(items)}건 중 {len(picked)}건 선별 → " +
          ", ".join(f"{s} {sum(1 for x in picked if x['cat'] == s)}" for s, _, _ in CATS))


if __name__ == "__main__":
    main()
