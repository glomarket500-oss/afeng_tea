#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
阿凤姐茶站 · 通用文章发布流水线
====================================================
用法:
    python publish_new.py <草稿.md> [--dry-run] [--skip-images] [--no-push]

九步:
 1 scrub 隐私清洗  2 解析草稿  3 生成7张免费配图  4 生成文章页
 5 首页首卡        6 sitemap   7 全站页脚同步    8 原子提交推送  9 线上验证

铁律:
 - 生图只用免费 Kwai-Kolors/Kolors，禁用任何付费模型
 - 真名/QQ/旧域名 一律清洗
 - 配图禁止任何文字
"""
import os
import re
import sys
import json
import time
import glob
import hashlib
import math
import threading
import concurrent.futures
import html as _html
import subprocess
import urllib.request
import urllib.error
from pathlib import Path
from datetime import datetime

# 去模板化：骨架池 + 句式变异池（2026-12-04 站方要求）
try:
    import article_variety as AV
except Exception:                                   # 模块缺失时退回旧行为
    AV = None
try:
    import anti_template as AT
except Exception:
    AT = None

REPO      = Path(r"C:\afeng_tea")
TEMPLATE  = REPO / "articles" / "laocha.html"
SITE      = "https://feng-tea.com"
HERMES    = Path(r"C:\Users\Administrator\AppData\Local\hermes")


def _variety_seed(text: str) -> int:
    """由文本得到稳定随机种子（同一篇稳定、不同篇不同）。"""
    return int(hashlib.md5((text or "").encode("utf-8")).hexdigest()[:8], 16)

# 站点固定信息（规范书 §2.3）
STORE = {
    "name": "阿凤姐茶叶店（惠州凤凰茶业）",
    "addr": "惠州市惠城区东湖花园一区沿江商铺89-136",
    "tel":  "13435567385",
    "hours": "每天 9:00-21:00，全年无休",
    "park": "东湖花园沿街有停车位，导航搜索「凤凰茶业」即可",
    "main": "潮州凤凰单丛全系列（鸭屎香、蜜兰香、老丛、芝兰香等）、新会陈皮、茶礼定制",
}

CASE_TAGS = ["#凤凰单丛", "#惠州茶叶店", "#潮州工夫茶", "#惠州买茶去哪"]
MAX_BYTES = 200 * 1024


# ══════════════════════════════════════════════
# 1. 隐私清洗
# ══════════════════════════════════════════════
def scrub(text):
    for a, b in [("林玉凤（阿凤姐）", "阿凤姐"), ("林玉鳳（阿鳳姐）", "阿鳳姐"),
                 ("林玉凤", "阿凤姐"), ("林玉鳳", "阿鳳姐")]:
        text = text.replace(a, b)
    text = re.sub(r"[ \t]*(?:💬\s*)?QQ\s*[：:]\s*107[-‑]?9790[-‑]?744", "", text)
    text = text.replace("1079790744", "")
    # 旧域名 → 现役域名（草稿里仍是旧站）
    for old in ["https://afeng-tea.vercel.app", "https://afengtea-2.vercel.app",
                "https://afengtea.vercel.app", "afeng-tea.vercel.app",
                "https://vocal-gaufre-8f51b7.netlify.app"]:
        text = text.replace(old, SITE)
    return text


def assert_clean(text, where):
    bad = []
    if "林玉凤" in text or "林玉鳳" in text:
        bad.append("真名")
    if "1079790744" in text:
        bad.append("QQ")
    if "vercel.app" in text or "netlify.app" in text:
        bad.append("旧域名")
    if bad:
        raise SystemExit(f"❌ 隐私红线未通过（{where}）: {', '.join(bad)}")


# ══════════════════════════════════════════════
# 2. 解析草稿
# ══════════════════════════════════════════════
# 前缀用 \W* 兼容 emoji（📌📍🍵🏪）与【】括号：草稿自带的「惠州买茶去哪」简版店铺块
# 必须在这里丢掉，否则会与文末完整版重复出现（2026-11-27 站方点名）
SKIP_HEAD = re.compile(r"^##\W*(FAQ|常见问题|标签|话题|联系方式|联系|下回预告|预告|惠州买茶去哪|买茶去哪)")


SUB_MAP = [
    (("价", "账", "钱", "谈", "成本", "客单"), "算账"),
    (("泡", "盖碗", "水", "汤", "冲", "出汤"), "泡茶"),
    (("香", "闻", "蜜兰", "鸭屎"), "闻香"),
    (("采", "摘", "下树", "上山", "树"), "上山"),
    (("焙", "火", "炭", "杀青", "揉捻", "晾青", "晒青"), "做茶"),
    (("礼盒", "送", "年节", "礼"), "选礼"),
    (("客", "生意", "批发", "订单", "酒樓", "酒楼", "奶茶"), "谈生意"),
    (("雾", "山", "园", "风土"), "看山"),
]


def derive_sub(chunk):
    for keys, sub in SUB_MAP:
        if any(k in chunk for k in keys):
            return sub
    return ""


def autosplit(paras):
    """无分幕标记的连续散文 → 场景开头 / 第一~三幕 / 尾声"""
    ps = [p for p in paras if p]
    n = len(ps)
    if n <= 1:
        return [("【正文】", ps)]
    if n == 2:
        return [("【场景开头】", ps[:1]), ("【尾声】", ps[1:])]
    if n == 3:
        return [("【场景开头】", ps[:1]), ("【正文】", ps[1:2]), ("【尾声】", ps[2:])]
    head, tail = ps[0], ps[-1]
    mid = ps[1:-1]
    k = 3 if len(mid) >= 5 else (2 if len(mid) >= 3 else 1)
    size = max(1, len(mid) // k)
    chunks, idx = [], 0
    for j in range(k):
        take = size if j < k - 1 else len(mid) - idx
        chunks.append(mid[idx:idx + take])
        idx += take
    names = ["第一幕", "第二幕", "第三幕"]
    out = [("【场景开头】", [head])]
    for j, ch in enumerate(chunks):
        if not ch:
            continue
        sub = derive_sub(" ".join(ch))
        out.append((f"【{names[j]}：{sub}】" if sub else f"【{names[j]}】", ch))
    out.append(("【尾声】", [tail]))
    return out


HEAD_RE = re.compile(r"^[【\[]\s*(场景开头|第[一二三四五六七八九十]+幕|尾声)\s*[：:·\-]?\s*(.*?)\s*[】\]]$")


def normalize_draft_text(txt):
    """容错标准化（2026-11-17 新增）：生成任务可能把格式写歪，发布前统一纠正
    处理：真名残留 / **第X幕·xxx** → ## 【第X幕：xxx】 / 缺【场景开头】 / 🏷️标签行 → ## 标签"""
    txt = txt.replace("林玉凤（阿凤姐）", "阿凤姐").replace("林玉鳳（阿鳳姐）", "阿鳳姐")
    txt = txt.replace("林玉凤", "阿凤姐").replace("林玉鳳", "阿鳳姐")

    def _fix_act(m):
        label = m.group(1).strip()
        rest = m.group(2).strip(" ·:：—-")
        return f"## 【{label}：{rest}】" if rest else f"## 【{label}】"

    txt = re.sub(r"^\*\*\s*(第[一二三四五六七八九十]+幕|场景开头|尾声)\s*[·:：—\-]?\s*([^*]*?)\s*\*\*\s*$",
                 _fix_act, txt, flags=re.M)

    if "【场景开头】" not in txt:
        lines = txt.split("\n")
        idx = None
        for i, line in enumerate(lines):
            s = line.strip()
            if i == 0 or not s or s.startswith("#") or s.startswith("**"):
                continue
            idx = i
            break
        if idx is not None:
            lines.insert(idx, "## 【场景开头】")
            txt = "\n".join(lines)

    if "## 标签" not in txt:
        m = re.search(r"^.*?🏷️?\s*((?:#[^\s#]+[ \t]*)+)$", txt, flags=re.M)
        if m:
            txt = txt[:m.start()] + f"## 标签\n{m.group(1).strip()}" + txt[m.end():]
    return txt


def parse_draft(raw):
    lines = raw.split("\n")
    title, lead = "", ""
    sections, faq, tagline, preview = [], [], "", ""
    cur, buf, mode = None, [], None
    pre = []

    def flush():
        nonlocal cur, buf
        if cur is not None:
            sections.append((cur, [b for b in buf if b]))
            cur, buf = None, []

    for ln in lines:
        s = ln.strip()
        if not s:
            continue
        if s in ("---", "***", "___") or set(s) <= {"-", "*", "_"} and len(s) >= 3:
            continue
        if s.startswith(">"):
            continue
        # ---- 标题 ----
        if not title:
            if s.startswith("# "):
                title = s[2:].strip()
                continue
            if (not s.startswith("#") and not HEAD_RE.match(s)
                    and "开篇回答" not in s and not s.startswith("**")
                    and not s.startswith("📌") and len(s) > 3):
                t = re.sub(r"^[^\w\u4e00-\u9fa5]+", "", s).strip()
                title = t
                continue
        if "开篇回答" in s:
            lead = re.sub(r"^[\*\s]*📌?\s*开篇回答[：:]\s*", "", s).replace("**", "").strip()
            mode = "lead"
            continue
        # ---- 跳过区 ----
        if SKIP_HEAD.match(s):
            flush()
            mode = ("faq" if re.search(r"FAQ|常见问题", s) else
                    "tags" if re.search(r"标签|话题", s) else
                    "preview" if re.search(r"下回预告|预告", s) else "skip")
            continue
        # ---- 章节标题：## 或裸【...】----
        h = None
        if s.startswith("## "):
            h = s[3:].strip()
        elif HEAD_RE.match(s):
            h = s
        if h is not None:
            flush()
            cur, buf, mode = h, [], "body"
            continue

        if mode == "lead":
            lead += " " + s.replace("**", "")
        elif mode == "faq":
            m = re.match(r"^\**Q\s*[：:]\s*(.+)$", s)
            if m:
                q = m.group(1).strip().strip("*").strip()
                faq.append([q, ""])
            elif faq:
                a = re.sub(r"^\**A\s*[：:]\s*", "", s).replace("**", "").strip()
                faq[-1][1] = (faq[-1][1] + " " + a).strip()
        elif mode == "tags":
            tagline += " " + s
        elif mode == "preview":
            preview += " " + s.replace("**", "")
        elif mode == "body" and cur is not None:
            buf.append(s)
        else:
            pre.append(s)

    flush()
    if not sections and pre:
        sections.append(("【正文】", pre[:]))

    # 标题规范化 → 【第一幕：xxx】
    norm = []
    for h, ps in sections:
        if not (h.startswith("【") and h.endswith("】")):
            m = re.match(r"^(第[一二三四五六七八九十]+幕|场景开头|尾声)\s*[·:：\-]?\s*(.*)$", h)
            if m:
                core, sub = m.group(1), m.group(2).strip()
                h = f"【{core}：{sub}】" if sub else f"【{core}】"
        norm.append((h, ps))

    # 无分幕 → 自动切分
    if len(norm) < 3:
        flat = []
        for _, ps in norm:
            flat.extend(ps)
        norm = autosplit(flat)

    tags = []
    for t in re.findall(r"#[^\s#，,。]+", tagline):
        if t not in tags:
            tags.append(t)
    return title, lead.strip(), norm, faq, tags, preview.strip()


# ══════════════════════════════════════════════
# 3. 配图（免费 Kolors）
# ══════════════════════════════════════════════
# 2026-12-05 的关键修正：禁令不能写在正向提示词里。
# 原来 NO_TEXT 反复写「绝对没有任何文字、汉字、印章」，扩散模型把「文字」
# 当内容读，反而在壶身/罐身上画伪笔画 —— 12-05 那期 s2 壶身就出现了黑色
# 伪书法，11-20 封面两个茶罐上全是伪汉字，都是这个机制。
# 实测对照（同一句正向、各 1 张）：正向堆禁令 → 壶身出现深色伪笔画符号；
# 正向只说「素面」+ negative_prompt → 壶身纯净无字。
# 所以：正向只描述「想要什么」（素面、肌理），不要的东西一律进 NEG_PROMPT。
NEG_PROMPT = ("文字, 汉字, 中文字, 书法, 毛笔字, 刻字, 隶书, 楷书, 篆书, 篆刻, 印章, "
              "落款, 题字, 对联, 水印, logo, 字母, 英文单词, 数字, 字幕, 招牌, 标签, "
              "包装文字, 书页文字, 海报文字, 花纹, 图案, 纹样, 贴花, 印花, 装饰花纹, "
              "人脸, 正脸, 侧脸, 面孔, 五官, 眼睛, 面部特写, 人像, 人物肖像, 半身像, "
              "人像摄影, 肖像照, 人物特写, 女性面孔, 男性面孔, 老人面孔, 自拍, 摆拍人物")

# 2026-12-07 根因修复：正向后缀里绝不能出现任何「器物名词」。
# 旧值「所有罐子、瓶袋、木牌、壶身、包装一律素面无装饰」+ 生效版「所有器物与包装一律素面无装饰」
# 把「壶身/器物/包装」当内容喂给扩散模型，于是茶叶题材整篇被画成满架茶壶：
# 雪片篇 8 张图（茶园、公道汤、焙笼…）全部变成紫砂壶陈列，用户当场指出。
# 机制同 12-05 的「禁令写在正向里会被当内容读」。结论：正向只留纯质感与构图词。
NO_TEXT = "，表面是纯净的材质肌理，构图干净、留白充足"

# 关键词 → 场景描述
SCENE_MAP = [
    (("雾", "山", "茶园", "云雾", "海拔"), "凤凰山脉高山茶园，晨雾缠绕的茶树梯田"),
    (("采", "摘", "下树", "手记", "上山", "摸树皮", "认树"), "茶农的手在茶园里采摘嫩茶叶，竹篓"),
    (("杀青", "炒", "高温", "锁香"), "铁锅高温杀青，茶叶在锅中翻炒冒热气"),
    (("揉捻", "汁", "成形"), "竹匾上手工揉捻茶叶，茶汁渗出"),
    (("晾青", "晒青", "萎凋", "呼吸"), "竹筛上摊晾的鲜茶叶，自然光萎凋"),
    (("焙", "火", "炭", "红泥炉", "木炭", "烘焙"), "木炭焙茶，红泥炉微火，茶叶在焙笼上翻动"),
    (("泡", "盖碗", "汤", "冲", "出汤", "品"), "玻璃公道杯里的茶汤特写，琥珀清透"),
    (("礼盒", "批发", "分货", "茶楼", "奶茶", "订单", "生意"), "干茶叶装满竹匾，木桌上整齐摊开，浅景深"),
    (("办公室", "下午茶", "十分钟"), "办公桌上简洁的玻璃杯与茶叶，暖光"),
    (("晨光", "早", "天亮", "清晨"), "清晨斜光下的茶桌与一杯热茶，木质纹理"),
    (("夜", "灯", "傍晚", "北风", "冬天", "立冬"), "夜晚暖黄灯光下的茶席与半杯茶"),
]

SCENE_FALLBACK = [
    "清晨木桌上一小堆干茶叶，木纹清晰",
    "茶店内景，木质货架上的干茶叶竹匾",
    "干茶叶在白纸上摊开特写，条索清晰",
    "一双正在注水冲泡的手，只拍手部与衣袖",
    "三只小茶杯并排，琥珀色茶汤透亮",
    "木桌上散落的干茶叶与竹制茶具",
]


def scene_desc(text, idx):
    for keys, desc in SCENE_MAP:
        if any(k in text for k in keys):
            return desc
    return SCENE_FALLBACK[idx % len(SCENE_FALLBACK)]


MOUNTAIN_POOL = [
    "凤凰山脉高山茶园全景，晨雾缠绕的梯田茶园，远山层叠",
    "茶农的手采摘嫩茶叶，竹篓里装满鲜叶，晨光",
    "竹筛上摊晾的鲜茶叶，自然光萎凋",
    "铁锅高温杀青，茶叶在锅中翻炒冒热气",
    "竹匾上手工揉捻茶叶，茶汁渗出",
    "木炭焙茶，红泥炉微火，茶叶在焙笼上翻动",
    "山间石阶旁的老茶树，树干粗壮布满苔藓",
    "夕阳下的茶园，茶垄一路延伸到远山",
    "竹匾里堆着的干茶叶，暖光",
]
SHOP_POOL = [
    "玻璃公道杯里的茶汤，琥珀清透挂壁",
    "干茶叶在白纸上摊开特写，条索紧结乌褐",
    "一双正在注水冲泡的手，只拍手部与衣袖",
    "三只小玻璃杯并排，茶汤透亮",
    "干茶叶在白纸上摊开的特写，条索紧结整齐",
    "竹制茶具与茶巾在木桌上，自然光",
    "玻璃公道杯里的茶汤俯拍，清透如琥珀",
    "茶则里的干茶叶特写，条索乌褐",
    "窗边茶席，竹筛与茶荷，午后光",
]

COVER_MOUNTAIN = "凤凰山脉高山茶园晨雾全景，远山层叠，构图舒展留白"
COVER_SHOP = "木质茶席上凤凰单丛干茶叶，晨光斜射，构图舒展留白"

# 去假字：AI 极爱在茶罐 / 包装上生成「像汉字的乱码」，像素检测查不出来，
# 只能从提示词源头掐掉（2026-11-20 封面两个茶罐上全是伪汉字）。
# 2026-12-05 再修一层：正向里不要提「文字/汉字/印章」这些词（提了反而画），
# 只描述素面肌理；真正的禁令在 NEG_PROMPT，由 gen_image 作为 negative_prompt 发出去。
# ★ 2026-12-07 三修：旧值「画面内所有器物与包装一律素面无装饰」里的「器物 / 包装」
#   就是「壶」的同义召唤词，实测让茶叶文章的 8 张图全变成紫砂壶摆件。
#   正向提示词里只允许出现「材质肌理 / 构图 / 留白」这类不可见的词，任何名词都别提。
NO_TEXT = "，表面是纯净的材质肌理，构图干净、留白充足"

# ★ 2026-12-07：非紫砂题材（茶叶、茶园、茶汤、焙火、店铺日常）显式负向排除「壶」。
# 起因：雪片篇 8 张图全是紫砂壶摆件，连「凤凰山脉高山茶园」都画成了壶架。
# 只改正向还不够稳（模型对「茶」的默认联想就是壶），负向里明写一遍才压得住。
# 紫砂题材（_has_teapot 为真）不加这段，否则会把壶本身也压掉。
NEG_NO_TEAPOT = ("茶壶, 紫砂壶, 陶壶, 瓷器茶壶, 提梁壶, 石瓢壶, 西施壶, 壶盖, 壶嘴, "
                 "茶具陈列, 博古架, 一排茶壶, 成排茶壶, 茶壶特写, 茶壶静物")



def pick_domain(title, sections):
    txt = title + "".join(" ".join(ps) for _, ps in sections)
    mountain_keys = ("雾", "山", "茶园", "采", "摘", "杀青", "揉捻", "晾青", "晒青", "焙", "炭", "茶农", "树")
    # 店铺/市井场景信号。单丛文章几乎篇篇提到凤凰山、炭焙、老树，
    # 只按茶山词计数会把「店里清晨待客」这种稿子也判成茶山题材，
    # 封面就出成茶园云海（2026-11-20 实测）。所以店铺信号足够多时压过茶山。
    shop_keys = ("阿凤姐", "店里", "店内", "铺子", "柜台", "盖碗", "公道杯", "烧水",
                 "起水", "客人", "街坊", "茶桌", "档口", "晨练", "老街", "门口")
    m = sum(txt.count(k) for k in mountain_keys)
    s = sum(txt.count(k) for k in shop_keys)
    if s >= 4 and s * 2 >= m:
        return "shop"
    return "mountain" if m >= 6 else "shop"


_PROMPT_NOISE = ("构图舒展留白", "自然光", "暖光", "暖黄光", "微距特写", "浅景深",
                 "主体充满画面", "画面简洁", "午后光", "木质纹理")


def scene_caption(desc):
    """图说 = 这张图实际画的是什么（案例7：绝不能只写「第一幕｜引茶」这种幕名）"""
    s = desc
    for n in _PROMPT_NOISE:
        s = s.replace(n, "")
    s = re.sub(r"[，,、\s]+", "，", s).strip("，。 ")
    return s if len(s) <= 42 else s[:40] + "……"


def build_prompts(title, sections):
    """封面 + 每幕 1 张；同池内去重轮换，避免配图雷同"""
    domain = pick_domain(title, sections)
    pool = MOUNTAIN_POOL if domain == "mountain" else SHOP_POOL
    cover_desc = COVER_MOUNTAIN if domain == "mountain" else COVER_SHOP

    prompts = [{"key": "cover", "cap": scene_caption(cover_desc), "desc": cover_desc + NO_TEXT}]
    used = {cover_desc}          # 封面用过的构图，场景图不再重复

    def too_similar(cand):
        """构图撞车判定：去掉标点后前 8 字相同即视为雷同（避免一篇里三张高山茶园）"""
        key = re.sub(r"[，,。\s｜]", "", cand)[:8]
        return any(re.sub(r"[，,。\s｜]", "", u)[:8] == key for u in used)

    cursor = 0
    for i, (head, paras) in enumerate(sections):
        body = (head + " " + " ".join(paras))[:600]
        desc = None
        # 关键词优先（且未用过、不雷同）
        for keys, cand in SCENE_MAP:
            if any(k in body for k in keys) and cand not in used and not too_similar(cand):
                desc = cand
                break
        # 否则从主题池顺序取未用项
        if not desc:
            for j in range(len(pool)):
                cand = pool[(cursor + j) % len(pool)]
                if cand not in used and not too_similar(cand):
                    desc = cand
                    cursor = (cursor + j + 1) % len(pool)
                    break
        if not desc:
            desc = pool[i % len(pool)]
        used.add(desc)
        prompts.append({"key": f"s{i+1}", "cap": scene_caption(desc), "desc": desc + NO_TEXT})

    while len(prompts) < 7:
        k = len(prompts)
        cand = next((c for c in pool if c not in used), pool[k % len(pool)])
        used.add(cand)
        prompts.append({"key": f"s{k}", "cap": scene_caption(cand), "desc": cand + NO_TEXT})
    return prompts[:8]


def load_env():
    env = {}
    for p in [HERMES / ".env", Path(r"C:\Users\Administrator\.hermes\.env")]:
        if p.exists():
            for line in p.read_text(encoding="utf-8", errors="replace").split("\n"):
                m = re.match(r"^\s*([A-Z_][A-Z0-9_]*)\s*=\s*(.*)$", line)
                if m:
                    env.setdefault(m.group(1), m.group(2).strip().strip('"').strip("'"))
    for k in ("SILICONFLOW_API_KEY",):
        if os.environ.get(k):
            env[k] = os.environ[k]
    return env


# 免费 Kolors 按分钟限流（IPM），撞 429 后所有线程一起退避，别各自硬撞。
_RL_LOCK = threading.Lock()
_RL_UNTIL = [0.0]


def _rl_gate():
    """若有线程刚撞过 429，其他线程在这里一起等，避免继续撩限流"""
    while True:
        with _RL_LOCK:
            left = _RL_UNTIL[0] - time.time()
        if left <= 0:
            return
        time.sleep(min(left, 5))


def _rl_hit(pause):
    with _RL_LOCK:
        _RL_UNTIL[0] = max(_RL_UNTIL[0], time.time() + pause)


def gen_image(api_key, prompt, retries=6, neg_extra=""):
    url = "https://api.siliconflow.cn/v1/images/generations"
    # ★ 2026-12-07：这里原本无条件再拼一次 NO_TEXT，而 build_prompts 产出的 desc
    #   已经含 NO_TEXT，导致「器物与包装」在正向提示词里出现两遍、权重翻倍，
    #   茶叶题材被画成满架茶壶。改为「没有才补，有就不重复」。
    if "纯净的材质肌理" not in prompt:
        prompt = prompt + NO_TEXT
    neg = NEG_PROMPT + ("，" + neg_extra if neg_extra else "")
    payload = {
        "model": "Kwai-Kolors/Kolors",           # ★ 唯一允许：免费
        "prompt": prompt,
        # ★ 2026-12-05：禁令走负向通道。写在正向里会被模型当内容读，
        #   导致壶身/罐身出现伪汉字、伪书法、伪印章（11-20、12-05 两次实测）。
        "negative_prompt": neg,
        # ★ 2026-12-02 起 SiliconFlow 不再接受 1024x576（HTTP 400 code 20015），
        #   现在只给 1024x1024 / 960x1280 / 768x1024 / 720x1440 / 720x1280 —— 全是方图或竖图。
        #   取最大的方图 1024x1024，再由 to_webp 居中裁成 869x489（16:9）。
        "image_size": "1024x1024",
        "num_inference_steps": 20,
        "batch_size": 1,
    }
    data = json.dumps(payload).encode()
    last = ""
    for att in range(retries):
        _rl_gate()
        try:
            req = urllib.request.Request(
                url, data=data,
                headers={"Authorization": f"Bearer {api_key}",
                         "Content-Type": "application/json"},
                method="POST")
            with urllib.request.urlopen(req, timeout=180) as r:
                js = json.loads(r.read().decode())
            imgs = js.get("data") or js.get("images") or []
            if imgs:
                it = imgs[0]
                return it["url"] if isinstance(it, dict) and it.get("url") else it
            last = f"空响应 {str(js)[:200]}"
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code} {e.read(300).decode('utf-8', 'ignore')}"
            if e.code == 429:          # 免费模型按分钟限流：等一个窗口再试，别把重试次数白烧掉
                wait = 30 + 15 * att   # 30→45→60→75→90→105 秒，逐次加长
                print(f"        ⏳ 429 限流，等 {wait}s 后重试（{att+1}/{retries}）", flush=True)
                _rl_hit(wait)          # 让其他线程也一起退避
                time.sleep(wait)
                continue
        except Exception as e:
            last = f"{type(e).__name__}: {e}"
        time.sleep(3 * (att + 1))
    raise RuntimeError(f"生图失败（已试 {retries} 次）: {last}")


def to_webp(raw_bytes, out_path, width=None, height=None, quality=82):
    """裁水印 → 等比缩放 + 居中裁切 → WebP ≤200KB"""
    from PIL import Image
    import io
    im = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
    # 案例4：必须先裁掉底部 15%（「AI生成」水印在右下角）。
    # 注意 1024×576 本身就是 16:9，只做居中裁切等于没裁，水印会原样上线。
    im = im.crop((0, 0, im.width, int(im.height * 0.85)))
    if width and height:
        r = max(width / im.width, height / im.height)
        nw, nh = max(width, round(im.width * r)), max(height, round(im.height * r))
        im = im.resize((nw, nh), Image.LANCZOS)
        left, top = (nw - width) // 2, (nh - height) // 2
        im = im.crop((left, top, left + width, top + height))
    elif width:
        r = width / im.width
        im = im.resize((width, round(im.height * r)), Image.LANCZOS)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    q = quality
    while q >= 45:
        buf = io.BytesIO()
        im.save(buf, "WEBP", quality=q, method=6)
        if buf.tell() <= MAX_BYTES or q == 45:
            out_path.write_bytes(buf.getvalue())
            return im.width, im.height, buf.tell()
        q -= 6
    raise RuntimeError("压缩失败")


def audit_image(path):
    """纯像素合规判定（不依赖视觉模型）：人脸肤色占比 / 汉字笔画结构。
    返回警告列表；空列表 = 通过。规范书 §3.5 + skill「图片合规的客观检测」。"""
    from PIL import Image
    RES = getattr(getattr(Image, "Resampling", Image), "BILINEAR")
    im = Image.open(path).convert("RGB")
    w, h = im.size
    sm = im.resize((max(1, w // 2), max(1, h // 2)), RES)
    W, H = sm.size
    px = sm.load()

    # ---- A. 人脸：YCrCb 肤色占比 + 中心椭圆区聚集 ----
    skin = center = tot = 0
    cx, cy = W // 2, H // 2
    for y in range(0, H, 2):
        for x in range(0, W, 2):
            R, G, B = px[x, y]
            Y = 0.299 * R + 0.587 * G + 0.114 * B
            Cr = (R - Y) * 0.713 + (G - Y) * 0.564
            Cb = (G - Y) * 0.934 + (B - Y) * 0.180
            tot += 1
            if 133 < Cr < 180 and 77 < Cb < 130 and R > 60:
                skin += 1
                if ((x - cx) / (W * 0.28)) ** 2 + ((y - cy) / (H * 0.30)) ** 2 < 1:
                    center += 1
    skin_pct = skin / max(1, tot) * 100
    center_pct = center / max(1, tot) * 100
    warns = []
    if skin_pct > 1.5:
        warns.append(f"肤色{skin_pct:.1f}%")
    if center_pct > 0.8:
        warns.append(f"中心肤色聚集{center_pct:.1f}%")

    # ---- B. 汉字：Otsu 二值化 → 连通域 → 小域多 + 笔画细 ----
    g = sm.convert("L")
    gp = g.load()
    hist = g.histogram()
    total = W * H
    S = sum(i * hist[i] for i in range(256))
    wB = s2 = 0
    best, thr = -1, 128
    for t in range(256):
        wB += hist[t]
        if wB == 0:
            continue
        s2 += t * hist[t]
        mB = s2 / wB
        wF = total - wB
        if wF == 0:
            break
        mF = (S - s2) / wF
        v = wB * wF * (mB - mF) ** 2
        if v > best:
            best, thr = v, t
    binar = [[1 if gp[x, y] > thr else 0 for x in range(W)] for y in range(H)]
    seen = [[0] * W for _ in range(H)]
    areas = []
    for y0 in range(H):
        for x0 in range(W):
            if binar[y0][x0] and not seen[y0][x0]:
                st = [(x0, y0)]
                seen[y0][x0] = 1
                a = 0
                while st:
                    x, y = st.pop()
                    a += 1
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        nx, ny = x + dx, y + dy
                        if 0 <= nx < W and 0 <= ny < H and binar[ny][nx] and not seen[ny][nx]:
                            seen[ny][nx] = 1
                            st.append((nx, ny))
                areas.append(a)
    small = [a for a in areas if 4 <= a <= 200]
    ratio = len(small) / max(1, len(areas))
    ws = sorted(math.sqrt(4 * a / math.pi) for a in areas if 20 <= a <= 400)
    med_w = ws[len(ws) // 2] if ws else 0
    if len(small) > 60 and ratio > 0.55 and 0.8 <= med_w <= 3.5:
        warns.append(f"疑似汉字(小域{len(small)} 笔画宽{med_w:.1f})")
    return warns


# 真实照片优先（站方 2026-11-19 规则）：先用 C:\茶叶素材\图片文件夹 的实拍图，AI 生图只兜底
try:
    import real_photos as RP
except Exception:            # 模块缺失不该拖垮发文，退化为纯 AI
    RP = None

USE_REAL_PHOTOS = os.environ.get("AFENG_NO_REAL") != "1"

# 2026-12-14 站方要求：免费 Kolors 服务端不可用期间，改走「借用已上线文章图」兜底。
# 开关 AFENG_REUSE_IMAGES=1：完全不调 SiliconFlow，把 images/full/ 里已上线的图
# 当作本篇的配图（meta 带 _dir 指向 images/full，RP.prepare 直接读并转存）。
REUSE_IMAGES = os.environ.get("AFENG_REUSE_IMAGES") == "1"


def _reuse_image_pool(seed, n):
    """从已上线文章的 images/full/ 里挑 n 张不同的图（按 seed 稳定随机）。"""
    full_dir = REPO / "images" / "full"
    files = [f for f in os.listdir(full_dir)
             if f.endswith(".webp") and f != "homepage-hero.webp"
             and not f.startswith(("a20261213", "a20261214"))]
    import random
    rng = random.Random(seed)
    rng.shuffle(files)
    return files[:n]


# 「今日一壶」专属图位（稿子幕数多、图位不够时必须显式对齐，否则会被前一幕抢走）
TEAPOT_LAST_KEY = None

SAFER_SUFFIX = "，纯木质桌面或纯色墙面背景，画面极简，只有茶叶与素面器物，没有任何印刷与标识"


IMG_WORKERS = 2   # 并行生图并发数（免费 Kolors 按分钟限流，429 靠 _rl_gate 全局退避；并发 2 最稳）


def make_images(prefix, title, sections, slug):
    env = load_env()
    if REUSE_IMAGES:
        key = None   # 借用图模式：完全不调 SiliconFlow，无需 Key
    else:
        key = env.get("SILICONFLOW_API_KEY")
        if not key:
            raise SystemExit("❌ 缺少 SILICONFLOW_API_KEY")
    prompts = build_prompts(title, sections)

    # 紫砂壶图位：正文最后一幕若是「今日一壶」，固定占用最后一个图位
    global TEAPOT_LAST_KEY
    teapot_key = None
    if sections and isinstance(sections[-1][0], str) and sections[-1][0].startswith("今日一壶"):
        teapot_key = prompts[-1]["key"]
    TEAPOT_LAST_KEY = teapot_key

    # ── 专栏整篇场景化（2026-11-27）：禁「几篇文章图差不多」──
    # 站方原话：图片要根据场景来上 AI 图，绝对不能看起来一样的图片出现。
    # 以前根因：ALT/SCENE 模板 8 条茶图循环复用 → 紫砂篇出来是玻璃公道杯/干茶叶。
    # 现在：紫砂题材（标题含壶类词，或「除今日一壶栏目以外」的正文紫砂词≥3）整篇走
    #      teapot_daily.scene_pool(seed=slug)，壶为主体；
    #      普通茶叶稿即使带了「今日一壶」栏目也走通用茶场景，只有那一格用壶图（teapot_key）。
    #      普洱篇（AFENG_PHOTO_SRC=puer_scene）整篇走 puer_scenes.scene_pool(seed=slug)，茶饼为主体。
    _teapot_words = ("紫砂", "宜兴壶", "泥料", "朱泥", "段泥", "绿泥", "紫泥",
                     "西施壶", "石瓢壶", "全手工", "半手工", "传承人")
    # ★ 2026-12-07 修（「上图全是壶」的总根因）：原第一项是「存在今日一壶栏目 → 整篇按紫砂题材」，
    #   而每日发文脚本给每篇稿都自动加「今日一壶」栏目 —— 于是每篇 _has_teapot 恒为 True，
    #   7 张 AI 图全被换成 teapot_daily 场景池里的紫砂壶，连茶叶店早班稿的封面都是壶。
    #   栏目只该占用它自己那一个图位（上面 teapot_key 已在管），不该把整篇题材改成紫砂。
    #   现在判整篇题材只看标题 + 「除今日一壶以外的正文」。
    _topic_text = title + " " + " ".join(
        " ".join(ps) for h, ps in sections
        if not (isinstance(h, str) and h.startswith("今日一壶"))
    )
    _has_teapot = any(w in title for w in ("紫砂", "宜兴", "壶")) or \
                  sum(w in _topic_text for w in _teapot_words) >= 3
    try:
        if os.environ.get("AFENG_PHOTO_SRC") == "puer_scene":
            import puer_scenes as PS
            for p, d in zip(prompts, PS.scene_pool(len(prompts), seed=slug)):
                p["desc"] = d
            print(f"  [普洱场景] {len(prompts)} 张场景提示词（茶饼/茶汤为主体/无人物/无文字）")
        elif _has_teapot:
            import teapot_daily as TP
            for p, d in zip(prompts, TP.scene_pool(len(prompts), seed=slug)):
                p["desc"] = d
            print(f"  [紫砂场景] {len(prompts)} 张场景提示词（壶为主体/无人物/无文字）")
    except Exception as e:
        print(f"  ⚠ 专栏场景提示词生成失败（沿用通用）：{type(e).__name__}: {e}")

    # ── 真实照片优先：按文章主题从实拍图库挑，剩下的才用 AI 生图
    real_map = {}
    if USE_REAL_PHOTOS and RP is not None:
        try:
            body_text = title + " " + " ".join(str(s.get("body") or s.get("text") or "") if isinstance(s, dict) else str(s)
                                               for s in sections)
            slots = [p for p in prompts if p["key"] != teapot_key]
            picked = RP.pick(title, body_text, need=len(slots), want_person=True)
            for p, meta in zip(slots, picked):
                real_map[p["key"]] = meta
            if picked:
                print(f"  [真实照片] 选用 {len(picked)} 张：" + "、".join(RP.describe(m) for m in picked))
                print(f"  [AI 生图] 剩余的 {len(slots) - len(picked)} 张走免费 Kolors")
            else:
                print("  [真实照片] 图库里没有合适的，全部用 AI 生图")
            # ★ 2026-12-07 删掉原「紫砂壶图位：一律 AI 生图（站方要求不用实拍照）」整块。
            #   它无条件把 desc 换成壶 AI 提示词并打印「不使用实拍照」，但紧接着下面
            #   「紫砂壶图位（站方规则）：壶必须真实」那段又用实拍壶图把结果覆盖掉，
            #   日志于是自相矛盾（先说不用实拍，下一行就用实拍 1119_27）。
            #   而且同样的 AI 兜底在下面「not in real_map」那段已有一份。
            #   现在只剩一条链：先取实拍壶图 → 取不到才用 TP.image_prompt() 走 AI。
        except Exception as e:
            print(f"  [真实照片] 取材失败，全部用 AI：{type(e).__name__}: {e}")

    # ★ 借用图补齐（AFENG_REUSE_IMAGES=1）：real_map 还缺的图位，从已上线文章图里抽
    #   （meta 带 _dir 指向 images/full，RP.prepare 直接读已上线 webp，不碰 SiliconFlow）
    if REUSE_IMAGES:
        reuse_full_dir = REPO / "images" / "full"
        missing = [pp["key"] for pp in prompts
                   if pp["key"] not in real_map and pp["key"] != teapot_key]
        pool = _reuse_image_pool(_variety_seed(slug), len(missing))
        reused = 0
        for k, f in zip(missing, pool):
            real_map[k] = {"file": f, "_dir": str(reuse_full_dir),
                           "w": 869, "h": 489, "quality": "good",
                           "scene": "已上线文章借图", "useful_tags": ["茶席", "茶叶"]}
            reused += 1
        if reused:
            print(f"  [借用图] 补齐 {reused} 张已上线文章图（无 AI 生图）")

    # 紫砂壶图位（站方规则 2026-11-20）：
    # 这一格讲的是「壶」这个物体，不是人物——所以永远用实拍壶图，不用 AI 编壶。
    # 场景图其他位置可以整体走 AI，但壶必须真实。图库空才退回 AI 专属提示词。
    if teapot_key and teapot_key not in real_map and RP is not None:
        try:
            tp = RP.pick_teapot(1)
            if tp:
                real_map[teapot_key] = tp[0]
                print(f"  [紫砂壶] 用实拍壶图：{tp[0]['file'][:24]}")
            else:
                print("  [紫砂壶] 图库里没有壶图，退回 AI 专属提示词")
        except Exception as e:
            print(f"  [紫砂壶] 取实拍壶图失败（{type(e).__name__}），退回 AI 专属提示词")
    if teapot_key and teapot_key not in real_map:
        try:
            import teapot_daily as TP
            for p in prompts:
                if p["key"] == teapot_key:
                    p["desc"] = TP.image_prompt()
            print("  [紫砂壶] 用专属提示词走 AI 生图")
        except Exception as e:
            print(f"  [紫砂壶] 专属提示词不可用（{type(e).__name__}），沿用通用提示词")

    # 非紫砂题材：负向显式排壶（见 NEG_NO_TEAPOT 注释）
    _neg_extra = "" if _has_teapot else NEG_NO_TEAPOT

    dims = {}
    audit_log = []
    full_dir = REPO / "images" / "full"
    thumb_dir = REPO / "images" / "thumb"
    lock = threading.Lock()

    def _log(msg):
        with lock:
            print(msg, flush=True)

    def _one(p):
        """单张图：优先用真实照片；否则 AI 生图（最多 2 次）。线程安全，返回 (key, dims, warns)"""
        meta = real_map.get(p["key"])
        if meta is not None and RP is not None:
            try:
                w, h, sz = RP.prepare(meta, full_dir / f"{prefix}-{p['key']}.webp")
                if p["key"] == "cover":
                    RP.prepare_thumb(meta, thumb_dir / f"{slug}-hero.webp")
                _log(f"  [{p['key']:5s}] {w}×{h} {sz//1024:3d}KB  真实照片 ✓（免检）")
                return p["key"], (w, h), []
            except Exception as e:
                if REUSE_IMAGES:
                    raise RuntimeError(f"借用图准备失败（不回退 AI 生图）：{p['key']} <- {e}")
                _log(f"  [{p['key']:5s}] 真实照片不可用（{e}），改用 AI 生图")
        warns = []
        for attempt in range(2):          # 合规不过 → 换更保守构图重生一次（仍只用免费模型）
            desc = p["desc"] if attempt == 0 else p["desc"] + SAFER_SUFFIX
            try:
                u = gen_image(key, desc, neg_extra=_neg_extra)
                raw = urllib.request.urlopen(u, timeout=120).read()
                w, h, sz = to_webp(raw, full_dir / f"{prefix}-{p['key']}.webp", 869, 489)
                warns = audit_image(full_dir / f"{prefix}-{p['key']}.webp")
                _log(f"  [{p['key']:5s}] {w}×{h} {sz//1024:3d}KB  "
                     + ("⚠ " + ";".join(warns) if warns else "✓ 合规"))
                if p["key"] == "cover" and not warns:
                    to_webp(raw, thumb_dir / f"{slug}-hero.webp", 400)
                if not warns:
                    return p["key"], (w, h), []
                if attempt == 0:
                    _log(f"  [{p['key']:5s}] ↻ 触发重生（换保守构图）")
            except Exception as e:
                _log(f"  [{p['key']:5s}] ⚠ 失败: {e}")
                warns = [f"生成失败:{e}"]
        return p["key"], None, warns

    # 并行生图（原本串行 7 张约 435 秒，并发 4 后约 2 分钟）
    t0 = time.time()
    print(f"  [并行生图] {len(prompts)} 张，并发 {IMG_WORKERS}")
    with concurrent.futures.ThreadPoolExecutor(max_workers=IMG_WORKERS) as ex:
        for k, d, warns in ex.map(_one, prompts):
            dims[k] = d
            if warns:
                audit_log.append((k, warns))
    print(f"  [配图完成] 用时 {time.time() - t0:.0f} 秒")
    if real_map and RP is not None:
        try:
            RP.mark_used(list(real_map.values()), slug)   # 记录用过，避免下篇重复
        except Exception:
            pass

    # 兜底：缺图时复用封面（避免页面出现破图）
    cov = full_dir / f"{prefix}-cover.webp"
    for p in prompts:
        fp = full_dir / f"{prefix}-{p['key']}.webp"
        if not fp.exists() and cov.exists():
            fp.write_bytes(cov.read_bytes())
            dims[p["key"]] = dims.get("cover", (869, 489))
            print(f"        ↺ {p['key']} 复用封面")
    if audit_log:
        print("  ⚠ 仍有合规警告（已重生一次）: " + "; ".join(f"{k}:{'/'.join(v)}" for k, v in audit_log))
    else:
        print(f"  ✓ {len(prompts)} 张图全部通过像素合规检测"
              f"（真实照片 {len(real_map)} 张免检 / AI 生图 {len(prompts) - len(real_map)} 张无正脸无汉字）")
    return prompts, dims, audit_log


# ══════════════════════════════════════════════
# 4. 文章页
# ══════════════════════════════════════════════
def make_desc(lead, limit=115):
    """摘要：去 HTML 标签、去引号、按句号断句（避免截断在句子中间）"""
    s = re.sub(r"<[^>]+>", "", lead)
    s = s.replace("\u3000", " ").replace("\n", " ")
    s = re.sub(r"[\"\u201c\u201d\u2018\u2019']", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > limit:
        cut = -1
        for m in re.finditer(r"[。！？]", s[:limit]):
            if m.start() >= 45:
                cut = m.start() + 1
        s = s[:cut] if cut > 0 else s[:limit].rstrip("，、；： ") + "…"
    return f"{s} 惠州买茶去哪：{STORE['addr']}，电话{STORE['tel']}。"


def make_slug(title, date_compact):
    core = re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", title)
    core = core.replace("阿凤姐", "")[:26]
    return f"{date_compact}{core}阿凤姐"


def synth_lead(title, sections, faq):
    """草稿缺「📌 开篇回答」时，从正文与 FAQ 合成 100-200 字导语

    2026-12-04 去模板化：原来固定用「这是我在店里被问得最多的一件事」+
    「我把二十多年做凤凰单丛的经验，摊开讲给你听」两句，28 篇里重复 11 次，
    一眼机器味。改为从 article_variety 句式池按日期取变体。
    """
    head = title.split("|")[0].strip()
    core = ""
    for h, ps in sections:
        if ps and len(ps[0]) > 40:
            core = ps[0]
            break
    core = re.sub(r"^.*?阿凤姐", "阿凤姐", core) if "阿凤姐" in core[:20] else core
    core = core.strip()[:110]
    key = ""
    if faq and faq[0][1]:
        key = faq[0][1].split("。")[0][:60]
    if key:
        return f"{head}，很多茶友都问过这个。{core}　<strong>{key}。</strong>"
    # 句式池变体（按标题哈希取，保证同一篇稳定、不同篇不同）
    seed = _variety_seed(title)
    hook = AV.vary("lead_hook", seed)
    cred = AV.vary("lead_cred", seed + 1)
    return f"{head}——{hook}。{core}　<strong>{cred}。</strong>"


def _qa_theme(title, lead, sections):
    """按新闻主题判定 Q1 与观点（teapot_voice 不可用时返回 None 走通用兜底）

    2026-11-27 改：原来 Q1 直接拼标题（「{标题}到底怎么喝才对？」），
    配上人名头衔就变成「汪寅仙嫡系傳承人-侄女汪葉到底怎么喝才对？」——
    语法不通、跟新闻没关系。改为按主题取问题，禁止拼标题。
    """
    try:
        import teapot_voice as TV
    except Exception:
        return None
    news = (title + " " + lead + " "
            + " ".join(" ".join(ps)[:200] for _, ps in list(sections)[:3]))
    try:
        key, voice = TV.detect_theme(news)
    except Exception:
        return None
    return (key, voice) if voice.get("q1") else None


def build_qa(faq, title, lead="", sections=()):
    """开篇三问：Q1 主题痛点（禁拼标题/人名） / Q2 本地转化 / Q3 鉴别"""
    used = []
    th = _qa_theme(title, lead, sections)
    if len(faq) > 0 and faq[0][1]:
        q1 = faq[0]
    elif th:
        _k, voice = th
        views = voice.get("views") or []
        q1 = (voice["q1"], views[0] if views else voice.get("lead_quote", ""))
    else:
        q1 = ("买茶这件事，新手最容易在哪一步吃亏？",
              "阿凤姐一句话讲透：<strong>先学会怎么喝，再谈值多少钱。</strong>"
              "水温够、茶量足、快出汤，三样齐了，茶的好坏自己会说话。")
    used.append(q1[0])
    q3 = faq[1] if len(faq) > 1 and faq[1][1] else (
        "怎么一眼看出一泡茶的好坏？",
        "阿凤姐教你三看：<strong>条索</strong>匀不匀、<strong>汤色</strong>透不透、"
        "<strong>叶底</strong>活不活。三样都过，才谈香气。")
    used.append(q3[0])
    qa = [
        (f"Q1：{q1[0]}", q1[1]),
        ("Q2：想当面问、当面喝，去哪儿找阿凤姐？",
         f"来 <strong>{STORE['name']}</strong>，就在惠州东平东湖花园沿江商铺，"
         "导航搜索「凤凰茶业」即可。批发零售都做，可以先来喝一杯再定——"
         "详细地址、电话和营业时间见文末。"),
        (f"Q3：{q3[0]}", q3[1]),
    ]
    return qa, used


# 骨架标签去模板化：正文里不再出现「【场景开头】」「【第一幕】」这种分镜名。
# 它们是写稿时的标记，不该给读者看（任务书 §7）。h2 数量保持不变，只换文字。
# 2026-12-04：替换词也进句式池，避免 17/28 篇都是「今天碰上的这件新鲜事」。
_HEAD_MAP = (
    (r"^【场景开头】$", "今天碰上的这件新鲜事"),
    (r"^【场景开头[：:](.+?)】$", r"\1"),
    (r"^【第[一二三四五六七八九十]+幕】$", "接着说"),
    (r"^【第[一二三四五六七八九十]+幕[：:](.+?)】$", r"\1"),
    (r"^【尾声】$", "阿凤姐最后说两句"),
    (r"^【尾声[：:](.+?)】$", r"\1"),
    (r"^【(.+?)】$", r"\1"),
)

# 分镜名 → 句式池 key（按文章种子取变体）
_HEAD_VARIETY = {
    "【场景开头】": "scene_head",
    "【尾声】": "ending_head",
}


def pretty_head(head, seed=0, avoid=None):
    """把分镜标记换成给读者看的小标题（h2 数量不变，article_qc 的 MIN_H2 不受影响）

    seed>0 且命中「场景开头/尾声」时从句式池取变体，避免全站同名。
    avoid 传入最近文章已用过的小标题集合，vary 会自动轮换避开。
    """
    h = head.strip()
    if AV and seed:
        for marker, key in _HEAD_VARIETY.items():
            if h == marker:
                return AV.vary(key, seed, avoid=avoid)
    for pat, rep in _HEAD_MAP:
        if re.match(pat, h):
            h = re.sub(pat, rep, h).strip()
            break
    return h or "接着聊"


_TBL_TH = "background:#f7f2e8;padding:10px 12px;border:1px solid #e2d9cb;text-align:left;font-weight:600"
_TBL_TD = "padding:9px 12px;border:1px solid #e2d9cb;vertical-align:top"


def _esc(t):
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _em(text):
    """单元格文本：转义 + **粗体** -> <strong>（2026-12-07：原先整段 replace 把粗体直接吞掉）"""
    return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", _esc(text))


def _tbl_cells(line):
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def _is_tbl_sep(line):
    s = line.strip()
    return bool(s) and "-" in s and set(s) <= set("|-: ")


def render_paras(paras):
    """段落渲染：识别 markdown 表格块渲染成 <table>，其余按段落输出。

    2026-12-07 修：手稿里的表格（做法表/品類碼表/茶號资料表）原先被逐行包成
    <p>| 溫度 | 一百二十度…|</p>，页面上是一堆竖线。表格行必须以 | 开头连块消费。
    """
    out = []
    i, n = 0, len(paras)
    while i < n:
        line = paras[i]
        if line.strip().startswith("|"):
            block = []
            while i < n and paras[i].strip().startswith("|"):
                block.append(paras[i])
                i += 1
            rows = [[c for c in _tbl_cells(b)] for b in block if not _is_tbl_sep(b)]
            rows = [r for r in rows if any(c for c in r)]
            if not rows:
                continue
            width = max(len(r) for r in rows)
            rows = [r + [""] * (width - len(r)) for r in rows]
            out.append('<div class="kb-table-wrap" style="overflow-x:auto;margin:20px 0">')
            out.append('<table class="kb-table" style="width:100%;border-collapse:collapse;'
                       'background:#fffdf8;border:1px solid #e2d9cb;font-size:.95em">')
            out.append("<thead><tr>" + "".join(
                f'<th style="{_TBL_TH}">{_em(c)}</th>' for c in rows[0]) + "</tr></thead>")
            if len(rows) > 1:
                out.append("<tbody>")
                for r in rows[1:]:
                    out.append("<tr>" + "".join(
                        f'<td style="{_TBL_TD}">{_em(c)}</td>' for c in r) + "</tr>")
                out.append("</tbody>")
            out.append("</table></div>")
        else:
            out.append(f"<p>{line.replace('**', '')}</p>")
            i += 1
    return out


def build_body(lead, qa, sections, faq, tags, preview, prompts, dims, prefix):
    seed = _variety_seed(lead or "")
    avoid_heads = set(AT.recent_heads()) if AT else set()
    out = [f'<p class="lead" style="font-size:1.06em;color:#4a7023;font-weight:600;line-height:1.95">{lead}</p>']

    # 开篇问答标题：原本固定「🌿 开篇问答」（26/28 篇重复），改句式池变体
    qa_head = AV.vary("qa_head", seed, avoid=avoid_heads) if AV else "🌿 开篇问答"
    # 约 1/4 的文章不设问答块（避免每篇都以问答开头）
    with_qa = bool(qa) and (seed % 4 != 3)
    if with_qa:
        out.append(f"<h2>{qa_head}</h2>")
        for q, a in qa:
            out.append(f"<p><strong>{q}</strong></p>")
            out.append(f"<p>{a}</p>")
    elif qa:
        # 不用问答块时，把 Q1 的答案融进正文开头，不留固定结构
        q0, a0 = qa[0]
        out.append(f"<p>{a0}</p>")

    for i, (head, paras) in enumerate(sections):
        out.append(f"<h2>{pretty_head(head, seed + i, avoid=avoid_heads)}</h2>")
        out.extend(render_paras(paras))
        _free = [x for x in prompts[1:] if x["key"] != TEAPOT_LAST_KEY]
        p_meta = _free[i] if i < len(_free) else None
        if TEAPOT_LAST_KEY and i == len(sections) - 1:
            p_meta = next((x for x in prompts if x["key"] == TEAPOT_LAST_KEY), None)
        if p_meta:
            d = dims.get(p_meta["key"]) or (869, 489)
            out.append(
                f'<figure class="scene-fig"><img src="../images/full/{prefix}-{p_meta["key"]}.webp" '
                f'alt="{p_meta["cap"]}" width="{d[0]}" height="{d[1]}" loading="lazy" decoding="async">'
                f'<figcaption>{p_meta["cap"]}</figcaption></figure>')

    if faq:
        out.append('<div class="faq-section">')
        out.append("<h4>📌 FAQ 常见问题</h4>")
        for q, a in faq:
            out.append(f'<div class="faq-item"><p class="faq-q">Q：{q}</p>'
                       f'<p class="faq-a">A：{a}</p></div>')
        out.append("</div>")

    if preview:
        out.append(f'<p style="color:#8a7f70;font-size:.94em;font-style:italic;'
                   f'border-top:1px dashed #e2d9cb;padding-top:12px">🔖 下回预告：{preview}</p>')

    # CTA 尾注标题：原本固定「📍 惠州买茶去哪？...」（30 次重复），改句式池变体
    store_head = AV.vary("store_head", seed + 2, avoid=avoid_heads) if AV else "📍 惠州买茶去哪？阿凤姐茶叶店欢迎你"
    out.append(f"<h2>{store_head}</h2>")
    out.append(
        f"<p>🏪 <strong>店铺</strong>：{STORE['name']}<br>\n"
        f"📍 <strong>地址</strong>：{STORE['addr']}<br>\n"
        f"📱 <strong>电话</strong>：{STORE['tel']}（微信同号，支持全国快递）<br>\n"
        f"⏰ <strong>营业时间</strong>：{STORE['hours']}<br>\n"
        f"🚗 <strong>停车</strong>：{STORE['park']}</p>")
    out.append(f"<p>🍵 <strong>店内主营</strong>：{STORE['main']}；"
               "<strong>批发零售均可，先来喝一杯再定</strong>。</p>")
    out.append(f'<p class="xhs-tags">{"".join(tags)}</p>')
    return "\n".join(out)


def rebuild_jsonld(html, title, desc, url, date, cover_url, kw):
    """用真正的 JSON 解析重建 LD 块。
    模板里 "image" 是数组（不是对象），正则改不动 → 曾把首页通用图 homepage-hero 带上线（交接书坑15）。"""
    def fix(m):
        try:
            d = json.loads(m.group(1))
        except Exception:
            return m.group(0)
        if not isinstance(d, dict):
            return m.group(0)
        d["headline"] = f"🍵 {title}"
        d["description"] = desc
        d["image"] = [cover_url]
        d["url"] = url
        d["datePublished"] = date
        d["dateModified"] = date
        d["keywords"] = kw.split(",")
        me = d.get("mainEntityOfPage")
        if isinstance(me, dict):
            me["@id"] = url
        return ('<script type="application/ld+json">\n'
                + json.dumps(d, ensure_ascii=False, indent=2) + '\n</script>')
    return re.sub(r'<script type="application/ld\+json">(.*?)</script>', fix, html, flags=re.S)


def build_page(meta, lead, qa, sections, faq, tags, preview, prompts, dims):
    title, slug, desc, prefix = meta["title"], meta["slug"], meta["desc"], meta["prefix"]
    url = f"{SITE}/articles/{slug}.html"
    date, zh_date = meta["date"], meta["zh_date"]
    iso_time = meta.get("iso_time", date)      # 精确到秒的 ISO 时间（JSON-LD 用）
    zh_dt = meta.get("zh_dt", zh_date)         # 精确到秒的中文时间（页面展示用）

    t = TEMPLATE.read_text(encoding="utf-8")
    # 属性值必须转义引号：标题/摘要里带 " 会截断 HTML 属性（分享卡片也会坏）
    title_esc = _html.escape(title, quote=True)
    desc_esc = _html.escape(desc, quote=True)
    t = re.sub(r"<title>[^<]*</title>", f"<title>🍵 {title_esc} | 阿凤姐的故事</title>", t, count=1)
    for pat in [r'(<meta name="description" content=")[^"]*(")',
                r'(<meta property="og:description" content=")[^"]*(")',
                r'(<meta name="twitter:description" content=")[^"]*(")']:
        t = re.sub(pat, lambda m: m.group(1) + desc_esc + m.group(2), t, count=1)
    for pat in [r'(<meta property="og:title" content=")[^"]*(")',
                r'(<meta name="twitter:title" content=")[^"]*(")']:
        t = re.sub(pat, lambda m: m.group(1) + title_esc + m.group(2), t, count=1)
    t = re.sub(r'(<meta property="og:url" content=")[^"]*(")', lambda m: m.group(1) + url + m.group(2), t, count=1)
    t = re.sub(r'(<link rel="canonical" href=")[^"]*(")', lambda m: m.group(1) + url + m.group(2), t, count=1)
    t = re.sub(r'(<meta property="article:published_time" content=")[^"]*(")',
               lambda m: m.group(1) + date + m.group(2), t, count=1)
    # og/twitter image → 本篇封面（JSON-LD 的 image 交给 rebuild_jsonld，绝不用正则塞）
    cover_url = f"{SITE}/images/full/{prefix}-cover.webp"
    t = re.sub(r'(<meta property="og:image" content=")[^"]*(")', lambda m: m.group(1) + cover_url + m.group(2), t, count=1)
    t = re.sub(r'(<meta name="twitter:image" content=")[^"]*(")', lambda m: m.group(1) + cover_url + m.group(2), t, count=1)
    # 栏目标记 meta：哨兵按它分类，不再按 slug 关键词瞎猜（见 main() 里 --category 的注释）
    _cat = meta.get("category") or ""
    if _cat:
        _cat_esc = _html.escape(_cat, quote=True)
        t = t.replace("<title>", f'<meta name="afeng-category" content="{_cat_esc}">\n<title>', 1)
    # keywords（meta 标签；JSON-LD 的 keywords 由 rebuild_jsonld 写数组）
    kw = ",".join(x.lstrip("#") for x in tags)
    if '<meta name="keywords"' in t:
        t = re.sub(r'(<meta name="keywords" content=")[^"]*(")', lambda m: m.group(1) + kw + m.group(2), t, count=1)
    else:
        t = t.replace('<meta name="description"', f'<meta name="keywords" content="{kw}">\n<meta name="description"', 1)
    # JSON-LD：只用 JSON 解析重建。绝不能用正则往里塞字符串——
    # 标题/摘要含引号或换行会把 JSON 写坏（线上 9 篇坏 JSON 全是这么来的）
    t = rebuild_jsonld(t, title, desc, url, iso_time, cover_url, kw)
    # 面包屑 / h1 / 时间
    t = re.sub(r'(<span>)[^<]*(</span>\s*</div>\s*<article>)',
               lambda m: m.group(1) + f"🍵 {_html.escape(title[:18])}" + m.group(2), t, count=1)
    t = re.sub(r"<h1>.*?</h1>", f"<h1>🍵 {_html.escape(title)}</h1>", t, count=1, flags=re.S)
    t = re.sub(r'<p class="article-meta-time">.*?</p>',
               f'<p class="article-meta-time">📅 发布于 <time datetime="{iso_time}">{zh_dt}</time>　✍️ 阿凤姐</p>',
               t, count=1, flags=re.S)
    # 标签（三处统一：头部 chips / article-tags / xhs-tags 同一套、顺序一致）
    chips = "".join(f'<a class="tag" href="../index.html#knowledge">{x}</a>' for x in tags)
    # 防御：先清掉模板里可能残留的 article-tags，保证最终只有 1 份
    t = re.sub(r'<div class="article-tags">.*?</div>\s*', '', t, flags=re.S)
    t = re.sub(r'<div class="tags">.*?</div>',
               f'<div class="tags">{chips}</div>\n<div class="article-tags">'
               + "".join(f'<span class="tag">{x}</span>' for x in tags) + "</div>",
               t, count=1, flags=re.S)
    # 封面
    cd = dims.get("cover") or (869, 489)
    t = re.sub(r'<figure class="article-hero">.*?</figure>',
               f'<figure class="article-hero"><img src="../images/full/{prefix}-cover.webp" '
               f'alt="🍵 {title}" width="{cd[0]}" height="{cd[1]}" decoding="async"></figure>',
               t, count=1, flags=re.S)
    # 正文
    body = build_body(lead, qa, sections, faq, tags, preview, prompts, dims, prefix)
    t = re.sub(r'<div class="article-body">.*?</div>\s*\n\s*<div class="cta-box">',
               lambda m: f'<div class="article-body">\n{body}\n</div>\n\n<div class="cta-box">',
               t, count=1, flags=re.S)
    # 样式补齐
    extra = (".xhs-tags{color:#4a7023;font-size:.9em;line-height:2;border-top:1px dashed #e2d9cb;"
             "padding-top:12px;margin-top:6px}"
             ".article-tags{display:flex;flex-wrap:wrap;gap:6px;margin:16px 0 8px}"
             ".article-tags .tag{background:#f2ede4;color:#6b5f4e;border-radius:14px;"
             "padding:3px 10px;font-size:.82em}")
    if ".xhs-tags{" not in t:
        t = t.replace("</style>", extra + "</style>", 1)
    # 下一篇
    prev = meta.get("prev_slug", "")
    nav = (f'<div class="article-nav"><span></span>'
           f'<a href="{prev}" style="text-align:right">上一篇：{meta.get("prev_title", "")} →</a></div>'
           if prev else '<div class="article-nav"><span></span><a href="../index.html">返回首页 →</a></div>')
    t = re.sub(r'<div class="article-nav">.*?</div>', nav, t, count=1, flags=re.S)
    return t


# ══════════════════════════════════════════════
# 5. 首页 / sitemap / 页脚
# ══════════════════════════════════════════════
def update_index(meta, tags):
    slug, title, desc, date = meta["slug"], meta["title"], meta["desc"], meta["date"]
    idx_p = REPO / "index.html"
    idx = idx_p.read_text(encoding="utf-8")
    if f'id="article-{slug}"' in idx:
        print("  ↺ 首页卡片已存在，跳过")
        return
    t_esc = _html.escape(title, quote=True)
    d_esc = _html.escape(desc, quote=True)
    card = (
        f'<article class="article-card has-thumb" id="article-{slug}" data-category="chaye" '
        f'data-url="articles/{slug}.html" itemscope itemtype="https://schema.org/Article">\n'
        f'<a class="article-thumb" href="articles/{slug}.html">'
        f'<img src="images/thumb/{slug}-hero.webp" alt="{t_esc}" width="400" height="225" '
        f'loading="lazy" decoding="async"></a>\n'
        f'<div class="card-body">\n'
        f'<h3 itemprop="headline"><a href="articles/{slug}.html">{t_esc}</a></h3>\n'
        # 卡片时间显示精确到秒（站方要求保留时分秒）；"发布于"三字包 span，
        # 手机端（≤820px）隐藏，只留 "📅 2026年11月25日 20:35:06" 以省空间。
        f'<p class="article-meta-time">📅 <span class="meta-label">发布于 </span>'
        f'<time itemprop="datePublished" datetime="{meta.get("iso_time", date)}">'
        f'{meta.get("zh_dt", meta.get("zh_date_only", date))}</time></p>\n'
        f'<meta itemprop="description" content="{d_esc}">\n'
        f'<p class="article-excerpt" itemprop="abstract">{d_esc}</p>\n'
        f'<a class="read-more" href="articles/{slug}.html">阅读全文 →</a>\n'
        f'<div class="tags">' + "".join(f'<span class="tag">{x}</span>' for x in tags) +
        f'</div>\n</div>\n</article>\n')
    marker = '<div class="article-list">\n'
    if marker not in idx:
        raise SystemExit("❌ 首页找不到 article-list 标记")
    n_before = idx.count('class="article-card')
    idx = idx.replace(marker, marker + card, 1)
    n_after = idx.count('class="article-card')
    # 守则·第五节 推送保护：卡片数必须恰好 +1，且新卡在第 1 位
    assert n_after == n_before + 1, f"❌ 首页卡片数异常：{n_before} → {n_after}（应 +1）"
    assert re.search(r'<div class="article-list">\s*<article class="article-card[^>]*id="article-'
                     + re.escape(slug), idx), "❌ 新卡片不在首页第 1 位"
    idx_p.write_text(idx, encoding="utf-8")
    print(f"  ✓ 首页首卡已插入（{n_before} → {n_after} 张，首卡正确）")


def update_sitemap(meta):
    sm_p = REPO / "sitemap.xml"
    sm = sm_p.read_text(encoding="utf-8")
    slug = meta["slug"]
    if f"{slug}.html" in sm:
        print("  ↺ sitemap 已存在，跳过")
        return
    n_before = sm.count("<loc>")
    entry = (f'  <url><loc>{SITE}/articles/{slug}.html</loc>'
             f'<lastmod>{meta["date"]}</lastmod><changefreq>monthly</changefreq>'
             f'<priority>0.8</priority></url>\n')
    sm = sm.replace("</urlset>", entry + "</urlset>")
    n_after = sm.count("<loc>")
    # 守则·第五节：sitemap 必须恰好 +1 条
    assert n_after == n_before + 1, f"❌ sitemap 条数异常：{n_before} → {n_after}（应 +1）"
    sm_p.write_text(sm, encoding="utf-8")
    print(f"  ✓ sitemap 已追加（{n_before} → {n_after} 条）")


def update_footer(meta):
    """页脚同步：只同步首页/产品页/最新 3 篇文章。

    2026-11-20 改：以前每篇都写"上次更新"时间戳 +"共 N 篇"，导致**每次发文重写 101 个存档页**，
    一次发布要推 117 个文件；走 API 推送时每文件 ~9.5 秒握手，一篇要 3-4 分钟。
    存档页的时间戳对读者没意义，改只同步"看得见最新"的那几页，推送量降到 ~12 个文件。
    """
    arts = sorted(glob.glob(str(REPO / "articles" / "*.html")), reverse=True)[:3]
    n = len(glob.glob(str(REPO / "articles" / "*.html")))
    cnt = str(n)
    changed = 0
    targets = (arts
               + glob.glob(str(REPO / "products" / "*.html"))
               + [str(REPO / "index.html"), str(REPO / "video.html")])
    for p in targets:
        fp = Path(p)
        s = fp.read_text(encoding="utf-8")
        o = s
        s = re.sub(r'(🔄 上次更新：[^<]*<time datetime=")[^"]*(">)[^<]*(</time>)',
                   lambda m: m.group(1) + meta["new_dt"] + m.group(2) + meta["zh_date"] + m.group(3), s)
        s = re.sub(r'(共 <span id="article-count">)\d+(</span>)',
                   lambda m: m.group(1) + cnt + m.group(2), s)
        if s != o:
            fp.write_text(s, encoding="utf-8")
            changed += 1
    print(f"  ✓ 页脚同步 {changed} 个页面 → {meta['new_dt'][:16]} / 共{cnt}篇")


# ══════════════════════════════════════════════
# 6. git
# ══════════════════════════════════════════════
def run_git(args, check=True):
    r = subprocess.run(["git"] + args, cwd=str(REPO), capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    out = (r.stdout + r.stderr).strip()
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} 失败:\n{out}")
    return out


def commit_push(meta, pushed=True):
    slug = meta["slug"]
    # --no-push = 纯校验模式：不 add、不 commit、不 push（自检用，跑完删文件即可，不留任何历史）
    if not pushed:
        print("  ⏸ --no-push：跳过 git add / commit / push（纯校验模式）")
        return "no-commit"
    files = [f"articles/{slug}.html", "index.html", "sitemap.xml"]
    files += [x for x in glob.glob(str(REPO / "images" / "full" / f"{meta['prefix']}-*.webp"))]
    files += [x for x in glob.glob(str(REPO / "images" / "thumb" / f"{slug}-hero.webp"))]
    # 页脚同步改过的页面（规范书 §4 步骤7）：漏提交 → 线上页脚停在旧日期/旧篇数
    # 2026-11-24 改：只提交 update_footer 真正改过的那几页（最新 3 篇 + 产品页 + 首页/视频页）。
    #   原来这里 glob 了 articles/*.html 全量，结果 --no-push 试跑留下的临时页会被下一次发布
    #   一并提交上线，11-24 普洱专栏就因此多出一个重复页（已改跳转处理）。
    files += sorted(glob.glob(str(REPO / "articles" / "*.html")), reverse=True)[:3]
    files += glob.glob(str(REPO / "products" / "*.html"))
    files += [str(REPO / "video.html")]
    rel = [os.path.relpath(f, str(REPO)).replace("\\", "/") for f in files]
    run_git(["add", "--"] + rel)
    r = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=str(REPO))
    if r.returncode == 0:
        print("  ↺ 无变更可提交")
        return None
    msg = f"发布《{meta['title']}》：新增文章页+7图+首页首卡+sitemap+页脚同步"
    run_git(["commit", "-m", msg])
    head = run_git(["log", "--oneline", "-1"])
    print(f"  ✓ commit: {head}")
    if not pushed:
        print("  ⏸ 未推送（--no-push）")
        return head

    # ① 先探路：git ls-remote 与 push 走同一条 TLS/打包通道
    #    2026-11-20 实测：github.com 首页能开（2.6s），但真推 pack 会无限挂住（实测 >7 分钟）
    #    所以先用 20 秒探路，探不通就直接走 API，别浪费 2 分钟等死
    reachable = False
    try:
        p0 = subprocess.run(["git", "ls-remote", "origin", "main"], cwd=str(REPO),
                            capture_output=True, text=True, timeout=20)
        reachable = p0.returncode == 0 and "refs/heads/main" in p0.stdout
        print(f"  {'✓' if reachable else '✗'} git 通道探测（ls-remote）{'通' if reachable else '不通'}")
    except subprocess.TimeoutExpired:
        print("  ✗ git 通道探测：超时 20 秒（走 API）")

    if reachable:
        try:
            t0 = time.time()
            p = subprocess.run(["git", "push", "origin", "main"], cwd=str(REPO),
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=120)
            ok = p.returncode == 0 or "up-to-date" in (p.stdout + p.stderr)
            print(f"  {'✓' if ok else '✗'} git push（{time.time() - t0:.0f}s）: "
                  f"{(p.stdout + p.stderr).strip()[:160]}")
            if ok:
                return head
        except subprocess.TimeoutExpired:
            print("  ✗ git push: 超时 120 秒（pack 传输被挂住）")

    # ② GitHub API：每请求独立连接（~9.5s 握手），稳但慢，是这台机器的常规路径
    try:
        from git_push_api import push_via_api
        print("  ↳ 使用 GitHub API 推送…")
        sha = push_via_api(REPO)
        if sha:
            return head
    except Exception as e:
        print(f"  ⚠ API 推送不可用: {type(e).__name__}: {str(e)[:160]}")

    raise RuntimeError("push 失败（git push 与 API 均不可用，本地 commit 已保留，可稍后重试）")


def verify_online(meta, wait=45, need_q1=True):
    import urllib.parse as _up
    url = f"{SITE}/articles/{_up.quote(meta['slug'])}.html"
    print(f"  等待部署 {wait}s …")
    time.sleep(wait)
    for att in range(8):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                html = r.read().decode("utf-8", "ignore")
            checks = {
                "标题": f"<h1>🍵 {_html.escape(meta['title'])}</h1>" in html,
                "lead导语": 'class="lead"' in html,
                # 约 1/4 文章（seed%4==3）设计上不设问答块，此时不该检查 Q1
                **({"开篇Q1": "Q1：" in html} if need_q1 else {}),
                "Q2本地转化": STORE["addr"] in html and STORE["tel"] in html,
                "GEO板块": "惠州买茶去哪" in html,
                "话题标签": "xhs-tags" in html,
                "article-tags": 'class="article-tags"' in html,
                "场景图": html.count("scene-fig") >= 4,
                "og:image本篇": f"{meta['prefix']}-cover.webp" in html,
            }
            bad = [k for k, v in checks.items() if not v]
            print("   " + "  ".join(f"{'✓' if v else '✗'}{k}" for k, v in checks.items()))
            if not bad:
                print(f"  ✅ 线上验证通过: {url}")
                return True
        except Exception as e:
            print(f"   重试 {att+1}: {e}")
        time.sleep(20)
    print("  ⚠ 线上验证未全绿（可能仍在部署）")
    return False


# ══════════════════════════════════════════════
# main
# ══════════════════════════════════════════════
def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    draft = Path(sys.argv[1])
    flags = set(sys.argv[2:])
    dry = "--dry-run" in flags
    skip_img = "--skip-images" in flags
    no_push = "--no-push" in flags
    # 栏目标记（2026-12-24）：故事篇/紫砂点评/普洱点评。写进文章页 <meta name="afeng-category">，
    # 供哨兵 afeng_sentinel.py 准确判断「今天某栏目已发」——此前哨兵按 slug 关键词猜，
    # 而 slug 是标题不含“紫砂/普洱”，一律误判成故事篇 → 紫砂/普洱天天判缺 → 每小时重造一篇
    # （12-23 紫砂被补发 4 篇、12-24 又补 1 篇）。writer 不传就空串，不影响老流程。
    category = ""
    for _i, _a in enumerate(sys.argv):
        if _a == "--category" and _i + 1 < len(sys.argv):
            category = sys.argv[_i + 1].strip()

    if not draft.exists():
        raise SystemExit(f"❌ 草稿不存在: {draft}")

    now = datetime.now()
    date = now.strftime("%Y-%m-%d")
    date_compact = now.strftime("%Y%m%d")
    hm = now.strftime("%H:%M")
    # 发布时间精确到秒（2026-11-17 站方要求）：JSON-LD 用带时区的 ISO，页面展示带秒
    dt_iso = now.strftime("%Y-%m-%dT%H:%M:%S+08:00")
    zh_dt = now.strftime("%Y年%m月%d日 %H:%M:%S")

    print(f"\n{'='*66}\n发布: {draft.name}\n{'='*66}")

    # 1 scrub
    raw = scrub(draft.read_text(encoding="utf-8"))
    assert_clean(raw, "草稿")
    print("✓ [1/9] scrub 隐私清洗通过（真名/QQ/旧域名）")
    raw = normalize_draft_text(raw)      # 容错：把写歪的格式（**第一幕·xxx**、缺场景开头等）标准化

    # 2 parse
    title, lead, sections, faq, tags, preview = parse_draft(raw)
    if not title:
        raise SystemExit("❌ 未找到标题")
    # 站方规定（2026-11-17）：本站是茶叶站，陈皮题材一律不上线（双保险，选稿器已过滤）
    _BAN = ("陈皮", "新会", "柑普", "小青柑", "柑皮")
    _hit = [k for k in _BAN if k in title]
    if _hit:
        raise SystemExit(f"❌ 站方规定：本站只发茶叶题材，陈皮一律不上线（标题命中：{'/'.join(_hit)}）")
    if not lead:
        lead = synth_lead(title, sections, faq)
        print(f"      ⓘ 草稿无「📌 开篇回答」，已自动合成导语（{len(lead)}字）")
    if len(sections) < 3:
        raise SystemExit(f"❌ 章节过少（{len(sections)}），至少 3 幕")
    tagged = list(tags)
    for t in CASE_TAGS:
        if t not in tagged:
            tagged.append(t)
    tagged = tagged[:10]   # 规范书 §2.2：6–10 个，三处同一套
    print(f"✓ [2/9] 解析: {len(sections)} 幕 / {len(faq)} FAQ / {len(tagged)} 标签")
    for h, ps in sections:
        print(f"      {h}  ({len(ps)}段)")

    # 每日固定栏目「今日一壶」：紫砂壶知识 + 当日真实新闻点评（出错不影响发文）
    if "--no-teapot" not in flags:
        try:
            import teapot_daily as TP
            tp_head, tp_paras = TP.get_section()
            if tp_paras:
                sections.append((tp_head, tp_paras))
                print(f"✓ [2.5/9] 今日一壶栏目已加入：{tp_head}")
        except Exception as e:
            print(f"⚠ 今日一壶栏目跳过（不影响发文）：{type(e).__name__}: {e}")

    slug = make_slug(title, date_compact)
    prefix = f"a{date_compact}{hashlib.md5(title.encode()).hexdigest()[:6]}"
    desc = make_desc(lead)
    assert_clean(slug, "slug")
    qa, faq_used = build_qa(faq, title, lead, sections)
    faq_rest = [f for f in faq if f[0] not in faq_used]

    # 上一篇
    prev_slug, prev_title = "", ""
    try:
        sm = (REPO / "sitemap.xml").read_text(encoding="utf-8")
        arts = re.findall(r"<loc>https://feng-tea\.com/articles/([^<]+)</loc>", sm)
        if arts:
            prev_slug = arts[0] if not arts[0].startswith(date_compact) else (arts[1] if len(arts) > 1 else "")
            pf = REPO / "articles" / prev_slug
            if pf.exists():
                m = re.search(r"<h1>🍵\s*(.*?)</h1>", pf.read_text(encoding="utf-8"), re.S)
                prev_title = m.group(1).strip() if m else prev_slug
    except Exception:
        pass

    meta = {
        "title": title, "slug": slug, "prefix": prefix, "desc": desc,
        "date": date, "zh_date": zh_dt,
        "zh_date_only": now.strftime("%Y年%m月%d日"),
        "category": category,
        "iso_time": dt_iso, "zh_dt": zh_dt,
        "new_dt": dt_iso,
        "prev_slug": prev_slug, "prev_title": prev_title,
    }
    print(f"      slug   = {slug}")
    print(f"      prefix = {prefix}")

    # 3 images
    if skip_img:
        prompts = build_prompts(title, sections)
        dims = {p["key"]: (869, 489) for p in prompts}
        audit_log = []
        print("⏭ [3/9] 跳过生图（--skip-images）")
    elif dry:
        prompts = build_prompts(title, sections)
        dims = {p["key"]: (869, 489) for p in prompts}
        audit_log = []
        print("⏭ [3/9] DRY-RUN 跳过生图，仅预览提示词:")
        for p in prompts:
            print(f"      {p['key']:6s} {p['desc']}")
    else:
        print("[3/9] 生成 7 张配图（免费 Kolors）…")
        prompts, dims, audit_log = make_images(prefix, title, sections, slug)
        print(f"✓ [3/9] 配图完成")

    # 4 page
    page = build_page(meta, lead, qa, sections, faq_rest, tagged, preview, prompts, dims)
    assert_clean(page, "文章页")
    # 2026-12-05 修：build_body 设计上约 1/4 的文章（seed%4==3）故意不设问答块，
    # 此时 Q1 的答案直接融进正文开头，正文不会出现 "Q1：" 字样。
    # 原来这条断言一刀切要求 Q1 存在，会把这类稿子误判成「模块缺失」而拒发
    # （12-05 普洱点评正是这样在 8 张图全部生成后被拦掉）。断言必须跟上设计。
    _need_q1 = bool(qa) and (_variety_seed(lead or "") % 4 != 3)
    _miss = []
    if 'class="lead"' not in page:
        _miss.append("lead导语")
    if _need_q1 and "Q1：" not in page:
        _miss.append("开篇Q1")
    if "惠州买茶去哪" not in page:
        _miss.append("店铺/GEO关键词")
    assert not _miss, f"模块缺失：{_miss}"
    assert page.count("scene-fig") >= 3, "场景图不足"
    assert 'class="article-tags"' in page, "article-tags 缺失"
    assert page.count('class="article-tags"') == 1, \
        f"article-tags 重复 {page.count('class=\"article-tags\"')} 份（应恰好 1 份）"
    assert page.count('class="tags"') == 1, "头部 tags chips 重复"
    assert f"{prefix}-cover.webp" in page, "封面未引用"
    assert page.count(f"{prefix}-cover.webp") >= 3, \
        "分享图三处（og:image / twitter:image / JSON-LD image）未全部指向本篇封面"
    # ---- 去模板化硬闸（2026-11-27 新增，站方逐条点名的问题）----
    _plain = re.sub(r"<[^>]+>", "", page)
    _shop_n = page.count("📍 惠州买茶去哪")
    # 2026-12-05 修：store_head 已接入句式池（AV.vary），标题文字会轮换，
    # 硬匹配「📍 惠州买茶去哪」在换到别的说法时会得 0 而误杀。
    # 真正要守的是「不重复堆砌 + 文末店铺信息齐全」。
    assert _shop_n <= 1, f"店铺板块重复 {_shop_n} 处（应至多 1 处，只在文末出现）"
    assert STORE["addr"] in page and STORE["tel"] in page, "文末店铺信息（地址/电话）缺失"
    assert "到底怎么喝才对" not in page, \
        "Q1 仍在拼接标题（「…到底怎么喝才对？」），必须改为按新闻主题提问"
    _skeleton = [w for w in ("【场景开头】", "【第一幕】", "【第二幕】", "【第三幕】",
                            "【尾声】", "阿凤姐怎么看", "一句话点评") if w in _plain]
    assert not _skeleton, f"正文残留模板骨架标记：{_skeleton}"
    print(f"✓ [4/9] 文章页生成: 场景图{page.count('scene-fig')} 标签{len(tagged)} 正文{len(page)}B")

    # ---- 发布前完整性硬校验（2026-11-26 新增）----
    # 背景：11-22/11-24/11-25 三篇紫砂点评残缺发布（587-887字/3-4节/1图/死图），
    #       原有 assert 只查标签存在，不查内容完整。此处硬闸：不过即拒发。
    from article_qc import check_article_html
    qc_issues = check_article_html(
        page,
        imgs_dir=REPO / "images" / "full",
        skip_images=(skip_img or dry),
    )
    if qc_issues:
        raise SystemExit(
            "❌ 文章完整性校验未通过，拒绝发布（仓库与线上均未改动）：\n  - "
            + "\n  - ".join(qc_issues)
            + "\n  如确为短篇（骨架A 1200-2000字），请人工确认后补充内容再发。"
        )
    print("✓ [4.5/9] 完整性校验通过（正文长度/章节数/图片存在性/标题清洁/导航/tags）")

    art = REPO / "articles" / f"{slug}.html"
    if dry:
        out = REPO / f"_preview_{slug[:20]}.html"
        out.write_text(page, encoding="utf-8")
        print(f"      DRY-RUN 预览 → {out.name}")
        print(f"\n✅ DRY-RUN 完成，未修改仓库。预览: {out}")
        return
    art.write_text(page, encoding="utf-8")
    print(f"      → articles/{slug}.html")

    # 5-7
    update_index(meta, tagged)
    update_sitemap(meta)
    update_footer(meta)
    print("✓ [5-7/9] 首页 / sitemap / 页脚 完成")

    # 8
    commit_push(meta, pushed=not no_push)

    # 9
    if not no_push:
        verify_online(meta, need_q1=bool(qa) and (_variety_seed(lead or "") % 4 != 3))

    # 标记已发布（供选稿器 next_draft.py 跳过）
    try:
        sys.path.insert(0, str(REPO))
        import next_draft as _nd
        st = _nd.load_state()
        st[draft.name] = {
            "marked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "title": title,
            "slug": slug,
        }
        _nd.save_state(st)
        print(f"✅ 已标记发布: {draft.name}（累计 {len(st)} 篇）")
    except Exception as e:
        print(f"⚠ 标记失败: {e}")

    # 栏目发布登记（2026-12-24）：哨兵 afeng_sentinel.py 按它判断
    # 「今天某栏目已经发过」，不再按 slug 关键词猜分类去重复补发
    if category in ("故事篇", "紫砂点评", "普洱点评"):
        try:
            reg_p = REPO / "cache" / "sentinel" / "published.json"
            reg_p.parent.mkdir(parents=True, exist_ok=True)
            reg = {}
            try:
                reg = json.loads(reg_p.read_text(encoding="utf-8"))
            except Exception:
                reg = {}
            day = reg.setdefault(date_compact, {})
            if category not in day:
                day[category] = []
            if slug not in day[category]:
                day[category].append(slug)
            reg_p.write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception as e:
            print(f"⚠ 栏目登记失败（不影响发布）: {e}")

    warn_txt = ("7 张全部通过（无正脸 / 无汉字）" if not audit_log
                else "; ".join(f"{k}:{'/'.join(v)}" for k, v in audit_log))
    print(f"\n{'='*66}")
    print(f"✅ 完成: {SITE}/articles/{slug}.html")
    print(f"✅ 标签（三处一致）{len(tagged)} 个: {' '.join(tagged)}")
    print(f"⚠ 图片合规: {warn_txt}")
    print("🖼 配图地址（供目视抽查有无汉字/水印）:")
    for p in prompts:
        print(f"   {SITE}/images/full/{prefix}-{p['key']}.webp")
    print(f"{'='*66}\n")


if __name__ == "__main__":
    main()
