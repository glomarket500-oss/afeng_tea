#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""批量去标题模板化：去日期前缀、去固定前缀、过长按标点截断。

只改页面内可见标题（<title>/og/twitter/h1/面包屑/description），
不动 URL、文件名、canonical、href —— 已收录页面的地址保持不变。
"""
import re, os, sys, glob

REPO = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, REPO)

ART = os.path.join(REPO, "articles")


def rewrite_title(t):
    """标题去模板化：只做精准手术——去日期前缀、去固定前缀。

    不截断、不补尾巴、不动 emoji / 【】 / |：
    那些是老文章的行文风格，不是「机器模板」特征，强行改会丢语义、
    还会让已收录页面的标题突变（SEO 风险）。
    """
    orig = t
    t = re.sub(r"^\d{8}", "", (t or "").strip())          # 20261125… 这种机器日期前缀
    t = re.sub(r"^阿凤姐点评.{0,8}新闻[：:\s]\s*", "", t)  # 「阿凤姐点评紫砂新闻：」
    t = re.sub(r"^阿凤姐说紫砂[：:\s]\s*", "", t)         # 「阿凤姐说紫砂：」「阿凤姐说紫砂 」
    t = re.sub(r"^阿凤姐说普洱[：:\s]\s*", "", t)         # 「阿凤姐说普洱：」
    t = t.strip(" .。、，,：:；;　")
    return t if t else orig


def process(path, apply=False):
    src = open(path, encoding="utf-8").read()
    if 'http-equiv="refresh"' in src:
        return None

    def clean_of(raw):
        """从 title/h1/og/twitter 中取出纯标题（去 emoji 与站点后缀）"""
        s = re.sub(r"^🍵\s*", "", raw.strip())
        s = re.sub(r"\s*\|\s*阿凤姐的故事\s*$", "", s)
        return s.strip()

    # 1) 取 <title> 的纯标题
    tm = re.search(r"<title>([\s\S]*?)</title>", src)
    if not tm:
        return None
    full_title = tm.group(1)
    pure = clean_of(full_title)
    new_pure = rewrite_title(pure)
    if new_pure == pure:
        return {"file": os.path.basename(path), "changed": []}

    # 2) 同步替换所有出现该标题的位置
    out = src
    # <title>（带站点后缀与 emoji 保持原格式）
    new_full = re.sub(r"^🍵\s*", "", full_title)
    new_full = re.sub(r"\s*\|\s*阿凤姐的故事\s*$", "", new_full)
    new_full = f"🍵 {new_pure} | 阿凤姐的故事"
    out = out.replace(f"<title>{full_title}</title>", f"<title>{new_full}</title>")
    # og:title / twitter:title
    out = re.sub(r'(<meta content=")' + re.escape(pure) + r'(" property="og:title")',
                 lambda m: m.group(1) + new_pure + m.group(2), out)
    out = re.sub(r'(<meta content=")' + re.escape(pure) + r'(" name="twitter:title")',
                 lambda m: m.group(1) + new_pure + m.group(2), out)
    # h1
    out = out.replace(f"<h1>{full_title.replace('🍵 ', '')}</h1>", f"<h1>{new_pure}</h1>")
    out = re.sub(r"<h1>🍵\s*" + re.escape(pure) + r"</h1>", f"<h1>{new_pure}</h1>", out)
    out = re.sub(r"<h1>" + re.escape(pure) + r"</h1>", f"<h1>{new_pure}</h1>", out)
    # 面包屑 span
    out = out.replace(f"<span>{pure}</span>", f"<span>{new_pure}</span>")

    if out == src:
        return {"file": os.path.basename(path), "changed": []}

    # 3) 校验：新标题不得再含「机器模板前缀」
    #    （不用 AT.check 的完整标题规则：老标题里的 【】/「」/|/emoji 是行文风格，
    #      不是模板特征，不在本次处理范围）
    if re.search(r"^\d{8}", new_pure) or \
       re.search(r"^阿凤姐点评.{0,8}新闻[：:\s]", new_pure) or \
       re.search(r"^阿凤姐说(紫砂|普洱)[：:\s]", new_pure):
        return {"file": os.path.basename(path), "changed": [],
                "reject": [f"去模板后仍命中前缀: {new_pure}"]}

    if apply:
        open(path, "w", encoding="utf-8").write(out)
    return {"file": os.path.basename(path),
            "changed": [f"{pure} → {new_pure}"]}


def main():
    apply = "--apply" in sys.argv
    files = sorted(glob.glob(os.path.join(ART, "*.html")))
    files = [f for f in files if not os.path.basename(f).startswith("_")]
    changed = skipped = rejected = 0
    for p in files:
        r = process(p, apply=apply)
        if r is None:
            continue
        if r.get("reject"):
            rejected += 1
            print(f"⏭ 拒绝：{r['file'][:44]}")
            for w in r["reject"][:2]:
                print(f"      {w}")
            continue
        if not r["changed"]:
            skipped += 1
            continue
        changed += 1
        print(f"{'✅' if apply else '·'} {r['file'][:42]}  {r['changed'][0]}")
    print(f"\n{'已写入' if apply else '预演'}：改标题 {changed} 篇 / 无需改 {skipped} / 拒绝 {rejected}")
    if not apply:
        print("（加 --apply 才会真正写入）")


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    main()
