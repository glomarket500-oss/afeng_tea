# -*- coding: utf-8 -*-
"""紫砂壶专栏：每天凌晨独立成篇、独立发文 —— 阿凤姐点评紫砂新闻

定位（站方 2026-11-20 明确）：这是**新闻点评**栏目，不是讲故事。
每天一条真实紫砂新闻 + 阿凤姐的专业判断 + 对买壶人的提醒，再顺带把相关知识点讲清楚。
不编人物对话、不虚构场景。

分工：
  · 07:40 凤凰单丛主栏目 —— 原样不动
  · 04:10 「今日一壶」预生成 —— 给主文章末尾加一节，原样不动
  · 本脚本 —— 单独一篇紫砂点评文章，凌晨 04:40 发

配图：全 AI 生图，以紫砂壶与茶席场景为主，人物只作侧影/背影/手部（规范 07 §三），不用实拍照。

用法：
  python teapot_article.py --dry      只生成草稿
  python teapot_article.py --no-push  生成 + 建页校验，不推送
  python teapot_article.py            生成并正式发布
"""
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

REPO = Path(r"C:\afeng_tea")
sys.path.insert(0, str(REPO))
try:
    import article_variety as AV          # 去模板化：骨架池 + 句式变异池
except Exception:
    AV = None
KB = Path(r"C:\Users\Administrator\Desktop\MianAI知识库\MianAI知识库\vault\茶叶知识库")
DRAFTS = KB.parent / "资料库" / "素材材料" / "茶叶素材"
STATE = Path(r"C:\afeng_tea\.teapot_article_state.json")

import teapot_daily as TP
import teapot_voice as TV

PRACTICE = {
    "西施壶为什么叫西施": "挑西施看壶嘴，短而微翘最好用；壶把要贴手，握着虎口不空。",
    "石瓢壶的三角骨架": "石瓢要挑重心低的，装满水也不头重脚轻；桥钮要正，倒水时壶盖不晃。",
    "朱泥为什么多做小壶": "朱泥小壶别泡老丛，聚香太狠容易闷苦；一人独饮最合适。",
    "紫泥、段泥、绿泥的区别": "段泥最怕混泡，一壶一茶最稳；紫泥宽容，日常用不挑剔。",
    "全手工和半手工差在哪": "摸内壁，全手工有拍打痕与接缝；半手工内壁规整。别为三个字多付一倍钱。",
    "一壶一茶到底要不要守": "同类茶可混（都是单丛），跨类就别——单丛换红茶会串味。",
    "开壶不用搞仪式感": "温水逐步升温，别冷水直接冲热壶；煮完晾干再用。",
    "养壶其实是养习惯": "每次用完冲净、布擦干、开盖阴干；不用的壶别盖死。",
    "壶嘴出水看三点": "现场倒一次水：断水利落、嘴口不挂水、水柱成线不散。",
    "紫砂透气但不“净化水质”": "别指望壶改茶质；水不好，换水比换壶实在。",
    "段泥为什么容易花": "段泥专茶专用，喝完立刻擦；花了不是坏，是痕迹。",
    "薄胎与厚胎的手感差别": "薄胎配高香型、快出汤；厚胎配老丛、耐泡型。",
    "壶盖严不严怎么看": "转一圈听声音均不均、倒水看沿口渗不渗；轻微活动正常。",
    "老壶的“包浆”不是脏": "真包浆是温润哑光，不是油亮；油亮的多半抹了油。",
    "紫砂壶要不要“开盖养”": "南方回南天务必开盖阴干，闷着容易出霉味。",
    "为什么好壶多是“光货”": "光货看线条比例，也最好打理；新手别一上来买花货。",
    "壶的容量怎么选": "独饮 100-150ml，两三人 200-250ml；工夫茶宁小不大。",
    "倒茶时壶嘴滴水正常吗": "新壶偶有挂水，用顺了会好；一直滴答是做工问题。",
    "紫砂能放多少年": "正常使用不会过期，也不会自己升值；别当理财。",
    "冬天为什么先温壶": "冬天先温水淋一遍再冲茶，尤其朱泥，防惊裂。",
}


def _state():
    if STATE.exists():
        try:
            return json.loads(STATE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"used": [], "last": ""}


def _save(s):
    try:
        STATE.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def pick_topics(n=2):
    """轮转取 n 个知识点，避开当天 04:10「今日一壶」用过的"""
    s = _state()
    used = s.get("used", [])
    try:
        sec_used = set(TP._state().get("used", [])[-3:])
    except Exception:
        sec_used = set()
    pool = [t for t in TP.TOPICS if t[0] not in used and t[0] not in sec_used]
    if not pool:
        pool = [t for t in TP.TOPICS if t[0] not in used] or TP.TOPICS
    picked = pool[:n]
    used += [t[0] for t in picked]
    s["used"] = used[-len(TP.TOPICS):]
    _save(s)
    while len(picked) < n:
        picked.append(TP.TOPICS[len(picked)])
    return picked


# 真新闻的动词/事件特征：出现这些词，说明是"发生了一件事"，不是软文
NEWSY_HIT = ("开幕", "举行", "举办", "发布", "出台", "公布", "查处", "通报", "启动",
             "签约", "条例", "标准", "入选", "展览", "拍卖", "论坛", "峰会", "大会",
             "协会", "政府", "监管", "计划", "方案", "规定", "宣布", "获批", "试点")
NEWSY_BOOST = ("博览会", "交易会", "展览", "大会", "论坛", "峰会", "新政", "条例",
               "标准", "抽查", "通报", "馆藏", "考古", "非遗", "传承人")


def _news_rank(it):
    """给候选新闻打分：真新闻 > 问答体 > 宣传/软文。

    2026-12-05 修的坑：原来用「挑摘要最长的那条」，结果社媒帖和软文的
    文字量天然最大，12-05 那期就挑了一条 Instagram 文案（摘要 400 字满格）
    而把真正的新华/地方新闻（「宜兴下月在深圳举行陶艺展览」）挤掉。
    长度只能证明"有正文可写"，不能证明"是新闻"——所以长度降级为同分时的
    次级排序，主排序看事件特征，问答体倒扣。
    """
    t = it.get("title") or ""
    score = 0
    if any(k in t for k in NEWSY_HIT):
        score += 3
    if any(k in t for k in NEWSY_BOOST):
        score += 2
    if t.startswith("【") or "小课堂" in t or "科普" in t:
        score -= 1          # 宣传栏目稿，事实可用但新闻性弱
    if t.rstrip().endswith(("？", "?")) or "你怎么看" in t or "你这么看" in t:
        score -= 2          # 问答/知乎体，不是新闻事件
    fresh = it.get("date") or ""
    body = min(len(it.get("snippet") or ""), 200)   # 封顶，别让长文通吃
    return (score, fresh, body)


def get_news():
    """先试当天抓取，再退回知识库综合新闻；都没有返回 None（绝不编）"""
    try:
        import teapot_news
        items = teapot_news.fetch(save=True)
        if items:
            # 按"像不像新闻"排序，而不是按文字长短
            return max(items, key=_news_rank)
    except Exception as e:
        print(f"  ⚠ 紫砂新闻抓取失败：{type(e).__name__}: {str(e)[:80]}")
    n = TP.latest_news(200)
    if n:
        return {"date": n[0], "title": "", "url": "", "snippet": n[1]}
    return None


def contact_block():
    try:
        for f in sorted(DRAFTS.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True):
            txt = f.read_text(encoding="utf-8", errors="replace")
            i = txt.find("## 联系方式")
            if i > 0:
                return txt[i:].strip()
    except Exception:
        pass
    return ("## 联系方式\n\n🏪 **店铺**：阿凤姐茶叶店（惠州凤凰茶业）  \n"
            "📍 **地址**：惠州市惠城区东湖花园一区沿江商铺89-136  \n"
            "📱 **电话**：13435567385（微信同号，支持全国快递）  \n"
            "⏰ **营业时间**：每天 9:00-21:00，全年无休")


def _clean(t, n=240):
    t = re.sub(r"\*\*|__|`|#", "", t or "")
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) <= n:
        return t
    seg = t[:n]
    i = seg.rfind("。")
    return seg[:i + 1] if i > 40 else seg.rstrip("，、；：, ") + "。"


_NOISE_SUFFIX = re.compile(
    r"[_＿\-－—–|｜]\s*(?:地方频道[^_＿\-－—|｜]*|央视网.*|新华网.*|人民网.*|中国新闻网.*|"
    r"新浪.*|搜狐.*|网易.*|腾讯.*|知乎.*|百度.*|微信公众号.*|紫砂之家.*|懂茶帝.*|茶友网.*)$")
# 导航式标题常以站点名开头：「紫砂之家—紫砂壶·茶具·建盏·收藏精」
_SITE_PREFIX = re.compile(
    r"^(?:紫砂之家|懂茶帝|茶友网|宜兴紫砂网|紫砂网)\s*[_＿\-－—–|｜·]+\s*")
_SOCIAL_PREFIX = re.compile(
    r"^.{0,40}?\b(?:on|於|在)\s*(?:Facebook|Twitter|Instagram|YouTube|微博|抖音|小红书)\s*[:：]?\s*",
    re.I)
_DOMAIN = re.compile(r"[（(]\s*[A-Za-z0-9.\-]+\.(?:com|cn|net|org|cc)(?:\.[a-z]{2})?\s*[）)]")
_ORPHAN_QUOTES = "「『“‘\"'」』”’"


def _safe_title_part(s, n=16):
    """从新闻标题 / 知识点里抠一段能当标题的短句。

    2026-11-20/21 实际踩的坑（新闻源抓回来的是这种）：
      "#紫砂壺的「精」與「氣」"        → 硬截 16 字 → "#紫砂壺的「精"（半个引号）
      "紫砂之家—紫砂壶·茶具·建盏·收藏精" → 照抄 → 截在半个词上
      "…福州展出_地方频道福建站_央视网(cctv.com)" → 站点后缀进了标题
      "Purple Cane 紫藤 on Facebook: \"👉一把…"  → 社交平台前缀进了标题

    所以：去井号/表情 → 去社交前缀/域名/站点后缀/栏目标签
          → 只在强标点断句 → 过长时优先在空格逗号处收口
          → 引号成对就收口在收尾引号 → 引号没配平就砍掉未闭合段 → 去结尾残句虚词
    """
    t = (s or "").strip()
    t = re.sub(r"[#＃]+\s*", "", t)                                    # 话题井号
    t = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F]", "", t)   # 表情符号
    t = re.sub(r"\*\*|__|`", "", t).strip()
    t = _SOCIAL_PREFIX.sub("", t)
    t = _DOMAIN.sub("", t)
    t = _NOISE_SUFFIX.sub("", t).strip()
    t = _SITE_PREFIX.sub("", t).strip()
    t = re.sub(r"^[【\[][^】\]]{1,8}[】\]]\s*", "", t).strip()          # 开头的栏目标签
    t = t.strip(" 　\t")
    if not t:
        return ""

    # 只在强标点断句，避免把「以器正名 醒石古今」这种被空格拆碎
    seg = re.split(r"[。！!？?]+", t)[0].strip() or t

    truncated = False
    if len(seg) > n:
        cut = max(seg.rfind(" ", 0, n), seg.rfind("，", 0, n), seg.rfind("、", 0, n))
        seg = seg[:cut] if cut >= 6 else seg[:n]
        truncated = True

    # 只有真的截断过，才收口在收尾引号；
    # 否则会把「「养壶」到底要不要开盖」这类完整标题砍成「「养壶」」。
    if truncated:
        for cl in ("”", "」", "』", "》", "）"):
            i = seg.find(cl)
            if -1 < i < len(seg) - 1:
                seg = seg[:i + 1]
                break

    # 引号 / 括号没配平 → 砍掉未闭合的那一段（开头就是半截引号则整段作废）
    for op, cl in (("「", "」"), ("『", "』"), ("“", "”"), ("（", "）"),
                   ("(", ")"), ("《", "》"), ("【", "】"), ('"', '"')):
        if seg.count(op) > seg.count(cl):
            k = seg.rfind(op)
            seg = seg[:k] if k > 0 else ""

    # 掐掉结尾的残句虚词
    seg = re.sub(r"(更是|而且|并且|以及|不仅|因为|所以|但是|就是|的是|的|是|在|与|和|都|也|更"
                 r"|之|把|被|对|从|向|让|给)+$", "", seg)
    # 只清「弱标点」。不能把 「」【】 也 strip 掉，
    # 否则 "紫砂壺的「精」與「氣」" 会少一个收尾引号。
    seg = seg.strip(" 　\t—－-…·、,，。:：;；!?！？|｜/")

    # 收尾清理：按「配平」处理两端孤悬的引号。
    # 「养壶」到底要不要开盖 → 开头的「是成对的，不能削；
    # 社交帖正文以 " 起头且只有一个 " → 这个孤引号要削掉。
    _MATCH = {"「": "」", "『": "』", "“": "”", "‘": "’"}
    _REV = {v: k for k, v in _MATCH.items()}
    for _ in range(3):
        ch = seg[:1]
        if ch in _MATCH and seg.count(ch) > seg.count(_MATCH[ch]):
            seg = seg[1:].strip()
            continue
        ch = seg[-1:]
        if ch in _REV and seg.count(ch) > seg.count(_REV[ch]):
            seg = seg[:-1].strip()
            continue
        if seg.startswith('"') and seg.count('"') % 2 == 1:
            seg = seg[1:].strip()
            continue
        if seg.endswith('"') and seg.count('"') % 2 == 1:
            seg = seg[:-1].strip()
            continue
        break
    return seg


def build_draft():
    """2026-12-04：优先用 article_writer（LLM 按当天素材写，anti_template 硬闸），
    失败回退旧模板（语料池 + 句式池变体）。站方要求彻底去模板化。"""
    now = datetime.now()
    news = get_news()

    # ── 优先：LLM 写稿引擎（素材驱动的真写稿）──
    try:
        import article_writer as AW
        if news and (news.get("snippet") or news.get("title")):
            material = (f"发布日期：{news.get('date', '')}\n"
                        f"新闻标题：{news.get('title', '')}\n"
                        f"正文摘录：{_clean(news.get('snippet') or '', 400)}\n"
                        f"来源链接：{news.get('url', '')}")
            art = AW.write("teapot", material)
            if art:
                source_line = (f"📌 素材来源：{news.get('date', '')}"
                               f"《{(news.get('title') or '')[:60]}》"
                               f"（{news.get('url', '')}）")
                text = AW.to_markdown(art, source_line=source_line)
                DRAFTS.mkdir(parents=True, exist_ok=True)
                safe = re.sub(r"[\\/:*?\"<>|]", "", art["title"])[:30]
                fp = DRAFTS / f"{now:%Y-%m-%d}-{safe}.md"
                fp.write_text(text, encoding="utf-8")
                print(f"✓ 草稿（LLM 写稿）：{fp.name}（{len(text)} 字）")
                print(f"  标题：{art['title']}")
                print(f"  小节：{' / '.join(h for h, _ in art['sections'])}")
                print(f"  新闻：{news.get('date')} {(news.get('title') or '')[:40]}")
                return fp
    except Exception as e:
        print(f"⚠ LLM 写稿不可用，回退旧模板：{type(e).__name__}: {str(e)[:80]}")

    # ── 回退：旧模板（语料池 + 句式池变体）──
    t1, t2 = pick_topics(2)
    p1 = PRACTICE.get(t1[0], "上手摸一遍，比看十张照片管用。")
    p2 = PRACTICE.get(t2[0], "现场试一次，比听说可靠。")

    # 标题格式池（2026-12-04 去模板化）：原本每篇都是
    # 「阿凤姐点评紫砂新闻：XXX」，28 篇里 6 篇一字不差。
    # 改为 4 种句式按日期轮换，保留品牌词但换表达。
    _seed = now.toordinal()
    if news:
        fact = _clean(news.get("snippet") or news.get("title") or "")
        hook_src = news.get("title") or fact
        hook = _safe_title_part(hook_src, 16)
        if len(hook) < 4 or re.fullmatch(r"[\d\-—/年月日\.]+", hook):
            hook = _safe_title_part(t1[0], 14)
        _title_tpl = [
            f"阿凤姐点评紫砂新闻：{hook}",
            f"紫砂圈这条消息，阿凤姐怎么看：{hook}",
            f"阿凤姐说紫砂：{hook}",
            f"{hook}，阿凤姐给茶友提个醒",
        ]
        title = _title_tpl[_seed % len(_title_tpl)]
    else:
        _h = _safe_title_part(t1[0], 14)
        _title_tpl = [
            f"阿凤姐说紫砂：{_h}",
            f"紫砂这点事，阿凤姐想跟你聊：{_h}",
            f"阿凤姐聊紫砂：{_h}",
            f"关于{_h}，阿凤姐的看法",
        ]
        title = _title_tpl[_seed % len(_title_tpl)]

    # 分主题点评（2026-11-26 站方反馈整改：不再用固定文案 + 拼标题）
    theme_key, voice = TV.detect_theme(news)
    rotate = now.toordinal() % 3

    L = [f"# {title}", ""]
    if news:
        head_short = _clean(news.get("title") or "", 46)
        L.append(f"📌 {head_short}——阿凤姐的看法很直接：**{voice['lead_quote']}**")
    else:
        L.append(f"📌 {t1[0]}：{t1[1][:56]}紫砂这行水很深，"
                 f"阿凤姐只讲一件事——壶是拿来泡茶的，不是拿来供的。")
    L.append("")

    # 小节标题也按主题走，避免每篇都是「今天的这条新闻」「阿凤姐怎么看」
    # （2026-11-27：站方两轮点名这两个骨架，它们不该以固定文字出现）
    _NEWS_HEAD = {
        "master":     "📰 这条消息跟做壶的人有关",
        "fake":       "📰 又抓到一桩造假的",
        "material":   "📰 泥料上出了新说法",
        "heritage":   "📰 非遗名录这边有动静",
        "exhibition": "📰 又有展事了",
        "price":      "📰 价格上又起了风波",
        "online":     "📰 线上卖壶出了事",
        "craft":      "📰 手艺上的新消息",
        "kiln":       "📰 窑火这边的新鲜事",
    }
    _VOICE_HEAD = {
        "master":     "💬 名头这东西，得自己会算",
        "fake":       "💬 假货面前，谁在替真货说话",
        "material":   "💬 泥料的事，得掰开揉碎说",
        "heritage":   "💬 牌子挂上之后，钱花在哪",
        "exhibition": "💬 逛展的人最该带走什么",
        "price":      "💬 这钱到底该不该花",
        "online":     "💬 屏幕上买壶，怎么自保",
        "craft":      "💬 手工的门槛在哪",
        "kiln":       "💬 火候看不见，怎么判断",
    }

    if news:
        L.append("## " + _NEWS_HEAD.get(theme_key, "📰 今天这桩新鲜事"))
        L.append("")
        head = _clean(news.get("title") or "", 80)
        L.append(f"**{news.get('date', '')}**" + (f" ｜ {head}" if head else ""))
        L.append("")
        L.append(fact)
        L.append("")
        if news.get("url"):
            L.append(f"来源：{news['url']}")
            L.append("")

        L.append("## " + _VOICE_HEAD.get(theme_key, "💬 阿凤姐的两句实在话"))
        L.append("")
        for para in TV.pick_views(theme_key, voice, news, rotate=rotate, want=3):
            L.append(para)
            L.append("")
        # 兜底一句判断标准，按主题换，不再天天同一句
        _STANDARD = {
            "master": "她说自己的标准很土：「**壶拿在手里，先看做工，再看名字**。"
                      "名字能对上名录、做工对得上价钱，两样齐了才谈值不值。」",
            "fake": "她说自己的标准很土：「**能泡出一杯干净茶汤的，才叫壶**。"
                    "故事讲得再圆，泡出来发涩发苦，那也是摆设。」",
            "material": "她说自己的标准很土：「**泥料要经得起热水一淋**。"
                        "淋一圈没异味、颜色不发贼光，再谈是不是好泥。」",
            "heritage": "她说自己的标准很土：「**手艺要看它现在还活着没有**。"
                        "名录是过去的事，今天还在泥凳前坐着的人，才是传承。」",
            "exhibition": "她说自己的标准很土：「**好东西经得住拿到自然光下看**。"
                          "灯光下的漂亮不算数，拿回店里、回到茶桌上才算数。」",
            "price": "她说自己的标准很土：「**壶的价值是泡出来的，不是喊出来的**。"
                     "真东西经得起天天用，经不起的，早晚露馅。」",
            "online": "她说自己的标准很土：「**隔着屏幕，只认三件事**："
                      "内壁接缝、壶嘴出水、能不能退。三样都答应，风险就小。」",
            "craft": "她说自己的标准很土：「**做工好不好，手上最清楚**。"
                     "壶嘴顺不顺、壶盖匀不匀、壶把握着空不空，三处到位就是好做工。」",
            "kiln": "她说自己的标准很土：「**火够不够，敲一下就知道**。"
                    "清脆均匀是好泥好火；闷哑发木的，泥再好也得留一手。」",
        }
        L.append(_STANDARD.get(
            theme_key,
            "她说得更直接：「我判断一把壶，只看三样：**出水利不利落、泥料顺不顺眼、"
            "拿着顺不顺手**。三样都过关，它就是一把好用的壶；三样缺一样，再多说法我也不进。」"))
        L.append("")
    else:
        L.append("## 📰 今天没有值得转述的紫砂新闻")
        L.append("")
        L.append("阿凤姐也不硬凑。倒是常有人拿着手机上的帖子来问：「这把是不是老壶？值不值钱？」"
                 "她一概摇头：「我没那本事隔着屏幕看真假。我只知道它能不能泡出好茶——"
                 "你带茶来，我们泡三泡，好坏自己会说话。」")
        L.append("")

    # 知识点小标题与句式进池（2026-12-04 去模板化：
    # 「顺带说清/另一个常被问的」+「这话我讲了二十多年/很多人把它想复杂了」
    # 原本每篇一字不差，28 篇里重复 11 次，一眼机器味）
    seed = now.toordinal()
    _aside = AV.vary("aside_head", seed) if AV else "🔍 顺带说清"
    _another = AV.vary("another_head", seed + 1) if AV else "🔍 另一个常被问的"
    _years = AV.vary("years", seed + 2) if AV else "这话我讲了二十多年"
    _simple = AV.vary("simpler", seed + 3) if AV else "很多人把它想复杂了"

    # 两个知识点块：顺序按日期交换（约半数天数对调，不再固定 ka→kb）
    ka = (f"## {_aside}：{t1[0]}", t1[1], f"「{t1[2]}——{_years}。」阿凤姐说，{p1}")
    kb = (f"## {_another}：{t2[0]}", t2[1], f"「{_simple}。」她说，{p2}")
    for head, desc, quote in (ka, kb) if seed % 2 == 0 else (kb, ka):
        L.append(head)
        L.append("")
        L.append(desc)
        L.append("")
        L.append(quote)
        L.append("")

    # 选购建议按新闻主题换（原来固定四条，天天一样）
    _TIPS_HEAD = {
        "master": "✅ 碰上传承人、大师名头，记住这三件半事",
        "fake": "✅ 打假新闻看多了，自己得会这几手",
        "material": "✅ 泥料说法满天飞，认这四条就够",
        "heritage": "✅ 非遗入选之后，买壶人要留心的四件事",
        "exhibition": "✅ 逛展买壶，四条实在话",
        "price": "✅ 价格故事满天飞，钱要花在这四处",
        "online": "✅ 线上买壶，四条保命规则",
        "craft": "✅ 全手工还是半手工，四步分清楚",
        "kiln": "✅ 火候看不见，四条帮你听出来",
    }
    L.append("## " + _TIPS_HEAD.get(theme_key, "✅ 买壶人该记住的四件事"))
    L.append("")
    _cn = "一二三四"
    for _i, (_t, _d) in enumerate(voice["tips"]):
        L.append(f"**{_cn[_i]}、{_t}** {_d}")
        L.append("")

    # 店铺信息不再在这里写：文末由 publish_new.build_body 统一输出完整版一块。
    # 这里只补一句紫砂专属的服务说明（2026-11-27 站方点名「简版+完整版重复」）。
    L.append("🍵 **店里能做什么**：凤凰单丛全系列、紫砂壶现场试泡；"
             "带自己的茶来，免费帮你试壶、看壶、教你怎么养。")
    L.append("")

    L.append("## 标签")
    L.append("")
    L.append("#紫砂壶 #宜兴紫砂 #紫砂壶知识 #养壶 #紫砂新闻 #惠州茶叶店 "
             "#惠州买茶去哪 #潮州工夫茶 #茶器 #阿凤姐说紫砂")

    text = "\n".join(L)
    DRAFTS.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[\\/:*?\"<>|]", "", title)[:30]
    fp = DRAFTS / f"{now:%Y-%m-%d}-{safe}.md"
    fp.write_text(text, encoding="utf-8")
    print(f"✓ 草稿：{fp.name}（{len(text)} 字）")
    print(f"  标题：{title}")
    print(f"  新闻：{'有（' + news.get('date', '') + '）' if news else '今天没有，转为知识点'}")
    print(f"  知识点：{t1[0]} / {t2[0]}")
    return fp


def publish(fp, mode=""):
    args = [str(REPO / ".venv" / "Scripts" / "python.exe"), "publish_new.py", str(fp), "--no-teapot"]
    if mode:
        args.append(mode)
    env = dict(__import__("os").environ)
    env["AFENG_NO_REAL"] = "1"
    env["AFENG_PHOTO_SRC"] = "teapot_scene"
    print(f"\n=== 发布：{' '.join(args[1:])} ===")
    return subprocess.run(args, cwd=str(REPO), env=env).returncode


if __name__ == "__main__":
    f = build_draft()
    if "--dry" in sys.argv:
        raise SystemExit(0)
    rc = publish(f, "--no-push" if "--no-push" in sys.argv else "")
    raise SystemExit(rc)
