#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
选稿器：找出下一篇待发布的素材草稿
=====================================================
用法:
    python next_draft.py              # 输出下一篇草稿路径（JSON）
    python next_draft.py --list       # 列出全部待发
    python next_draft.py --mark <path># 标记已发布
    python next_draft.py --today-only # 只选今天生成的

规则: 优先当天素材 → 其次积压素材（按日期倒序）; 已标记的跳过
"""
import os
import re
import sys
import json
from pathlib import Path
from datetime import datetime

DRAFTS = Path(r"C:\Users\Administrator\Desktop\MianAI知识库\MianAI知识库\vault\资料库\素材材料\茶叶素材")
REPO = Path(r"C:\afeng_tea")
STATE = REPO / ".published_drafts.json"

# 硬性红线：茶叶站永不发布陈皮题材（2026-11-17 站方要求）
BAN_WORDS = ("陈皮", "新会", "柑普", "小青柑", "柑皮")

# 专栏点评稿不进故事篇候选：紫砂/普洱点评由各自栏目（04:40 / 20:30）负责，
# 07:40 是凤凰单丛故事篇，不能重复发同一篇（2026-12-18 实测：选到紫砂点评稿被 QC 拦下）
COMMENTARY_MARKERS = (
    "阿凤姐点评紫砂新闻",
    "紫砂圈这条消息，阿凤姐怎么看",
    "阿凤姐说紫砂：",
    "阿凤姐聊紫砂：",
    "阿凤姐给茶友提个醒",
)


def load_state():
    if STATE.exists():
        try:
            d = json.loads(STATE.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except Exception:
            return {}
    return {}


def save_state(st):
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")


def draft_date(p):
    m = re.match(r"(\d{4}-\d{2}-\d{2})", p.name)
    return m.group(1) if m else "0000-00-00"


def draft_title(p):
    try:
        for line in p.read_text(encoding="utf-8", errors="replace").split("\n"):
            s = line.strip()
            if not s or s in ("---",) or s.startswith(">"):
                continue
            t = s.lstrip("#").strip()
            t = re.sub(r"^[^\w\u4e00-\u9fa5]+", "", t).strip()
            if len(t) > 3:
                return t
    except Exception:
        pass
    return p.stem


def slug_core(stem):
    """剥掉 slug 的日期前缀和站名后缀，得到核心标题"""
    s = re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", stem)
    s = re.sub(r"^\d{6,}", "", s)      # 日期前缀（20261215…）
    s = re.sub(r"阿凤姐$", "", s)     # 站名后缀
    return s


def is_published(p, st):
    if p.name in st:
        return True
    # 兜底：仓库里已有标题高度相似的页面（双向子串匹配）
    # 「阿凤姐」在标题里可能出现在中间（八点到店，阿凤姐先把…），slug 里却在末尾，
    # 只剥 slug 后缀会让两边差一个站名而永不匹配 → 比较前两边都去掉。
    raw = re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", draft_title(p)).replace("阿凤姐", "")
    title = raw
    if len(title) < 6:
        return False
    for f in REPO.glob("articles/*.html"):
        core = slug_core(f.stem).replace("阿凤姐", "")
        if core and (title in core or core in title):
            return True
    return False


def candidates(today_only=False):
    st = load_state()
    today = datetime.now().strftime("%Y-%m-%d")
    out = []
    for p in sorted(DRAFTS.glob("*.md")):
        d = draft_date(p)
        if today_only and d != today:
            continue
        if is_published(p, st):
            continue
        # 结构门槛
        raw = p.read_text(encoding="utf-8", errors="replace")
        if len(raw) < 600:
            continue
        # 陈皮题材一律跳过（标题或开头出现即踢掉，双保险）
        _t = draft_title(p)
        if any(w in _t for w in BAN_WORDS) or any(w in raw[:1500] for w in BAN_WORDS):
            continue
        # 专栏点评稿跳过：属于紫砂/普洱栏目，不是 07:40 故事篇
        if any(m in _t for m in COMMENTARY_MARKERS):
            continue
        out.append({
            "path": str(p),
            "name": p.name,
            "date": d,
            "size": len(raw),
            "title": draft_title(p),
        })
    # 当天优先；积压按日期倒序（最新优先，避免把几个月前的老稿捞出来发）
    today_items = [x for x in out if x["date"] == today]
    backlog = [x for x in out if x["date"] != today]
    today_items.sort(key=lambda x: x["date"], reverse=True)
    backlog.sort(key=lambda x: x["date"], reverse=True)
    out = today_items + backlog
    return out


def main():
    args = sys.argv[1:]
    if not DRAFTS.exists():
        print(json.dumps({"error": f"素材目录不存在: {DRAFTS}"}, ensure_ascii=False))
        sys.exit(1)

    if "--mark" in args:
        i = args.index("--mark")
        path = Path(args[i + 1])
        st = load_state()
        st[path.name] = {
            "marked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "title": draft_title(path),
        }
        save_state(st)
        print(json.dumps({"marked": path.name, "total": len(st)}, ensure_ascii=False))
        return

    lst = candidates(today_only="--today-only" in args)

    if "--list" in args:
        print(json.dumps(lst, ensure_ascii=False, indent=2))
        return

    if not lst:
        print(json.dumps({"done": True, "message": "没有待发布的新素材"}, ensure_ascii=False))
        return

    print(json.dumps(lst[0], ensure_ascii=False))


if __name__ == "__main__":
    main()
