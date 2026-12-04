# -*- coding: utf-8 -*-
"""反模板硬闸（2026-12-04 用户硬要求：三个日更栏目彻底去模板化）。

为什么要有这个模块：
    原三个栏目全靠「固定语料池 + 固定小节句式」填空，导致
      标题  阿凤姐点评紫砂新闻：xxx        7/24 篇
            阿凤姐点评普洱茶新闻：xxx      3/24 篇
            <title>🍵 xxx | 阿凤姐的故事</title> 22/24 篇
      小节  🌿 开篇问答                    21/24 篇
            今天碰上的这件新鲜事            17/24 篇
            💬 阿凤姐的看法 / ✅ 买普洱该记住的四件事 ……
    读者一眼模板，Google 收录也判定为低质重复内容。

本模块只做两件事：
    1. check()   —— 生成后硬校验，命中模板痕迹就拒发（返回原因列表）
    2. recent_*()—— 把最近已上线文章的标题/小标题喂给写作引擎，要求避开重复
不写稿、不联网，纯本地判定，可离线测试。
"""
import re
from pathlib import Path

ARTICLES = Path(__file__).parent / "articles"

# ── 标题禁止句式 ────────────────────────────────────────────────
BAN_TITLE = [
    r"阿凤姐点评.{0,8}新闻",
    r"阿凤姐说普洱[:：]",
    r"阿凤姐说紫砂[:：]",
    r"点评紫砂新闻", r"点评普洱茶新闻", r"点评非遗新闻",
    r"^🍵", r"[|｜]", r"[「」【】]", r"[#＃]",
    r"\s[0-9A-Za-z]$",            # 新闻标题被硬截断留下的半字/半词
    r"[:：].{0,3}$",              # 冒号后剩两三个字 = 截断尾巴
    r"^\d{8}",                    # 20261125阿凤姐点评…
]

# ── 小标题禁止句式（写死的模板块）──────────────────────────────
BAN_HEAD_TEXT = [
    "开篇问答", "今天碰上的这件新鲜事", "阿凤姐的看法", "阿凤姐怎么看",
    "阿凤姐最后说两句", "阿凤姐的两句实在话", "另一个常被问的",
    "顺带说清", "这条新闻", "今天的这条新闻", "接着聊", "接着说",
    "点题", "引茶", "泡茶", "品茶",
]
BAN_HEAD_PAT = [
    r"^【.*】$",                      # 分镜占位符不许上线
    r"买.{0,4}该记住的.{0,2}件事",      # ✅ 买普洱该记住的四件事
    r"记住这.{0,3}件.{0,2}事",
    r"^泥料上出了新说法$", r"^泥料的事，得掰开揉碎说$",
    r"^非遗名录这边有动静$", r"^又抓到一桩造假的$",
    r"^这条消息跟做壶的人有关$", r"^牌子挂上之后，钱花在哪$",
    r"^窑火这边的新鲜事$", r"^又有展事了$", r"^价格上又起了风波$",
    r"^线上卖壶出了事$", r"^手艺上的新消息$",
    r"^泥料说法满天飞", r"^非遗入选之后", r"^逛展买壶",
    r"^价格故事满天飞", r"^线上买壶", r"^全手工还是半手工",
    r"^火候看不见", r"^打假新闻看多了",
]
# 店铺块、FAQ 是固定栏目，不参与小标题重复率计算
NEUTRAL_PAT = [r"惠州买茶去哪", r"^📍", r"店铺", r"地址", r"FAQ", r"常见问题"]

MAX_HEAD_OVERLAP = 0.45      # 与最近文章的小标题重合率上限
MIN_TITLE_LEN, MAX_TITLE_LEN = 12, 30


def _is_neutral(h):
    return any(re.search(p, h) for p in NEUTRAL_PAT)


def recent_titles(n=12):
    """最近已上线文章的标题（用于要求新稿避开）"""
    fs = sorted(ARTICLES.glob("*.html"), key=lambda p: p.stat().st_mtime, reverse=True)[:n]
    out = []
    for p in fs:
        m = re.search(r"<title>(.*?)</title>", p.read_text(encoding="utf-8", errors="replace"), re.S)
        if m:
            t = re.sub(r"\s+", " ", m.group(1)).strip()
            t = re.sub(r"\s*\|\s*阿凤姐的故事\s*$", "", t).lstrip("🍵 ").strip()
            out.append(t)
    return out


def recent_heads(n=12):
    """最近文章出现过的小标题（去掉店铺/FAQ 固定块）"""
    fs = sorted(ARTICLES.glob("*.html"), key=lambda p: p.stat().st_mtime, reverse=True)[:n]
    out = set()
    for p in fs:
        txt = p.read_text(encoding="utf-8", errors="replace")
        for h in re.findall(r"<h2[^>]*>(.*?)</h2>", txt, re.S):
            h = re.sub(r"<[^>]+>", "", h)
            h = re.sub(r"\s+", " ", h).strip()
            if h and not _is_neutral(h):
                out.add(h)
    return out


def check(title, heads, strict=True):
    """返回 (是否通过, [原因...])。strict=False 只给警告不拦（用于回填老稿）。"""
    bad = []
    t = (title or "").strip()
    if not t:
        bad.append("标题为空")
    else:
        if not (MIN_TITLE_LEN <= len(t) <= MAX_TITLE_LEN):
            bad.append(f"标题长度 {len(t)} 字，应在 {MIN_TITLE_LEN}–{MAX_TITLE_LEN} 之间")
        for pat in BAN_TITLE:
            if re.search(pat, t):
                bad.append(f"标题命中模板句式 /{pat}/：{t}")
                break

    hs = [h for h in (heads or []) if h and not _is_neutral(h)]
    for h in hs:
        for b in BAN_HEAD_TEXT:
            if b in h:
                bad.append(f"小标题是写死的模板块「{b}」：{h}")
                break
        else:
            for pat in BAN_HEAD_PAT:
                if re.search(pat, h):
                    bad.append(f"小标题命中固定句式 /{pat}/：{h}")
                    break
    if len(set(hs)) != len(hs):
        bad.append("同一篇内小标题有重复")

    if hs and strict:
        old = recent_heads()
        if old:
            overlap = len(set(hs) & old) / len(set(hs))
            if overlap > MAX_HEAD_OVERLAP:
                same = [x for x in hs if x in old][:4]
                bad.append(f"与最近文章小标题重合率 {overlap:.0%}（上限 {MAX_HEAD_OVERLAP:.0%}）：{same}")

    if t in recent_titles():
        bad.append("标题与最近已上线文章完全相同")
    return (not bad), bad


def title_ok_for_site(t):
    """只查「能不能给读者看」，不查模板（发布层兜底用）"""
    t = (t or "").strip()
    if not t:
        return False
    return not any(re.search(p, t) for p in [r"[|｜]", r"[「」【】]", r"^🍵", r"^\d{8}"])


if __name__ == "__main__":
    import sys
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    print("=== 最近 12 篇标题 ===")
    for x in recent_titles():
        print("  " + x)
    print(f"\n=== 最近文章小标题池（{len(recent_heads())} 条，前 12 条）===")
    for x in sorted(recent_heads())[:12]:
        print("  " + x)
    print("\n=== 自检：新引擎样稿应通过 ===")
    ok, why = check("普洱百年古茶树要挂牌了，我喝着这泡老茶心里踏实",
                    ["挂牌挂的是树，认的是年份", "采伐移植这条，堵的是歪路",
                     "过度采摘和台刈，罚得有理", "普洱市这个细则，我读出了另一层意思"])
    print(f"  通过={ok}  {why}")
    print("\n=== 自检：老模板稿必须被拦下 ===")
    ok, why = check("阿凤姐点评普洱茶新闻：总投资3亿元！普洱这个项目，预计2027年5",
                    ["这条新闻（2026-11-30 发布）", "阿凤姐的看法",
                     "顺带说清：「宫廷普洱」是什么", "买普洱该记住的四件事"])
    print(f"  通过={ok}（应为 False）")
    for x in why:
        print("    " + x)
