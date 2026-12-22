import re, html, sys
sys.path.insert(0, "scripts")
import update_events as U
lst = U.fetch(U.LIST)
for m in re.finditer(r"goTo\.view\('list','(\d+)'[^>]*>(.*?)</a>", lst, re.S):
    t = re.sub(r"\s+", " ", html.unescape(re.sub("<[^>]+>", "", m.group(2)))).strip()
    if "주간" in t: print("POST", m.group(1), repr(t), "week_of=", U.week_of(t))
posts = re.findall(r"goTo\.view\('list','(\d+)'[^>]*>\s*([^<]*?주간행사계획[^<]*?)\s*</a>", lst, re.S)
print("regex posts:", posts[:3])
for bidx, _ in posts[:2]:
    v = U.fetch(U.VIEW.format(bidx))
    print("== VIEW", bidx)
    for a in re.findall(r"fn_egov_downFile\([^)]*\)[^>]*>", v): print("  ATT", a[:250])
    for a in re.findall(r'title="[^"]*\.(?:hwpx?|pdf|xlsx?|docx?|zip)"', v): print("  TITLE", a)
    fm = re.search(r"fn_egov_downFile\('([0-9a-f]+)','([0-9a-f]+)'\)", v)
    if fm:
        b = U.fetch(f"{U.BASE}/cmm/fms/FileDown.do?atchFileId={fm.group(1)}&fileSn={fm.group(2)}", binary=True)
        print("  magic", b[:8].hex(), len(b))
        try:
            c = U.doc_cells(b); print("  cells", len(c)); [print("   ", x) for x in c[:25]]
            print("  parsed", len(U.parse_table(c, 2026, U.date(2026,12,21))))
        except Exception as e: print("  ERR", repr(e))
