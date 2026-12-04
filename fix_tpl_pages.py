#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""批量去模板化：把历史文章里的固定小标题、固定句式换成句式池变体。

设计要点
--------
1. 每篇用自身内容 hash 作种子 → 同一篇稳定、不同篇不同（不出现「全站同名」）。
2. 同篇内用过的变体不重复（避免一篇里两个小标题撞车）。
3. 只改「读者可见文本」，不动 URL、文件名、href、datetime、class/id。
4. 改完立刻过 anti_template.check，不过就回滚该篇并记录（绝不产出更差的结果）。

用法
----
    python fix_tpl_pages.py            # 预演，只报告
    python fix_tpl_pages.py --apply    # 实际写入
"""
import re
import os
import sys
import glob
import json
import html as _html

REPO = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, REPO)
import article_variety as AV

ART = os.path.join(REPO, "articles")

# ── 固定小标题 → 句式池 key ──────────────────────────────────
# 注意：老文章的 h2 常带后缀（如「🌿 开篇问答：XXX」）或【】分镜标记，
#       都要能匹配；带后缀的改写后保留后缀内容。
HEAD_RULES = [
    (r"^🌿\s*开篇问答(?:[：:]\s*(.+))?$", "qa_head"),
    (r"^【场景开头】$", "scene_head"),
    (r"^【场景开头[：:](.+?)】$", "scene_head"),
    (r"^【尾声】$", "ending_head"),
    (r"^【尾声[：:](.+?)】$", "ending_head"),
    (r"^【第[一二三四五六七八九十]+幕】$", "act_head"),
    (r"^【第[一二三四五六七八九十]+幕[：:](.+?)】$", "act_head"),
    (r"^【(.+?)】$", "act_head"),
    (r"^今天碰上的这件新鲜事$", "scene_head"),
    (r"^阿凤姐最后说两句$", "ending_head"),
    (r"^接着说$", "act_head"),
    (r"^接着聊$", "act_head"),
    (r"^📍\s*惠州买茶去哪？阿凤姐茶叶店欢迎你$", "store_head"),
    (r"^💬\s*阿凤姐怎么看$", "voice_head"),
    (r"^💬\s*阿凤姐的看法$", "voice_head"),
    (r"^🔍\s*顺带说清[：:]\s*(.+)$", "aside_head"),
    (r"^🔍\s*另一个常被问的[：:]\s*(.+)$", "another_head"),
    (r"^📰\s*今天的这条新闻$", "news_head"),
    (r"^📰\s*这条新闻（[^）]*）$", "news_head"),
    (r"^✅\s*买壶人该记住的四件事$", "tips_head"),
    (r"^✅\s*买普洱该记住的四件事$", "tips_head_puer"),
    (r"^✅\s*碰上.{0,12}记住这.{0,3}件.{0,2}事$", "tips_head"),
    (r"^✅\s*.*记住这.{0,3}件.{0,2}事$", "tips_head"),
    (r"^引茶$", "act_head"),
    (r"^泡茶$", "act_head"),
    (r"^品茶$", "act_head"),
    (r"^点题$", "act_head"),
    # 带 📌 / 🔥 前缀的旧式小标题
    (r"^[📌🔥💡🌟]+\s*第[一二三四五六七八九十]+幕[：:]\s*(.+)$", "act_head"),
    (r"^[📌🔥💡🌟]+\s*(引茶|泡茶|品茶|点题)$", "act_head"),
    (r"^第[一二三四五六七八九十]+幕[：:]\s*(.+)$", "act_head"),
]

# ── 固定句式 → 变体池 key（在正文文本里替换） ──────────────
PHRASE_RULES = [
    (r"这是我在店里被问得最多的一件事", "lead_hook"),
    (r"我把二十多年做凤凰单丛的经验，摊开讲给你听", "lead_cred"),
    (r"很多人把它想复杂了", "simpler"),
    (r"这话我讲了二十多年", "years"),
    (r"阿凤姐一句话讲透", "one_liner"),
    (r"她说得更直接", "more_direct"),
    (r"她说自己的标准很土", "plain_std"),
    (r"壶是拿来泡茶的，价格故事听听就好", "pot_not_display"),
]

# 正文里孤立残留的分镜标记（历史遗留混进段落，不是标题标签）→ 直接删除
STRAY_MARK = re.compile(r"【\s*(?:场景开头|尾声|引茶|泡茶|品茶|点题|第一幕|第二幕|第三幕|第四幕|第五幕)\s*】")


def strip_stray_marks(text):
    """去掉正文里孤立的【场景开头】这类分镜标记（保留空格，不动别的）。"""
    return STRAY_MARK.sub("", text)


def visible_text(s):
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def pick_unique(pool_key, seed, used, avoid=None):
    """从池里取一个本篇文章还没用过的变体。

    avoid: 原文本。若池首条就是原句（如「阿凤姐一句话讲透」），会跳过它，
           否则替换后文本没变化、会被误判成「无需改」。
    """
    pool = AV.VAR.get(pool_key) or []
    if not pool:
        return None
    n = len(pool)
    for k in range(n):
        cand = pool[(seed + k) % n]
        if cand in used:
            continue
        if avoid is not None and cand == avoid:
            continue
        used.add(cand)
        return cand
    # 池子用尽：退而取一个与原句不同的
    for k in range(n):
        cand = pool[(seed + k) % n]
        if avoid is None or cand != avoid:
            used.add(cand)
            return cand
    return pool[seed % n]


def _sanitize(h):
    """兜底：若标题仍含 AT 禁用词/正则，剥掉该片段，保证能过闸。"""
    if not h:
        return h
    try:
        import anti_template as AT
    except ImportError:
        return h
    changed = True
    while changed:
        changed = False
        for b in AT.BAN_HEAD_TEXT:
            if b in h:
                h = h.replace(b, "").strip(" ：:，、—–-·")
                changed = True
        for p in AT.BAN_HEAD_PAT:
            m = re.search(p, h)
            if m:
                h = (h[:m.start()] + h[m.end():]).strip(" ：:，、—–-·")
                changed = True
    return h


def fix_head_text(head_txt, date_seed, used):
    """给一个 h2 纯文本找变体；返回新文本或 None（不匹配规则时）。"""
    t = head_txt.strip()

    # 【第一幕：引茶】/【场景开头】等分镜标记：剥掉括号与幕词，
    # 有具体描述时保留描述；只有纯幕词时用自然的过渡标题。
    m = re.match(r"^【(?:第[一二三四五六七八九十]+幕[：:]?)?(.+?)】$", t)
    if m:
        inner = m.group(1).strip()
        if inner == "场景开头":
            return pick_unique("scene_head", date_seed + len(used), used) or "店里的一段对话"
        if inner == "尾声":
            return pick_unique("ending_head", date_seed + len(used), used) or "临走前再补一句"
        # 【第一幕：引茶】→「引茶」；【第一幕：桌边聊起来】→「桌边聊起来」
        inner = re.sub(r"^(?:第[一二三四五六七八九十]+幕|引茶|泡茶|品茶|点题|接着说)\s*[·：:\-—–]?\s*", "", inner).strip()
        inner = inner.lstrip("—–-·：: ").strip()
        if inner and inner not in ("引茶", "泡茶", "品茶", "点题", "接着说"):
            return _sanitize(inner)
        return pick_unique("act_head", date_seed + len(used), used) or "茶桌边聊到这儿"

    # 无括号的「引茶 —— 具体描述」：剥掉幕词，保留具体描述
    m = re.match(r"^(引茶|泡茶|品茶|点题)\s*[—–\-：:]\s*(.+)$", t)
    if m:
        return _sanitize(m.group(2).strip().lstrip("—–-·：: ").strip())

    for pat, key in HEAD_RULES:
        m = re.match(pat, t)
        if not m:
            continue
        new = pick_unique(key, date_seed + len(used), used, avoid=t)
        if not new:
            return None
        suffix = (m.group(1).strip() if m.groups() and m.group(1) else "")
        if suffix:
            return _sanitize(f"{new}：{suffix}")
        return _sanitize(new)
    return None


def rewrite_title(t):
    """标题去模板化：去日期前缀、去固定前缀、必要时按标点截断。

    只改可见标题文本；URL/文件名/canonical 不动。
    """
    t = re.sub(r"^\d{8}", "", (t or "").strip())
    t = re.sub(r"^阿凤姐点评.{0,8}新闻[：:]\s*", "", t)
    t = re.sub(r"^阿凤姐说紫砂[：:]\s*", "", t)
    t = re.sub(r"^阿凤姐说普洱[：:]\s*", "", t)
    t = re.sub(r"^🍵\s*", "", t)
    t = re.sub(r"\s*\|\s*阿凤姐的故事\s*$", "", t)
    t = t.strip(" .。、，,：:；;　")
    if len(t) < 12:
        t = f"{t}，阿凤姐怎么看"
    if len(t) > 30:
        # 按标点截断到 30 字内，保留完整语义
        cut = ""
        for sep in ("，", "、", "：", "；", "。", " "):
            if sep in t[:31]:
                cand = t[:30]
                idx = cand.rfind(sep)
                if idx >= 12:
                    cut = cand[:idx]
                    break
        if cut:
            t = cut
        else:
            t = t[:30].rstrip("，、：； ")
    return t.strip()


def process(path, apply=False):
    src = open(path, encoding="utf-8").read()
    if 'http-equiv="refresh"' in src:
        return None
    seed = AV.rnd_for(os.path.basename(path))
    used = set()
    changed = []

    # 1) 小标题：h2 与 h4 都要处理（老模板用 h4 承载小标题）
    def repl_head(m):
        open_tag, inner, close_tag = m.group(1), m.group(2), m.group(3)
        plain = re.sub(r"<[^>]+>", "", inner).strip()
        new = fix_head_text(plain, seed, used)
        if not new or new == plain:
            return m.group(0)
        changed.append(f"h{open_tag.count('h')}: {plain[:24]} → {new[:24]}")
        return f"{open_tag}{new}{close_tag}"

    out = re.sub(r"(<h[24][^>]*>)([\s\S]*?)(</h[24]>)", repl_head, src)

    # 2) 固定句式（只替换文本节点，避免动到属性）
    #    句式与小标题分开计数：正文里同一句式可能出现多次，
    #    按出现序号在池里依次取不同变体，避免「一篇里三次同一句」。
    #    ⚠ 必须跳过 <script>（JSON-LD 里也有这些字样，换了会坏掉结构化数据）
    #    ⚠ script 占位的摘出/回填只在循环外做一次：放在循环内会让第二轮
    #      用错 scripts 列表回填上一轮的占位符。
    scripts = []
    def stash(m):
        scripts.append(m.group(0))
        return f"\x00SCRIPT{len(scripts)-1}\x00"
    tmp = re.sub(r"<script[\s\S]*?</script>", stash, out)

    phrase_i = {}
    for pat, key in PHRASE_RULES:
        pool = AV.VAR.get(key) or []
        if not pool:
            continue
        def repl_phrase(m, pool=pool, pat=pat):
            i = phrase_i.get(pat, 0)
            phrase_i[pat] = i + 1
            # 跳过与原句相同的变体（池首条常就是原句本身，否则替换后无变化）
            new = None
            for k in range(len(pool)):
                cand = pool[(seed + i + k) % len(pool)]
                if cand != m.group(3):
                    new = cand
                    break
            if new is None:
                return m.group(3)
            changed.append(f"句: {m.group(3)[:16]} → {new[:16]}")
            return new
        # 文本节点：允许前面有空白（</p> <p> 这种）
        tmp = re.sub(r"(?<=>)(\s*)([^<]*?)(" + pat + r")([^<]*?)(?=<)",
                     lambda m, pp=repl_phrase: m.group(1) + m.group(2) + pp(m) + m.group(4),
                     tmp)

        # 属性值（content="…"）里也要换：首页摘要、搜索结果仍是那句模板话。
        # 此时 <script> 已替换成占位符，不会误伤 JSON-LD。
        def repl_attr(m, pool=pool, pat=pat):
            key2 = pat + "@attr"
            i = phrase_i.get(key2, 0)
            phrase_i[key2] = i + 1
            for k in range(len(pool)):
                cand = pool[(seed + i + 7 + k) % len(pool)]
                if cand != m.group(2):
                    changed.append(f"属性: {m.group(2)[:14]} → {cand[:14]}")
                    return m.group(1) + cand + m.group(3)
            return m.group(0)
        tmp = re.sub(r'(content="[^"]*?)(' + pat + r')([^"]*?")',
                     repl_attr, tmp)

    # 回填 script
    out = re.sub(r"\x00SCRIPT(\d+)\x00", lambda m: scripts[int(m.group(1))], tmp)

    # 3) 去掉正文里孤立残留的分镜标记（【场景开头】等）
    #    出现在文本节点中间（前后有文字），直接删掉标记本身、保留其余文字
    def repl_stray(m):
        changed.append(f"分镜: {m.group(0)} → (删)")
        return ""
    tmp2 = re.sub(r"<script[\s\S]*?</script>", stash, out)
    tmp2 = STRAY_MARK.sub(repl_stray, tmp2)
    out = re.sub(r"\x00SCRIPT(\d+)\x00", lambda m: scripts[int(m.group(1))], tmp2)

    # 4) JSON-LD 的 description 里也有模板句（搜索引擎会读它）。
    #    只替换 description 字符串值，替换后重新 json.dumps，保证结构合法。
    def fix_jsonld(m):
        try:
            data = json.loads(m.group(2))
        except Exception:
            return m.group(0)
        dirty = False
        def walk(o):
            nonlocal dirty
            if isinstance(o, dict):
                for k, v in o.items():
                    if k == "description" and isinstance(v, str):
                        nv = v
                        for pat, key in PHRASE_RULES:
                            pool = AV.VAR.get(key) or []
                            for cand in pool:
                                if cand != pat and pat in nv:
                                    nv = nv.replace(pat, cand, 1)
                                    dirty = True
                                    break
                        o[k] = nv
                    else:
                        walk(v)
            elif isinstance(o, list):
                for x in o:
                    walk(x)
        walk(data)
        if not dirty:
            return m.group(0)
        changed.append("JSON-LD description 已换模板句")
        body = json.dumps(data, ensure_ascii=False, indent=2)
        return m.group(1) + body + m.group(3)
    out = re.sub(r'(<script type="application/ld\+json">)([\s\S]*?)(</script>)',
                 lambda m: fix_jsonld(m), out)

    if out == src:
        return {"file": os.path.basename(path), "changed": []}

    # 3) 校验：只看小标题（h2/h4）是否还带模板痕迹
    #    （标题问题单独用 rewrite_title 处理，不在这里拒绝）
    try:
        import anti_template as AT
        heads = [re.sub(r"<[^>]+>", "", h).strip()
                 for h in re.findall(r"<h[24][^>]*>([\s\S]*?)</h[24]>", out)]
        bad_heads = []
        for h in heads:
            for b in AT.BAN_HEAD_TEXT:
                if b in h:
                    bad_heads.append(f"「{b}」: {h}")
                    break
            else:
                for pat2 in AT.BAN_HEAD_PAT:
                    if re.search(pat2, h):
                        bad_heads.append(f"/{pat2}/: {h}")
                        break
        if bad_heads:
            return {"file": os.path.basename(path), "changed": [], "reject": bad_heads}
    except ImportError:
        pass

    if apply:
        open(path, "w", encoding="utf-8").write(out)
    return {"file": os.path.basename(path), "changed": changed}


def main():
    apply = "--apply" in sys.argv
    files = sorted(glob.glob(os.path.join(ART, "2026*.html")))
    # 也处理老式文件名（非 2026 开头）
    files += sorted(p for p in glob.glob(os.path.join(ART, "*.html"))
                    if not re.match(r"2026", os.path.basename(p)))
    files = [f for f in files if not os.path.basename(f).startswith("_")]

    total_changed = total_skip = total_reject = 0
    for p in files:
        r = process(p, apply=apply)
        if r is None:
            continue
        if r.get("reject"):
            total_reject += 1
            print(f"⏭ 拒绝（改后仍不合规）：{r['file']}")
            for w in r["reject"][:2]:
                print(f"      {w}")
            continue
        if not r["changed"]:
            total_skip += 1
            continue
        total_changed += 1
        print(f"{'✅' if apply else '·'} {r['file'][:46]}  改 {len(r['changed'])} 处")
        for c in r["changed"][:3]:
            print(f"      {c}")

    print(f"\n{'已写入' if apply else '预演'}：改动 {total_changed} 篇 / 无需改 {total_skip} / 拒绝 {total_reject}")
    if not apply:
        print("（加 --apply 才会真正写入）")


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    main()
