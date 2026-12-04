#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""首页卡片同步：把 index.html 里文章的 h3 标题/摘要，
与 articles/*.html 里的新标题对齐（去模板前缀后的一致）。

不动 URL（href 保持指向原文件名）。
"""
import re, os, sys, glob, html as _html

REPO = os.path.dirname(os.path.abspath(__file__))
ART = os.path.join(REPO, "articles")
IDX = os.path.join(REPO, "index.html")


def clean_of(raw):
    s = re.sub(r"^🍵\s*", "", (raw or "").strip())
    s = re.sub(r"\s*\|\s*阿凤姐的故事\s*$", "", s)
    return s.strip()


def article_title(path):
    c = open(path, encoding="utf-8").read()
    m = re.search(r"<title>([\s\S]*?)</title>", c)
    return clean_of(m.group(1)) if m else ""


def main():
    apply = "--apply" in sys.argv
    idx = open(IDX, encoding="utf-8").read()
    out = idx
    changed = 0

    # 建立 slug → 新标题 映射
    titles = {}
    for p in glob.glob(os.path.join(ART, "*.html")):
        slug = os.path.basename(p)[:-5]          # 去 .html
        t = article_title(p)
        if t:
            titles[slug] = t

    # 逐个卡片块更新 h3 文本
    def repl_card(m):
        nonlocal changed
        block = m.group(0)
        sm = re.search(r'id="article-([^"]+)"', block)
        if not sm:
            return block
        slug = sm.group(1)
        new_t = titles.get(slug)
        if not new_t:
            return block
        hm = re.search(r'(<h3 itemprop="headline"><a href="[^"]*">)([^<]*)(</a></h3>)', block)
        if not hm:
            return block
        old_t = hm.group(2)
        if old_t == new_t:
            return block
        changed += 1
        # h3 文本 + 缩略图 alt 同步
        nb = block.replace(hm.group(0), hm.group(1) + new_t + hm.group(3))
        nb = re.sub(r'(<img[^>]*alt=")[^"]*(")',
                    lambda mm: mm.group(1) + new_t + mm.group(2), nb, count=1)
        return nb

    out = re.sub(r'<article class="article-card[\s\S]*?</article>', repl_card, out)

    if out != idx:
        print(f"同步卡片标题：{changed} 张")
        if apply:
            open(IDX, "w", encoding="utf-8").write(out)
            print("✅ index.html 已更新")
    else:
        print("无需改动")

    # 列出仍带模板前缀的卡片
    bad = []
    for m in re.finditer(r'<h3 itemprop="headline"><a href="[^"]*">([^<]*)</a></h3>', out):
        t = m.group(1)
        if re.search(r"^\d{8}|阿凤姐点评.{0,8}新闻[：:]|阿凤姐说(紫砂|普洱)[：:]", t):
            bad.append(t)
    print(f"首页仍带模板前缀的卡片：{len(bad)}")
    for t in bad[:8]:
        print("   ", t[:52])


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    main()
