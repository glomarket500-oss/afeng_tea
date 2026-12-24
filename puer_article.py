# -*- coding: utf-8 -*-
"""普洱茶专栏：每晚 20:30 独立成篇 —— 阿凤姐点评普洱茶新闻

素材来源（按优先级，2026-12-04 站方定）：
  ① 当天发布的真实普洱新闻
  ② 当天没有 → 回看 7 天内的真实新闻，但**同一件事不许写第二遍**
     （已用新闻指纹记在 cache/puer_used_news.json，按 url 去重）
  ③ 都没有 → 当天不发，绝不编新闻凑数（退出码 3）

写稿方式（2026-12-04 改）：
  正文交给 article_writer.py（LLM 依当天素材写），再用 anti_template.py 硬闸校验；
  命中模板句式就重写，重写 3 次不过就**拒发**（退出码 4）。
  旧版「固定语料池 + 💬阿凤姐的看法 / 🔍顺带说清 / ✅买普洱该记住的四件事」已废弃。

分工：
  · 04:40 紫砂壶点评（teapot_article.py）
  · 04:10 「今日一壶」预生成（给 07:40 主文加一节）
  · 07:40 凤凰单丛主栏目（afeng_daily_publish.py）
  · 本脚本 —— 普洱茶点评，20:30 发

配图：全 AI 生图（AFENG_NO_REAL=1 + AFENG_PHOTO_SRC=puer_scene），
      主体是茶饼/茶汤/器物，人物只作侧影/背影/手部，不露正脸、画面无文字。

用法：
  python puer_article.py --dry      只生成草稿
  python puer_article.py --no-push  生成 + 建页校验，不推送
  python puer_article.py            生成并正式发布
"""
import json
import re
import subprocess
import sys
import time
import hashlib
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
STATE = Path(r"C:\afeng_tea\.puer_article_state.json")

# (标题, 知识点, 阿凤姐的口头禅/落点)
TOPICS = [
    ("生茶和熟茶到底差在哪",
     "熟茶比生茶多一道渥堆发酵：茶叶在温湿环境下堆起来发酵几十天，出来的汤色红浓、入口醇厚，几乎不苦不涩；生茶是杀青压饼自然陈化，新茶清冽带青味，越放越转。",
     "别拿生茶的标准去嫌弃熟茶没香气，也别拿熟茶的顺口去判断生茶的潜力"),
    ("普洱为什么压成饼",
     "压成饼主要是为了运输和陈化：散茶占地、易碎、走味快，紧压之后茶与空气接触慢，转化更稳。同样一批料，压饼和散放几年后是两个味道。",
     "存茶不是堆着不管，压饼只是把节奏放慢"),
    ("「越陈越香」有前提",
     "越陈越香不是所有普洱都成立：原料要够、工艺要正、仓储要干净，三样缺一样，放十年也只是变旧。存坏了的老茶，比新茶更难喝。",
     "我从不跟客人说买了就升值，只说存得好会更好喝"),
    ("干仓和湿仓的区别",
     "干仓是常温、湿度可控、通风干净的环境，转化慢但干净；湿仓靠高湿催熟，转得快，容易带仓味、霉味。老茶有仓味不一定是坏，但仓味重到盖住茶味，就不值得喝。",
     "闻到闷味、霉味、纸箱味压过茶香的，先别急着买"),
    ("古树茶和台地茶",
     "古树指树龄大的乔木型茶树，台地是密植修剪的茶园茶。古树未必人人喝得惯，台地也未必差——好不好喝看工艺和仓储，树龄只是一个变量，不是价签。",
     "别一听古树就掏钱，先喝三泡再说话"),
    ("年份不能只看包装",
     "棉纸、内飞、印章都可以后做，包装上的年份只能当参考。真正看年份要看茶汤的厚度、叶底的活性、仓储的干净程度，这些骗不了人。",
     "我店里从不替人隔着包装认年份"),
    ("拼配不是坏事",
     "拼配是把不同产区、不同年份、不同等级的料按比例调，目的是稳定口感和成本。大厂靠拼配做标准味，纯料靠个性。没有谁高谁低，只看合不合你的口。",
     "拼配做得好，是手艺，不是掺假"),
    ("撬茶别撬成碎末",
     "顺着茶饼压制的纹路，从边缘插茶刀、轻轻往上抬，能撬出成块的茶；硬掰会碎一地，碎末出汤快、容易苦。",
     "撬茶这动作看着小，直接影响这一泡好不好喝"),
    ("熟茶怎么泡才不闷",
     "熟茶要用沸水、快出汤：洗茶一道，前几泡三到五秒就出，出慢了就闷出堆味。壶小、水滚、手快，是熟茶的三字诀。",
     "很多人说熟茶不好喝，其实是泡闷了"),
    ("新生茶别急着喝",
     "刚压好的生茶青味重、刺激性大，胃不好的喝多了不舒服。放一年半载退退火气再喝，或者少放一点、快出汤。",
     "新茶不是不能喝，是别当口粮猛灌"),
    ("普洱存放要避开什么",
     "避光、避潮、避异味、避高温：厨房、阳台、樟木箱都不合适。纸箱加干净的房间，离地离墙，比什么紫砂罐都实在。",
     "存茶最贵的是环境，不是容器"),
    ("茶饼上的白霜是什么",
     "白霜有两种：一种是茶叶里的咖啡碱等物质析出的结晶，无害；一种是受潮长霉，带霉味、呈绒毛状。分不清就看味道——有霉味就整饼放弃。",
     "长毛的茶不要舍不得，喝坏肚子更贵"),
    ("「宫廷普洱」是什么",
     "宫廷是等级说法，指细嫩的芽头级熟茶，不是贡品也不是配方名。口感细、耐泡度一般，别被名字带跑。",
     "名字越贵气，越要看汤色和叶底"),
    ("老茶头是怎么来的",
     "老茶头是渥堆发酵时结成的茶块，出汤慢、耐泡、甜度高，价格通常不贵。喜欢醇厚顺滑的可以试试，但别当成什么稀罕物。",
     "老茶头就是茶疙瘩，好喝不贵，实在"),
    ("普洱的「茶气」怎么理解",
     "茶气是喝下去的身体感受——发热、出汗、打嗝、通透，因人而异，也受浓度影响。它是体验，不是可以标价的东西。",
     "别人说有茶气，你喝着没感觉，也正常"),
]

PRACTICE = {
    "生茶和熟茶到底差在哪": "新手先各买一小块对照着喝，一次就分清了。",
    "普洱为什么压成饼": "买饼回来别急着全撬开，喝多少撬多少，剩下的原样放着。",
    "「越陈越香」有前提": "存茶先解决环境：干净、避光、不靠墙不靠地。",
    "干仓和湿仓的区别": "买老茶一定要现场泡，闻盖香、看叶底，别只听年份。",
    "古树茶和台地茶": "同价位里挑汤感厚、回甘久的，比认树龄实际。",
    "年份不能只看包装": "让店家现场撬给你泡，汤色和叶底不会撒谎。",
    "拼配不是坏事": "喜欢稳定口感的选拼配，喜欢个性的选纯料，别互相看不起。",
    "撬茶别撬成碎末": "茶刀从饼边斜插，往上抬，别往下压。",
    "熟茶怎么泡才不闷": "沸水、快出、小壶，出汤时间按秒数。",
    "新生茶别急着喝": "新茶少放茶、快出汤，胃不好的别空腹喝。",
    "普洱存放要避开什么": "纸箱装、离地离墙、避开厨房和阳台。",
    "茶饼上的白霜是什么": "有霉味就整饼放弃，别刮掉接着喝。",
    "「宫廷普洱」是什么": "看汤色透不透、叶底活不活，别只看名字。",
    "老茶头是怎么来的": "喜欢醇厚的可以买小份试，别当投资品。",
    "普洱的「茶气」怎么理解": "浓度别太高，空腹别猛喝，体感自己体会。",
}


def _state():
    if STATE.exists():
        try:
            return json.loads(STATE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"used": []}


def _save(s):
    try:
        STATE.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def pick_topics(n=2):
    s = _state()
    used = s.get("used", [])
    pool = [t for t in TOPICS if t[0] not in used] or TOPICS
    picked = pool[:n]
    used += [t[0] for t in picked]
    s["used"] = used[-len(TOPICS):]
    _save(s)
    return picked


OVERRIDE = Path(r"C:\afeng_tea\cache\puer_news_override.json")
# 用过的新闻不许重复用（2026-12-04 站方要求：当天没新闻可退到 7 天内，但同一件事不许写两遍）
USED = Path(r"C:\afeng_tea\cache\puer_used_news.json")
NEWS_WINDOW_DAYS = 7          # 当天没有合格新闻时，允许回看 7 天内

# ---- 事件级去重（2026-12-24 修）------------------------------------------
# 原来只按 URL 去重：12-22 用观点网、12-23 用县政府官网报同一件事
# （八马勐海第四座超级工厂奠基），URL 不同就都放行，连写两天。
# 现在加标题指纹：共享 ≥2 个 4 字连续片段，或共享 1 个且两边都带事件动词，
# 就判同一事件，弃用。用历史 17 条已用标题实测：同事件全命中、无误伤。
_EVENT_HINT = ("奠基", "开工", "启动", "开幕", "举办", "签约", "投产", "发布", "召开",
               "成立", "揭幕", "落成", "扩建", "涨价", "上涨", "查处", "通报", "标准",
               "园区", "工厂")


def _grams4(t):
    t = re.sub(r"[^\u4e00-\u9fff]", "", t or "")
    return {t[i:i + 4] for i in range(len(t) - 3)}


def _same_event(a, b):
    c = _grams4(a) & _grams4(b)
    if not c:
        return False
    if len(c) >= 2:
        return True
    return (any(k in (a or "") for k in _EVENT_HINT)
            and any(k in (b or "") for k in _EVENT_HINT))


def _used():
    try:
        if USED.exists():
            d = json.loads(USED.read_text(encoding="utf-8"))
            return d if isinstance(d, list) else []
    except Exception:
        pass
    return []


def _used_urls():
    return {x.get("url") for x in _used() if x.get("url")}


def _dup_event(title):
    """这条新闻的标题跟最近写过的新闻是不是同一件事"""
    for x in _used()[-60:]:
        old = x.get("title") or ""
        if old and _same_event(title, old):
            return old
    return None


def _mark_used(news):
    items = _used()
    url = news.get("url") or ""
    if not url or url in _used_urls():
        return
    items.append({"url": url, "title": (news.get("title") or "")[:120],
                  "date": news.get("date") or "",
                  "used_at": datetime.now().strftime("%Y-%m-%d %H:%M")})
    USED.parent.mkdir(parents=True, exist_ok=True)
    USED.write_text(json.dumps(items[-400:], ensure_ascii=False, indent=1), encoding="utf-8")


def _override_news():
    """20:30 那个 agent 任务联网找到的真新闻写在这里。
    规则（2026-12-04 站方放宽）：当天优先；当天没有，允许 7 天内的真新闻，但必须没用过。
    只认：有链接、有日期、有正文摘要。"""
    try:
        if not OVERRIDE.exists():
            return None
        if OVERRIDE.stat().st_mtime < time.time() - 86400:
            return None
        data = json.loads(OVERRIDE.read_text(encoding="utf-8"))
        it = data[0] if isinstance(data, list) and data else data
        if not isinstance(it, dict):
            return None
        if not (it.get("url") and it.get("date") and len(it.get("snippet") or "") >= 40):
            return None
        try:
            age = (datetime.now() - datetime.strptime(it["date"], "%Y-%m-%d")).days
        except Exception:
            return None
        if age < 0 or age > NEWS_WINDOW_DAYS - 1:
            print(f"  ⚠ 搜索到的新闻是 {it['date']} 的，超出 {NEWS_WINDOW_DAYS} 天窗口，弃用")
            return None
        if it["url"] in _used_urls():
            print("  ⚠ 这条新闻以前写过，按「不重复」规矩弃用")
            return None
        if age > 0:
            print(f"  　（今天没有当天新闻，按规矩退用 {age} 天前的真新闻）")
        it.setdefault("score", 3)
        return it
    except Exception:
        return None


def get_news():
    """素材优先级：
    ① 联网搜索写入的真新闻（当天优先，7 天内次之，不许重复）
    ② Tavily 抓取当天 → 退到 7 天内
    全都拿不到才返回 None（宁可这条不发，也不编新闻）。"""
    ov = _override_news()
    if ov:
        print(f"  ✓ 采用联网搜索到的普洱新闻：{ov.get('date')} {(ov.get('title') or '')[:40]}")
        return ov

    try:
        import puer_news as PN
        used = _used_urls()

        def _pick(items):
            real = [x for x in items
                    if x.get("url") and len(x.get("snippet") or "") >= 60
                    and x["url"] not in used]
            if not real:
                return None
            return max(real, key=lambda x: (x.get("score", 1), len(x.get("snippet") or "")))

        # ① 当天发布
        best = _pick(PN.fetch(save=True, days=1, max_age=0))
        if best:
            return best
        print("  今天没有『带正文的真实普洱新闻』，按规矩回看 7 天内未用过的")
        # ② 7 天内（同一件事不许写第二遍）
        best = _pick(PN.fetch(save=False, days=NEWS_WINDOW_DAYS, max_age=NEWS_WINDOW_DAYS - 1))
        if best:
            print(f"  ✓ 退用 {best.get('date')} 的新闻：{(best.get('title') or '')[:40]}")
            return best
        print(f"  最近 {NEWS_WINDOW_DAYS} 天也没有未用过的合格普洱新闻")
    except Exception as e:
        print(f"  ⚠ 普洱新闻抓取失败：{type(e).__name__}: {str(e)[:80]}")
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


def _first_sentence(s, n=90):
    """取新闻正文第一句原文，用来在点评里"指着原话说" """
    t = _clean(s or "", 400)
    parts = re.split(r"(?<=[。！？])", t)
    return (parts[0] if parts and parts[0] else t)[:n]


def _commentary(news):
    """按新闻类型分别点评：先引用原文一句，再落到买茶人身上"""
    text = (news.get("title") or "") + " " + (news.get("snippet") or "")
    lead = _first_sentence(news.get("snippet") or "")
    out = []
    if lead:
        out.append(f"阿凤姐把这条消息读了两遍，指着其中一句说：「{lead}」——这句是实在话。")

    if re.search(r"(查处|通报|假冒|不合格|抽检|整治|违法|案件|销毁)", text):
        out += [
            "「这类消息我最愿意看到。茶这行最怕的不是贵，是假——假货一多，老老实实做茶的人先被拖垮。」",
            "「所以客人问我怎么防，我只给一句：别信故事，信汤色和叶底。能泡出一杯干净茶汤的，才叫茶。」",
        ]
    elif re.search(r"(标准|规范|标识|地标|技术规程|溯源)", text):
        out += [
            "「标准落地比标准发布难。文件上写得再清楚，到了市场还得有人一句句讲给买茶的人听。」",
            "「我店里做的是最土的一件事：每一罐写清产地、品种、季别。溯源不是高科技，是敢写，敢让人打电话来问。」",
        ]
    elif re.search(r"(博览会|茶博会|展会|开幕|论坛|大会|推介会)", text):
        out += [
            "「展会我这些年去过不少。台上讲产值、讲品牌，热闹是热闹；我真正想看的，是产区那些年轻人"
            "怎么把普洱做成能天天喝的东西，而不是只供在柜子里等人来问价。」",
            "「同一片叶子，做成天天能喝的茶，才是产业的底气。价格炒得再高，喝的人少了，最后伤的还是茶农。」",
        ]
    elif re.search(r"(产量|减产|干旱|暴雨|行情|价格|收购|涨价|下跌)", text):
        out += [
            "「行情涨跌，跟坐下来喝茶的人关系没那么大。涨了就少买点，跌了正好试试以前舍不得的那几饼。」",
            "「我这些年看到的是：真按工艺做、仓储干净的茶，价格有波动，喝起来没变；"
            "靠故事撑起来的，风一过就现形。」",
        ]
    else:
        out += ["「这类消息我当参考，不当依据。行情是别人的，杯子是你自己的。」"]

    out.append("她说自己的标准很土：「**汤色透不透、入口顺不顺、回甘久不久、叶底活不活**。"
               "四样过关，价钱合理，就是好茶。四样不过关，哪怕年份再老、名字再响，我也不进。」")
    return out


def build_draft():
    """2026-12-04 起：正文交给 article_writer（LLM 按当天素材写）。

    旧版是「固定语料池 + 固定小节句式」填空，标题天天是
    「阿凤姐点评普洱茶新闻：＋新闻标题截 22 字」，小节天天是
    「💬 阿凤姐的看法 / 🔍 顺带说清 / ✅ 买普洱该记住的四件事」——站方明确要求去模板化。
    现在：有真素材才写，写出来还要过 anti_template 硬闸，过不了就拒发，绝不发模板稿。
    """
    import article_writer as AW

    now = datetime.now()
    news = get_news()
    if not news:
        print(f"⚠ 今天与最近 {NEWS_WINDOW_DAYS} 天都没有可用且未用过的普洱真新闻，按规矩不发。")
        return None, False, None

    # 事件级去重（2026-12-24 修）：同一件事不许写第二遍，哪怕 URL 不同
    dup = _dup_event(news.get("title") or "")
    if dup:
        print(f"  ⚠ 放弃：与已写过的新闻同一事件，不发重复稿 → “{dup[:40]}”")
        return None, False, None

    material = (f"发布日期：{news.get('date', '')}\n"
                f"新闻标题：{news.get('title', '')}\n"
                f"正文摘录：{_clean(news.get('snippet') or '', 400)}\n"
                f"来源链接：{news.get('url', '')}")
    art = AW.write("puer", material)
    if not art:
        return None, True, news

    source_line = (f"📌 素材来源：{news.get('date', '')}《{(news.get('title') or '')[:60]}》"
                   f"（{news.get('url', '')}）")
    text = AW.to_markdown(art, source_line=source_line)
    DRAFTS.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[\\/:*?\"<>|]", "", art["title"])[:30]
    fp = DRAFTS / f"{now:%Y-%m-%d}-{safe}.md"
    fp.write_text(text, encoding="utf-8")
    print(f"✓ 草稿：{fp.name}（{len(text)} 字）")
    print(f"  标题：{art['title']}")
    print(f"  小节：{' / '.join(h for h, _ in art['sections'])}")
    print(f"  新闻：{news.get('date')} {(news.get('title') or '')[:40]}")
    return fp, True, news


def publish(fp, mode=""):
    args = [str(REPO / ".venv" / "Scripts" / "python.exe"), "publish_new.py", str(fp),
            "--no-teapot", "--category", "普洱点评"]
    if mode:
        args.append(mode)
    env = dict(__import__("os").environ)
    env.pop("AFENG_NO_REAL", None)
    env["AFENG_REUSE_IMAGES"] = "1"
    env["AFENG_PHOTO_SRC"] = "puer_scene"
    print(f"\n=== 发布：{' '.join(args[1:])} ===")
    return subprocess.run(args, cwd=str(REPO), env=env).returncode


if __name__ == "__main__":
    f, has_news, news = build_draft()
    if "--dry" in sys.argv:
        raise SystemExit(0)
    if f is None:
        if not has_news:
            # 站方要求：必须是真实新闻；7 天内也没有未用过的，就不发，绝不编一条来凑。
            print(f"⚠ 今天与最近 7 天都没有未用过的合格普洱真新闻，按规矩不发这一篇。")
            raise SystemExit(3)
        # 有素材但写不出合格的稿（没过反模板闸）——宁可不发，也不发模板稿。
        print("⚠ 写作引擎没能产出合格的稿（拒发模板稿），这一篇不发。")
        raise SystemExit(4)
    _mark_used(news)          # 真要发了才记进「已用」，避免浪费掉一条新闻
    rc = publish(f, "--no-push" if "--no-push" in sys.argv else "")
    raise SystemExit(rc)
