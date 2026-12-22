"""김천시청 누리집 '새소식' 게시판의 주간행사계획(한글 .hwp 또는 .hwpx 첨부)을 받아 events.json을 만든다.

GitHub Actions에서 주말에만 실행(금요일 19시, 토·일 오전 9시). 보통 금요일에 다음 주 계획이 올라옴.
바뀐 게 없으면 저장소에 아무것도 올리지 않는다.

순서: 게시판에서 '주간행사계획' 제목 검색 → 가장 최근 글 → 첨부 .hwp 내려받기 → 표(일시 | 행사 내용 | 주관부서) 읽기

events.json: {"title", "week": [시작일, 끝일], "src", "updated", "items": [[날짜, 시각, 행사명, 장소, 주관부서, 덧붙임], ...]}
"""
import html
import io
import json
import zipfile
import xml.etree.ElementTree as ET
import re
import struct
import sys
import urllib.parse
import urllib.request
import zlib
from datetime import date, datetime, timedelta, timezone

import olefile

BASE = "https://www.gc.go.kr"
LIST = BASE + "/portal/bbs/list.do?ptIdx=1807&mId=1202100000&searchType=b_title&searchTxt=" + urllib.parse.quote("주간행사계획")
VIEW = BASE + "/portal/bbs/view.do?bIdx={}&ptIdx=1807&mId=1202100000"
KST = timezone(timedelta(hours=9))
# 누리집 방화벽이 낯선 프로그램 이름(봇)이면 404를 돌려주는 것으로 보여 일반 브라우저처럼 요청
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
      "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
      "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.5",
      "Referer": "https://www.gc.go.kr/portal/main.do"}


def fetch(url, binary=False):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=40) as r:
        b = r.read()
    return b if binary else b.decode("utf-8", "replace")


# ---------- 한글(.hwp, HWP 5.0) 표 읽기 ----------

def _records(data):
    i = 0
    while i + 4 <= len(data):
        h = struct.unpack_from("<I", data, i)[0]
        tag, size = h & 0x3FF, h >> 20
        i += 4
        if size == 0xFFF:
            size = struct.unpack_from("<I", data, i)[0]
            i += 4
        yield tag, data[i:i + size]
        i += size


def _text(b):
    out, i = [], 0
    while i + 1 < len(b):
        c = struct.unpack_from("<H", b, i)[0]
        if c < 32:
            if c in (1, 2, 3, 4, 5, 6, 7, 8, 11, 12, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23):
                i += 16  # 컨트롤 문자(8글자 분량) 건너뜀
                continue
            if c in (9, 30, 31):
                out.append(" ")
            elif c == 24:
                out.append("-")
            i += 2
            continue
        out.append(chr(c))
        i += 2
    return "".join(out).strip()


def hwp_cells(path_or_bytes):
    """표 칸을 (행, 열, 글) 목록으로. 첫 번째 표만 씀."""
    ole = olefile.OleFileIO(path_or_bytes)
    comp = struct.unpack_from("<I", ole.openstream("FileHeader").read(), 36)[0] & 1
    cells, cur, tables = [], None, 0
    secs = sorted([e for e in ole.listdir() if e[0] == "BodyText"], key=lambda e: int(e[1][7:]))
    for s in secs:
        d = ole.openstream(s).read()
        if comp:
            d = zlib.decompress(d, -15)
        for tag, b in _records(d):
            if tag == 77:  # 표 시작
                tables += 1
            elif tag == 72 and tables == 1 and len(b) >= 16:  # 칸
                col, row = struct.unpack_from("<HH", b, 8)
                cur = [row, col, ""]
                cells.append(cur)
            elif tag == 67 and cur is not None and tables == 1:  # 글
                t = _text(b)
                if t:
                    cur[2] = (cur[2] + " " + t).strip()
    return cells


# ---------- 한글(.hwpx, 새 형식 = zip 안의 XML) 표 읽기 ----------

def _ln(tag):
    return tag.rsplit("}", 1)[-1]


def hwpx_cells(b):
    """.hwpx의 첫 번째 표를 (행, 열, 글) 목록으로."""
    z = zipfile.ZipFile(io.BytesIO(b))
    secs = sorted((n for n in z.namelist() if re.match(r"Contents/section\d+\.xml$", n)), key=lambda n: int(re.findall(r"\d+", n)[-1]))
    for n in secs:
        root = ET.fromstring(z.read(n))
        tbl = next((e for e in root.iter() if _ln(e.tag) == "tbl"), None)
        if tbl is None:
            continue
        cells = []
        for tc in tbl.iter():
            if _ln(tc.tag) != "tc":
                continue
            addr = next((e for e in tc if _ln(e.tag) == "cellAddr"), None)
            if addr is None:
                continue
            paras = []
            for p in tc.iter():
                if _ln(p.tag) == "p":
                    s = "".join(t.text or "" for t in p.iter() if _ln(t.tag) == "t").strip()
                    if s:
                        paras.append(s)
            cells.append([int(addr.get("rowAddr", 0)), int(addr.get("colAddr", 0)), " ".join(paras)])
        return cells
    return []


def doc_cells(b):
    """첨부 형식에 맞춰 읽기: .hwpx(zip) / .hwp(OLE)."""
    if b[:2] == b"PK":
        return hwpx_cells(b)
    if b[:8] == bytes.fromhex("D0CF11E0A1B11AE1"):
        return hwp_cells(b)
    raise ValueError("모르는 첨부 형식(앞 8바이트 %s)" % b[:8].hex())


def split_place(s):
    """맨 끝 괄호(안에 괄호가 또 있어도 됨)를 장소로 뗌. '(~11.4.)' 같은 기간은 장소가 아님."""
    s = s.strip()
    if not s.endswith(")"):
        return s, ""
    depth = 0
    for i in range(len(s) - 1, -1, -1):
        if s[i] == ")":
            depth += 1
        elif s[i] == "(":
            depth -= 1
            if depth == 0:
                inner = s[i + 1:-1].strip()
                if inner.startswith("~") or not s[:i].strip():
                    return s, ""
                return s[:i].strip(), inner
    return s, ""


def parse_table(cells, year, start):
    rows = {}
    for r, c, t in cells:
        rows.setdefault(r, {})[c] = t
    items, day = [], None
    for r in sorted(rows):
        a, b, dept = rows[r].get(0, ""), rows[r].get(1, ""), rows[r].get(2, "")
        m = re.match(r"^\s*(\d{1,2})\.\s*(\d{1,2})\.\s*\(", a)
        if m:
            mo, dd = int(m.group(1)), int(m.group(2))
            y = year + 1 if (start.month == 12 and mo == 1) else year
            day = date(y, mo, dd).isoformat()
            a = ""
        if not day or not b.strip() or "주요행사없음" in b.replace(" ", ""):
            continue
        tm = a if re.fullmatch(r"\d{1,2}:\d{2}", a or "") else ""
        if not tm and not dept and items and items[-1][0] == day:  # '개회식 : 11:30' 같은 덧붙임 줄
            items[-1][5] = (items[-1][5] + " · " if items[-1][5] else "") + re.sub(r"\s*:\s+", " ", b).strip()
            continue
        title, place = split_place(b)
        items.append([day, tm, title, place, dept, ""])
    return items


def week_of(title):
    """제목(또는 첨부 이름)에서 주간 날짜. '2026. 12. 21. ~ 12. 27.', '26. 12. 21. ~', '2026 12 21 ~ 12 27' 모두 읽음."""
    m = re.search(r"\(\s*(\d{2}|\d{4})[.\s]\s*(\d{1,2})[.\s]\s*(\d{1,2})\.?\s*~\s*(\d{1,2})[.\s]\s*(\d{1,2})\.?\s*\)", title)
    if not m:
        return None
    y = int(m.group(1))
    if y < 100:            # 담당자가 연도를 두 자리(26.)로 적은 경우
        y += 2000
    try:
        start = date(y, int(m.group(2)), int(m.group(3)))
        end = date(y + (1 if int(m.group(4)) < start.month else 0), int(m.group(4)), int(m.group(5)))
    except ValueError:
        return None
    return start, end


def read_post(bidx, title):
    wk = week_of(title)
    view = fetch(VIEW.format(bidx))
    if not wk:   # 제목에서 못 읽으면 첨부 이름 '(2026 12 21 ~ 12 27).hwpx'에서 한 번 더
        an = re.search(r'title="([^"]*\.hwpx?)', view)
        wk = week_of(an.group(1)) if an else None
    if not wk:
        return None
    fm = re.search(r"fn_egov_downFile\('([0-9a-f]+)','([0-9a-f]+)'\)[^>]*title=\"[^\"]*\.hwpx?\"", view) or \
        re.search(r"fn_egov_downFile\('([0-9a-f]+)','([0-9a-f]+)'\)[^>]*title=\"[^\"]*\.hwp", view)
    if not fm:
        return None
    b = fetch(f"{BASE}/cmm/fms/FileDown.do?atchFileId={fm.group(1)}&fileSn={fm.group(2)}", binary=True)
    return wk, parse_table(doc_cells(b), wk[0].year, wk[0])


def main():
    """금요일에 다음 주 계획이 올라와도 이번 주 남은 날이 사라지지 않게, 최근 두 주를 합쳐서 저장(앱은 오늘부터 보여줌)"""
    # 다음 주 계획을 이미 받아 뒀으면(주말 세 번 중 한 번 성공하면) 그 주말 나머지는 누리집에 묻지 않는다.
    # 손으로 'Run workflow' 하면 --force가 붙어 무조건 다시 받는다.
    today = datetime.now(KST).date()
    next_sun = today + timedelta(days=6 - today.weekday() + (7 if today.weekday() >= 4 else 0))
    if "--force" not in sys.argv:
        try:
            wk = json.load(open("events.json", encoding="utf-8")).get("week") or []
            if len(wk) == 2 and wk[1] >= next_sun.isoformat():
                print(f"이미 {wk[1]}까지 받아 둠 → 이번엔 건너뜀")
                return
        except (FileNotFoundError, ValueError):
            pass
    lst = fetch(LIST)
    posts = re.findall(r"goTo\.view\('list','(\d+)'[^>]*>\s*([^<]*?주간행사계획[^<]*?)\s*</a>", lst, re.S)
    if not posts:
        sys.exit("게시판에서 주간행사계획 글을 못 찾았습니다(사이트 구조가 바뀌었거나 접속이 막혔을 수 있음).")
    weeks, items, src = [], [], ""
    for bidx, title in posts[:2]:
        title = html.unescape(title).strip()
        wk = week_of(title)
        if wk and wk[1] < today:      # 이미 다 지난 주는 건너뜀(제목에서 못 읽으면 글을 열어 첨부 이름으로 확인)
            continue
        try:
            r = read_post(bidx, title)
        except Exception as e:   # 한 주가 실패해도 다른 주는 살림
            print(f"'{title}' 읽기 실패: {e}")
            r = None
        if not r or r[0][1] < today:
            continue
        weeks.append(r[0]); items += r[1]
        src = src or VIEW.format(bidx)
    if not items:
        sys.exit("표에서 행사를 하나도 못 읽었습니다.")
    seen, merged = set(), []
    for i in sorted(items, key=lambda x: (x[0], x[1] or "99:99")):
        k = (i[0], i[1], i[2])
        if k not in seen:
            seen.add(k); merged.append(i)
    start, end = min(w[0] for w in weeks), max(w[1] for w in weeks)
    out = {"title": f"주간행사계획({start.strftime('%Y. %m. %d.')} ~ {end.strftime('%m. %d.')})", "week": [start.isoformat(), end.isoformat()],
           "src": src, "items": merged}
    try:
        old = json.load(open("events.json", encoding="utf-8"))
        if {k: old.get(k) for k in out} == out:
            print("바뀐 것 없음")
            return
    except (FileNotFoundError, ValueError):
        pass
    out["updated"] = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    with open("events.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(f"{out['title']}: 행사 {len(merged)}건")


if __name__ == "__main__":
    main()
