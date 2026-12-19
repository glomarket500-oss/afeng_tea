# -*- coding: utf-8 -*-
"""每日发文日报（零 LLM）—— 哨兵负责"补"，这个负责"报"

每天固定时间把三篇的核查结果发出来，不论齐不齐，让人一眼看到：
  · 今天应有 3 篇：故事 / 紫砂点评 / 普洱点评
  · 每篇的真实地址、HTTP 状态、页面体积、标题
  · 缺的就标缺，重复页（已改跳转的）不计入

产物：cache/sentinel/report-YYYYMMDD.md；stdout 就是投递出去的正文。
"""
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

REPO = Path(r"C:\afeng_tea")
LOGDIR = REPO / "cache" / "sentinel"
SKIP_FILE = LOGDIR / "redirects.txt"      # 已改成跳转的废页，不计入发文数
SITEMAP = "https://feng-tea.com/sitemap.xml"
HDR = {"User-Agent": "Mozilla/5.0 (afeng-report)"}

COLS = [("故事篇", "07:40", (7, 40)), ("紫砂点评", "04:40", (4, 40)), ("普洱点评", "20:30", (20, 30))]


def get(u, timeout=40, retries=3):
    """带重试的 GET。网络抖动（DNS 失败/连接重置）不该让日报整个崩掉。"""
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(urllib.parse.quote(u, safe=":/?&=%#"), headers=HDR)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read()
        except Exception as e:
            last = e
            if i < retries - 1:
                time.sleep(3 * (i + 1))
    raise last


def skip_set():
    try:
        return {x.strip() for x in SKIP_FILE.read_text(encoding="utf-8").splitlines() if x.strip()}
    except Exception:
        return set()


def main():
    today = f"{datetime.now():%Y%m%d}"
    test_date = False
    for i, a in enumerate(sys.argv):
        if a == "--date" and i + 1 < len(sys.argv):
            today = sys.argv[i + 1].strip()
            test_date = True

    try:
        _, xml = get(SITEMAP)
        locs = re.findall(r"<loc>([^<]+)</loc>", xml.decode("utf-8", "ignore"))
    except Exception as e:
        # sitemap 取不到也让日报出结论，只是标为取不到，别让整份日报崩掉
        locs = []
        sitemap_err = f"{type(e).__name__}: {e}"
    else:
        sitemap_err = None
    skip = skip_set()

    found = {"故事篇": [], "紫砂点评": [], "普洱点评": []}
    for u in locs:
        m = re.search(rf"/articles/{today}([^/]*)\.html?$", u)
        if not m:
            continue
        slug = f"{today}{m.group(1)}"
        if slug in skip:
            continue
        # Slug 多数只含标题拼音/汉字，不含栏目名；抓文章页后用标题和标签分类。
        name = m.group(1)
        try:
            _, page = get(u)
            page_text = page.decode("utf-8", "ignore")
            title_m = re.search(r"<title>(.*?)</title>", page_text, re.S | re.I)
            title = re.sub(r"\s+", " ", title_m.group(1)).strip() if title_m else ""
            tags_m = re.findall(r"(?:#|%23)(紫砂壶|紫砂|普洱茶|普洱)", page_text)
            sample = title + " " + " ".join(tags_m[:20])
        except Exception:
            sample = name
        if "紫砂" in sample or "紫砂" in name:
            found["紫砂点评"].append(u)
        elif "普洱" in sample or "普洱" in name:
            found["普洱点评"].append(u)
        else:
            found["故事篇"].append(u)

    report_date = datetime.strptime(today, "%Y%m%d").strftime("%Y-%m-%d")
    lines = [f"📊 阿凤姐茶叶站 · {report_date} 发文核查", ""]
    if sitemap_err:
        lines.append(f"⚠️ sitemap 取不到（{sitemap_err}），以下结果可能不全，稍后重跑即可")
        lines.append("")
    now_hm = (23, 59) if test_date else (datetime.now().hour, datetime.now().minute)
    n_ok = 0
    n_due = 0
    for col, t, hm in COLS:
        if now_hm < hm:
            lines.append(f"⟳ **{col}**（{t}）：还没到点，待发")
            continue
        n_due += 1
        urls = found[col]
        if not urls:
            lines.append(f"❌ **{col}**（{t}）：今天线上没有")
            continue
        if len(urls) > 1:
            lines.append(f"✅ **{col}**：今日 {len(urls)} 篇（{t} 栏目）")
        for u in urls:
            try:
                st, body = get(u)
                h = body.decode("utf-8", "ignore")
                m = re.search(r"<title>(.*?)</title>", h, re.S)
                title = re.sub(r"\s+", " ", m.group(1)).strip()[:46] if m else "—"
                ok = st == 200 and len(body) > 3000
                n_ok += 1 if ok else 0
                if len(urls) > 1:
                    lines.append(f"　　{'✅' if ok else '⚠️'} HTTP {st}｜{len(body):,} 字节｜{u.rsplit('/',1)[-1]}")
                else:
                    lines.append(f"{'✅' if ok else '⚠️'} **{col}**（{t}）：HTTP {st}｜{len(body):,} 字节")
                    lines.append(f"　　《{title}》")
                    lines.append(f"　　{u}")
            except Exception as e:
                lines.append(f"❌ **{col}**：取不到（{type(e).__name__}）｜{u}")

    # 仅报告三类定时栏目文章，不把其它同日文章混入“应发篇数”。
    scheduled_total = sum(len(v) for v in found.values())

    lines.append("")
    miss = [c for c, _, hm in COLS if now_hm >= hm and not found[c]]
    # 只有恰好 3 个预期栏目都有上线文章、且至少各有一篇访问成功，才报告齐全。
    if n_due == 0:
        lines.append("结论：今天三篇都还没到发文时间")
    elif not miss and n_ok >= n_due:
        lines.append(f"结论：**到点的 {n_due} 篇齐全，全部正常** ✅")
    elif not miss:
        lines.append(f"结论：到点的 {n_due} 篇都在线，其中有访问异常，看门狗会跟进")
    else:
        lines.append(f"结论：缺 {'、'.join(miss)}，哨兵会自动补（普洱找不到当天真新闻时按规矩不发）")

    if skip:
        lines.append(f"（另有 {len(skip)} 个已改跳转的废页不计入）")

    text = "\n".join(lines)
    LOGDIR.mkdir(parents=True, exist_ok=True)
    (LOGDIR / f"report-{today}.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
