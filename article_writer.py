# -*- coding: utf-8 -*-
"""LLM 写作引擎（2026-12-04）：三个日更栏目共用，彻底替代「固定语料填空」。

背景：原 puer_article.py / teapot_article.py 用固定语料池 + 固定小节句式拼稿，
      故事篇素材库 511 篇也是同一个「场景开头→四幕→尾声→FAQ」模板批量产出，
      导致标题、结构每天雷同（见 anti_template.py 顶部统计）。

本引擎的做法：
    素材（当天真新闻 / 有研究价值的素材）→ LLM 写稿 → anti_template.check() 硬闸
    → 不过就把失败原因塞回 prompt 重写，最多 MAX_TRY 次；仍不过就拒发（绝不发模板稿）。

输出字段与 publish_new.py 的 parse_draft 完全对齐：
    title / desc / lead / sections[(head,[paras])] / faq[(q,a)] / tags / preview

省钱：只用 deepseek-chat，temperature 1.0，单次约 2k tokens（几分钱）。
"""
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

import anti_template as AT

ROOT = Path(__file__).parent
ENV = Path(r"C:\Users\Administrator\AppData\Local\hermes\.env")
BASE = "https://api.deepseek.com/v1/chat/completions"
MODEL = "deepseek-chat"
MAX_TRY = 3
TIMEOUT = 200

# 三个栏目各自的人设与写法。素材不同、写法不同，避免三个栏目互相也像。
SPECS = {
    "puer": {
        "label": "普洱茶点评",
        "who": "第一人称「我」＝阿凤姐，惠州东平开茶叶店多年，普洱是店里常备的品类之一",
        "angle": "针对这条普洱新闻，说出我作为卖茶人的真实判断，"
                 "并自然带出 2 个跟这条新闻强相关的普洱知识点（生熟、仓储、年份、冲泡、产区、白霜等，按新闻内容选）",
        "entities": "普洱、云南、勐海、古树、生茶、熟茶、仓储、茶饼",
        "extra": "可以提一句店里的真实场景（客人问价、试茶、存茶），但不许编造客户姓名、金额、订单数量。",
    },
    "teapot": {
        "label": "紫砂点评",
        "who": "第一人称「我」＝阿凤姐，卖茶也卖壶，主张「壶是拿来泡茶的，不是拿来供的」",
        "angle": "针对这条紫砂新闻说人话：它对买壶的人意味着什么、有什么坑、"
                 "怎么用手上的方法分辨；再带出 2 个跟新闻强相关的紫砂知识点",
        "entities": "紫砂、宜兴、泥料、朱泥、紫泥、段泥、全手工、半手工、开壶、养壶",
        "extra": "讲壶时不许杜撰大师评价、不许给壶估价、不许说升值。",
    },
    "story": {
        "label": "阿凤姐故事",
        "who": "第三人称写阿凤姐（惠州东平凤凰茶业老板娘），像老友串门聊天，有画面感",
        "angle": "把素材里的事，落到一个具体的店里场景：谁来了、泡了什么、聊到哪句、"
                 "阿凤姐怎么回应。中间自然带出单丛/工夫茶的知识，不做教科书",
        "entities": "凤凰单丛、蜜兰香、鸭屎香、工夫茶、惠州、东平、茶农、焙火",
        "extra": "可以有批发客户场景（酒楼、茶馆、奶茶店、礼盒商），但不写具体金额与订单数量；"
                 "可以带一点「老茶人传承与现代生意交织」的时间感。结尾留钩子。",
    },
}

BASE_RULES = """写作铁律（任何一条违反即作废，必须重写）：
1. 绝不套模板。禁止出现这些固定句式或小标题：
   「今天碰上的这件新鲜事」「阿凤姐的看法」「阿凤姐怎么看」「阿凤姐最后说两句」
   「顺带说清」「另一个常被问的」「买X该记住的四件事」「记住这三件半事」「开篇问答」
   「这条新闻」「今天的这条新闻」「引茶」「泡茶」「品茶」「点题」「接着聊」。
2. 标题是一句人话，15–26 字，读完就知道这篇讲哪件具体事、阿凤姐什么态度。
   禁止固定前缀（如「阿凤姐点评XX新闻：」）；禁止直接截断新闻原标题；
   禁止竖线、书名号、方括号、emoji、纯数字开头；不要在标题里塞日期。
3. 小标题必须由这条素材里的**具体名词**长出来，每篇不同。至少 3 个小标题出现素材里的实体词。
   不要空泛的「新闻事实」「我的看法」「总结一下」。
4. 像人在茶桌边讲话：有具体场景、有明确判断、有一句能被记住的话。
   不要「首先/其次/最后/综上所述」，不要教科书罗列，不要营销腔，不要 AI 腔排比。
5. 事实只能来自给定素材，绝不编数字、行情、政策、人名、机构。素材没提的一律不写；
   需要举店里例子时只写日常场景，不写无法核实的交易细节。
6. 正文 750–1100 字（不含 FAQ 与标签）。
7. 只输出 JSON，不要代码块围栏、不要任何解释。"""


def _load_keys():
    keys = []
    if not ENV.exists():
        return keys
    for line in ENV.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if s.startswith("DEEPSEEK_API_KEY") and "=" in s:
            v = s.split("=", 1)[1].strip().strip('"').strip("'")
            if v and v not in keys:
                keys.append(v)
    return keys


def _chat(sys_prompt, usr_prompt, key):
    req = urllib.request.Request(
        BASE,
        data=json.dumps({
            "model": MODEL,
            "messages": [{"role": "system", "content": sys_prompt},
                         {"role": "user", "content": usr_prompt}],
            "temperature": 1.0,
            "max_tokens": 4200,
        }, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        raw = json.loads(r.read().decode("utf-8"))
    return raw["choices"][0]["message"]["content"], raw.get("usage", {})


def _extract_json(txt):
    txt = txt.strip()
    txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.S)
    m = re.search(r"\{.*\}", txt, re.S)
    if not m:
        raise ValueError("返回里没有 JSON 对象")
    return json.loads(m.group(0))


def _normalize(d):
    """把模型输出规整成发布层要的结构；字段缺失就抛错，不静默补默认值。"""
    secs = []
    for s in d.get("sections") or []:
        head = str(s.get("head", "")).strip()
        paras = [re.sub(r"\s+", " ", str(p)).strip() for p in (s.get("paras") or [])]
        paras = [p for p in paras if p]
        if head and paras:
            secs.append((head, paras))
    faq = [(str(x.get("q", "")).strip(), str(x.get("a", "")).strip())
           for x in (d.get("faq") or []) if str(x.get("q", "")).strip()]
    tags = [t.strip() for t in (d.get("tags") or []) if str(t).strip()]
    out = {
        "title": str(d.get("title", "")).strip(),
        "desc": str(d.get("desc", "")).strip()[:120],
        "lead": str(d.get("lead", "")).strip(),
        "sections": secs,
        "faq": faq[:4],
        "tags": tags[:10],
        "preview": str(d.get("hook") or d.get("preview") or "").strip()[:80],
    }
    if len(out["sections"]) < 5:
        raise ValueError(f"小节只有 {len(out['sections'])} 个，至少 5 个")
    if len(out["faq"]) < 3:
        raise ValueError("FAQ 少于 3 组")
    if len(out["tags"]) < 8:
        raise ValueError("标签少于 8 个")
    if not out["lead"] or len(out["lead"]) < 60:
        raise ValueError("开篇过短")
    body_len = len(out["lead"]) + sum(len(p) for _, ps in secs for p in ps)
    if not (650 <= body_len <= 1600):
        raise ValueError(f"正文 {body_len} 字，超出 650–1600 区间")
    out["body_len"] = body_len
    return out


def _prompts(kind, material, retry_reasons=None):
    spec = SPECS[kind]
    sys_p = f"你是{spec['who']}的写作搭档，替她给老茶客写公众号式小文。\n{BASE_RULES}"
    used_t = AT.recent_titles(10)
    used_h = sorted(AT.recent_heads(10))[:24]
    usr = [
        f"栏目：{spec['label']}",
        f"写法：{spec['angle']}",
        f"额外要求：{spec['extra']}",
        "",
        "【今天的素材 · 唯一事实来源】",
        material.strip(),
        "",
        "【已上线文章的标题 · 不得重复、不得同句式】",
        *[f"- {t}" for t in used_t],
        "",
        "【已上线文章的小标题 · 避开，不得复用】",
        *[f"- {x}" for x in used_h],
        "",
    ]
    if retry_reasons:
        usr += ["【上一稿被退稿的原因 · 这次必须全部改掉】",
                *[f"- {x}" for x in retry_reasons], ""]
    usr.append(
        '输出 JSON：{"title":"标题","desc":"一句话摘要60字内","lead":"开篇一段100-160字",'
        '"sections":[{"head":"小标题","paras":["段落","段落"]}],'
        '"faq":[{"q":"问题","a":"回答"}],"tags":["#标签"],"hook":"结尾钩子一句话"}'
        "；sections 5–7 个（每节 2 段）、faq 3 组、tags 8–10 个（必含 #惠州茶叶店 #惠州买茶去哪）。")
    return sys_p, "\n".join(usr)


def write(kind, material, log=None):
    """写一篇。成功返回 dict；失败返回 None（并在 log 里写明原因）。
    kind: puer / teapot / story；material: 素材文本（新闻原文摘录或素材 md 内容）。"""
    def _log(s):
        if log:
            log(s)
        else:
            print(s, file=sys.stderr)

    if kind not in SPECS:
        _log(f"未知栏目 {kind}")
        return None
    keys = _load_keys()
    if not keys:
        _log("没有找到 DEEPSEEK_API_KEY，无法调用写作引擎")
        return None

    reasons = None
    last = ""
    for attempt in range(1, MAX_TRY + 1):
        sys_p, usr_p = _prompts(kind, material, reasons)
        try:
            txt, usage = _chat(sys_p, usr_p, keys[(attempt - 1) % len(keys)])
        except Exception as e:
            last = f"调用失败 {type(e).__name__}: {e}"
            _log(f"  第 {attempt} 次{last}")
            reasons = ["这次接口没成功，请重新按素材写一篇"]
            continue
        try:
            art = _normalize(_extract_json(txt))
        except Exception as e:
            last = f"结构不合格：{e}"
            _log(f"  第 {attempt} 次{last}")
            reasons = [str(e)]
            continue
        ok, why = AT.check(art["title"], [h for h, _ in art["sections"]])
        if ok:
            art["usage"] = usage
            _log(f"  ✅ 第 {attempt} 次通过：{art['title']}（{art['body_len']}字，"
                 f"{usage.get('total_tokens', '?')} tokens）")
            return art
        last = "；".join(why)
        _log(f"  第 {attempt} 次被反模板闸退稿：{last}")
        reasons = why
    _log(f"  ❌ {MAX_TRY} 次都没过反模板闸，本栏目这次拒发（不发模板稿）。最后原因：{last}")
    return None


def to_markdown(art, source_line=""):
    """转成与旧流程一致的草稿 md（# 标题 + ## 小节 + FAQ + 标签）。"""
    L = [f"# {art['title']}", "", art["lead"], ""]
    if source_line:
        L += [source_line, ""]
    for h, ps in art["sections"]:
        L += [f"## {h}", ""] + ps + [""]
    L += ["## FAQ", ""]
    for q, a in art["faq"]:
        L += [f"**Q：{q}**", f"A：{a}", ""]
    L += ["## 标签", "".join(art["tags"]), ""]
    if art.get("preview"):
        L += [art["preview"], ""]
    return "\n".join(L)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    MAT = ("日期：2026-12-04\n"
           "标题：云南普洱市发布古茶树保护条例实施细则，明确树龄百年以上实行挂牌保护\n"
           "正文摘录：普洱市林业和草原局 12 月 4 日发布《古茶树保护条例实施细则》，"
           "对树龄一百年以上古茶树实行挂牌保护，禁止擅自采伐、移植；"
           "对过度采摘、台刈等行为设定了处罚标准。细则自发布之日起施行。")
    a = write("puer", MAT)
    if a:
        print("\n标题：", a["title"])
        for h, _ in a["sections"]:
            print("  ·", h)
        print("正文", a["body_len"], "字")
    else:
        print("FAILED")
