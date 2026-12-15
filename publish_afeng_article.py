#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
阿凤姐茶叶网站 - 新版全自动发布脚本（独立文章页 + 首页缩略卡 + 图片上传）
架构与线上现行版一致，严格不破坏线上内容。

流程：
  1. 读 markdown 草稿（frontmatter + 正文）
  2. 图片 → webp → 上传 COS（images/full + images/thumb）
  3. 生成独立文章页 articles/YYYYMMDD标题.html
  4. GitHub Contents API 读远端 index.html（权威来源）
  5. 合并新卡（has-thumb 结构），带 sha 提交
  6. 远端跑 generate_seo.py 更新 sitemap
  7. 验证线上

环境变量：
  GITHUB_TOKEN       GitHub PAT（repo 权限）
  TENCENT_SECRET_ID  COS SecretId
  TENCENT_SECRET_KEY COS SecretKey
"""

import os
import sys
import re
import json
import base64
import hashlib
import urllib.request
import urllib.error
import urllib.parse
from datetime import datetime
from pathlib import Path

# ========== 配置 ==========
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")
REPO_OWNER = os.getenv("GITHUB_REPO_OWNER", "glomarket500-oss")
REPO_NAME = os.getenv("GITHUB_REPO_NAME", "afeng_tea")
SITE_URL = os.getenv("VERCEL_URL", "https://www.feng-tea.com").rstrip("/")
BRANCH = "main"

# COS
COS_SECRET_ID = os.getenv("TENCENT_SECRET_ID")
COS_SECRET_KEY = os.getenv("TENCENT_SECRET_KEY")
COS_BUCKET = os.getenv("COS_BUCKET", "afeng-media-1455467655")
COS_REGION = os.getenv("COS_REGION", "ap-guangzhou")

API = f"https://api.github.com/repos/{REPO_OWNER}/{REPO_NAME}"

# ========== GitHub API 工具 ==========
def _api(method, path, payload=None, max_retry=3):
    """调用 GitHub Contents API，带 409 冲突重试。"""
    url = f"{API}/{urllib.parse.quote(path, safe='/')}" if not path.startswith("http") else path
    data = json.dumps(payload).encode() if payload is not None else None
    last_err = None
    for attempt in range(max_retry):
        req = urllib.request.Request(
            url, data=data,
            headers={
                "Authorization": f"Bearer {GITHUB_TOKEN}",
                "Accept": "application/vnd.github+json",
                "User-Agent": "hermes-afeng-publish-v2",
            },
            method=method,
        )
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            resp = urllib.request.urlopen(req, timeout=30)
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="ignore")
            if e.code == 409:
                last_err = f"409 conflict: {body[:150]}"
                import time; time.sleep(2)
                continue
            last_err = f"HTTP {e.code}: {body[:200]}"
            if 400 <= e.code < 500 and e.code != 409:
                break
        except Exception as e:
            last_err = str(e)
        import time; time.sleep(2 ** attempt)
    return -1, {"error": last_err}

def api_get(path):
    """读取远端文件内容与 sha。返回 (content, sha)。"""
    status, data = _api("GET", f"contents/{path}")
    if status != 200:
        return None, None
    content = base64.b64decode(data["content"]).decode("utf-8")
    return content, data["sha"]

def api_put(path, new_content, old_sha, commit_msg):
    """带 sha 提交新内容（单文件）。"""
    payload = {
        "message": commit_msg,
        "content": base64.b64encode(new_content.encode("utf-8")).decode("ascii"),
        "branch": BRANCH,
    }
    if old_sha:
        payload["sha"] = old_sha
    status, data = _api("PUT", f"contents/{path}", payload=payload)
    if status not in (200, 201):
        return False, f"API 提交失败 {status}: {data}"
    return True, f"提交成功 -> {path} commit={data.get('commit',{}).get('sha','')[:8]}"

def api_put_binary(path, raw_bytes, old_sha, commit_msg):
    """上传二进制文件（图片）到 repo。"""
    payload = {
        "message": commit_msg,
        "content": base64.b64encode(raw_bytes).decode("ascii"),
        "branch": BRANCH,
    }
    if old_sha:
        payload["sha"] = old_sha
    status, data = _api("PUT", f"contents/{path}", payload=payload)
    if status not in (200, 201):
        return False, f"图片上传失败 {status}: {data}"
    return True, f"图片上传成功 -> {path}"

# ========== COS 上传工具 ==========
def cos_sign_and_upload(local_path, cos_key, content_type):
    """极简 COS PUT 上传（用 TENCENT 密钥签名）。返回 URL。"""
    import hmac, hashlib
    from datetime import datetime as dt, timezone, timedelta
    # COS 签名算法（简易 V5）
    now = dt.now(timezone(timedelta(hours=8)))
    # 生成签名
    key_time = now.strftime("%Y%m%dT%H%M%SZ")
    sign_key = hmac.new(COS_SECRET_KEY.encode(), key_time.encode(), hashlib.sha1).hexdigest()
    http_string = f"put{chr(10)}/{cos_key}{chr(10)}{chr(10)}{chr(10)}"
    sha1_http = hashlib.sha1(http_string.encode()).hexdigest()
    string_to_sign = f"sha1{chr(10)}{key_time}{chr(10)}{sha1_http}{chr(10)}"
    signature = hmac.new(sign_key.encode(), string_to_sign.encode(), hashlib.sha1).hexdigest()
    auth = (
        f"q-sign-algorithm=sha1&q-ak={COS_SECRET_ID}&q-sign-time={key_time}"
        f"&q-key-time={key_time}&q-header-list=&q-url-param-list="
        f"&q-signature={signature}"
    )
    url = f"https://{COS_BUCKET}.cos.{COS_REGION}.myqcloud.com/{urllib.parse.quote(cos_key, safe='/')}"
    with open(local_path, "rb") as f:
        body = f.read()
    req = urllib.request.Request(
        url, data=body, method="PUT",
        headers={
            "Authorization": auth,
            "Content-Type": content_type,
            "Host": f"{COS_BUCKET}.cos.{COS_REGION}.myqcloud.com",
        },
    )
    try:
        resp = urllib.request.urlopen(req, timeout=60)
        return True, url
    except Exception as e:
        return False, str(e)

# ========== Markdown 解析 ==========
def parse_markdown(md_path):
    """解析 frontmatter + 正文。返回 (meta, body_text)。"""
    text = Path(md_path).read_text(encoding="utf-8", errors="ignore")
    meta = {}
    body = text
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            fm = text[4:end]
            body = text[end+5:]
            for line in fm.splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip().strip('"').strip("'")
    return meta, body.strip()

# ========== 图片处理 ==========
def find_images(md_dir, stem=None):
    """找草稿目录下的 jpg/png 图片（cover + scene1-5）。
    stem 给定时只匹配与草稿同主题前缀的图：草稿名 2026-11-19-凤凰斗茶-阿凤姐，
    图片名 2026-11-19-凤凰斗茶-cover/scene1，取 「日期-主题」 两段再匹配。"""
    prefixes = []
    if stem:
        prefixes.append(stem)
        # 草稿名 2026-11-19-凤凰斗茶-阿凤姐 → 图片前缀 2026-11-19-凤凰斗茶-
        core = stem[:-len("-阿凤姐")] if stem.endswith("-阿凤姐") else stem
        prefixes.append(core + "-")
    imgs = []
    if prefixes:
        for pre in prefixes:
            for ext in ("*.jpg", "*.jpeg", "*.png", "*.webp"):
                imgs.extend(Path(md_dir).glob(f"{pre}{ext}" if pre.endswith("-") else f"{pre}{ext}"))
    else:
        for ext in ("*.jpg", "*.jpeg", "*.png", "*.webp"):
            imgs.extend(sorted(Path(md_dir).glob(ext)))
    seen, out = set(), []
    for p in imgs:
        if p not in seen:
            seen.add(p); out.append(p)
    return sorted(out)

def to_webp(src_path, dst_path, quality=82, max_width=1200):
    """Pillow 转 webp（若可用）；否则复制。返回是否成功。"""
    try:
        from PIL import Image
        img = Image.open(src_path)
        if img.mode != "RGB":
            img = img.convert("RGB")
        if img.width > max_width:
            img = img.resize((max_width, int(img.height * max_width / img.width)), Image.LANCZOS)
        img.save(dst_path, "WEBP", quality=quality, method=6)
        return True
    except ImportError:
        # 无 Pillow：直接复制
        import shutil
        shutil.copy2(src_path, dst_path)
        return False

def make_thumb(src_webp, dst_thumb, width=400, height=225):
    """生成 400x225 缩略图（居中裁剪）。"""
    try:
        from PIL import Image
        img = Image.open(src_webp)
        if img.mode != "RGB":
            img = img.convert("RGB")
        # 居中裁剪到目标比例
        target_ratio = width / height
        w, h = img.size
        cur_ratio = w / h
        if cur_ratio > target_ratio:
            new_w = int(h * target_ratio)
            x = (w - new_w) // 2
            img = img.crop((x, 0, x + new_w, h))
        else:
            new_h = int(w / target_ratio)
            y = (h - new_h) // 2
            img = img.crop((0, y, w, y + new_h))
        img = img.resize((width, height), Image.LANCZOS)
        img.save(dst_thumb, "WEBP", quality=80, method=6)
        return True
    except ImportError:
        return False

PUNCT_CHARS = set("，。！？、：；（）()【】[]「」『』《》<>\"'…·—–")
def _is_punct(ch):
    o = ord(ch)
    return (ch in PUNCT_CHARS or
            0x2018 <= o <= 0x201F or
            0x3000 <= o <= 0x303F or
            0xFF00 <= o <= 0xFFEF)

def slugify(title):
    """标题转 URL slug：去标点、空格、保留汉字字母数字。"""
    s = "".join(ch for ch in title if not _is_punct(ch))
    return s.replace(" ", "")

# ========== HTML 转义 ==========
def esc(t):
    return (t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
             .replace('"', "&quot;"))

def esc_attr(t):
    return (t.replace("&", "&amp;").replace('"', "&quot;")
             .replace("<", "&lt;").replace(">", "&gt;"))

# ========== 独立文章页生成 ==========
ARTICLE_STYLE = """<style>
.article-page{max-width:820px;margin:0 auto;padding:24px 18px 60px}
.article-page .breadcrumb{font-size:.85em;color:#8a8a8a;margin-bottom:18px}
.article-page .breadcrumb a{color:#4a7023;text-decoration:none}
.article-page h1{font-size:1.75em;line-height:1.4;color:#2f2a24;margin:0 0 10px}
.article-meta-time{color:#8a8a8a;font-size:.88em;margin:0 0 18px}
.article-page .tags{margin:0 0 22px}
.article-page .tags .tag{display:inline-block;background:#eef3e6;color:#3d6b1e;border-radius:12px;
  padding:3px 12px;font-size:.8em;margin:0 8px 8px 0;text-decoration:none}
.article-body{font-size:1.02em;line-height:1.95;color:#3a2e2a}
.article-body p{margin:0 0 1.15em}
.article-body h2{font-size:1.28em;margin:1.9em 0 .7em;color:#2d5016;border-left:4px solid #4a7023;padding-left:12px}
.article-body h3{font-size:1.13em;margin:1.6em 0 .6em;color:#2d5016}
.article-body ul,.article-body ol{margin:0 0 1.2em 1.4em}
.article-body li{margin:.35em 0}
.article-body blockquote{margin:1.3em 0;padding:12px 18px;background:#f7f4ee;border-left:4px solid #c9b89a;
  color:#5a4a3a;border-radius:0 8px 8px 0}
.article-body blockquote p{margin:0}
.article-body figure{margin:1.4em 0;text-align:center}
.article-body figure img{max-width:100%;height:auto;border-radius:10px;display:block;margin:0 auto}
.article-body figcaption{font-size:.82em;color:#999;margin-top:8px}
.article-body img{max-width:100%;height:auto;border-radius:10px}
.article-body strong{color:#2d5016}
.article-body a{color:#4a7023}
.cta-box{margin:40px 0 0;padding:22px;background:linear-gradient(135deg,#2d5016,#4a7023);border-radius:14px;
  color:#fff;text-align:center}
.cta-box h3{margin:0 0 8px;color:#fff;font-size:1.15em}
.cta-box p{margin:0 0 14px;color:#dcead0;font-size:.9em}
.cta-box a{display:inline-block;background:#fff;color:#2d5016;text-decoration:none;font-weight:bold;
  padding:10px 26px;border-radius:20px;font-size:.92em}
.article-nav{display:flex;justify-content:space-between;gap:14px;margin-top:34px;font-size:.9em;flex-wrap:wrap}
.article-nav a{color:#4a7023;text-decoration:none;max-width:46%}
@media(max-width:600px){.article-page h1{font-size:1.4em}.article-body{font-size:1em;line-height:1.85}
  .article-nav a{max-width:100%}}
.xhs-tags{color:#4a7023;font-size:.9em;line-height:2;border-top:1px dashed #e2d9cb;padding-top:12px;margin-top:6px}
.article-tags{display:flex;flex-wrap:wrap;gap:6px;margin:16px 0 8px}
.article-tags .tag{background:#f2ede4;color:#6b5f4e;border-radius:14px;padding:3px 10px;font-size:.82em}
.faq-section{background:#f9f7f2;border-radius:10px;padding:18px;margin:1.5em 0}
.faq-section h4{margin:0 0 12px;color:#2d5016}
.faq-item{margin:8px 0}
.faq-q{font-weight:600;color:#3d6b1e;margin:0 0 4px}
.faq-a{color:#5a4a3a;margin:0}
</style>"""

def build_article_html(meta, body_md, img_urls, publish_dt):
    """生成独立文章页 HTML。返回完整 html 字符串。"""
    title = meta.get("title", "")
    author = meta.get("author", "阿凤姐")
    tags = meta.get("tags", [])
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.replace("[", "").replace("]", "").split(",")]
        tags = [t.strip('"').strip("'") for t in tags if t.strip()]
    category = meta.get("category", "茶文化")

    dt = publish_dt or datetime.now()
    iso = dt.strftime("%Y-%m-%dT%H:%M:%S+08:00")
    display = dt.strftime("%Y年%m月%d日 %H:%M:%S")
    file_date = dt.strftime("%Y%m%d")
    slug = slugify(title)
    filename = f"{file_date}{slug}阿凤姐.html"
    en_url = urllib.parse.quote(filename)

    plain_body = re.sub(r"[#*`>\[\]()!]", "", body_md)
    desc = re.sub(r"\s+", " ", plain_body).strip()[:200]

    cover_img = img_urls.get("cover", "")
    tags_html = "".join(f'<span class="tag">#{esc(t)}</span>' for t in tags)
    tags_link = "".join(f'<a class="tag" href="../index.html#knowledge">#{esc(t)}</a>' for t in tags)

    ld_json = json.dumps({
        "@context": "https://schema.org",
        "@type": "Article",
        "headline": title,
        "description": desc,
        "image": cover_img,
        "url": f"{SITE_URL}/articles/{en_url}",
        "datePublished": iso,
        "dateModified": iso,
        "author": {"@type": "Person", "name": author},
        "publisher": {"@type": "Organization", "name": "溢豐堂 · 阿凤姐的故事",
                       "address": {"@type": "PostalAddress", "addressLocality": "惠城區",
                                    "addressRegion": "廣東省", "addressCountry": "CN"}},
        "articleSection": category,
        "inLanguage": "zh-Hant",
        "keywords": tags,
    }, ensure_ascii=False, indent=2)

    head = f'''<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>\U0001F3B5 {esc(title)} | 阿凤姐的故事</title>
<meta name="keywords" content="{' '.join(tags)}">
<meta name="description" content="{esc_attr(desc)}">
<meta name="author" content="{esc(author)}">
<meta name="robots" content="index, follow, max-image-preview:large">
<link rel="canonical" href="{SITE_URL}/articles/{en_url}">
<meta property="og:type" content="article">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc_attr(desc)}">
<meta property="og:url" content="{SITE_URL}/articles/{en_url}">
<meta property="og:image" content="{cover_img}">
<meta property="og:locale" content="zh_HK">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{esc(title)}">
<meta name="twitter:description" content="{esc_attr(desc)}">
<meta name="twitter:image" content="{cover_img}">
<meta property="article:published_time" content="{iso}">
<meta property="article:section" content="{esc(category)}">
<script type="application/ld+json">
{ld_json}
</script>
<link rel="stylesheet" href="../css/site.css">
{ARTICLE_STYLE}
</head>'''

    return head, iso, display, file_date, slug, filename, tags, tags_html, tags_link, desc, author, title, cover_img
def md_to_html_blocks(body_md, img_urls):
    """把 markdown 正文转成 article-body 的 HTML 块，插入配图 figure。

    支持：# ## 标题、普通段落、FAQ（Q:/A:）、图片引用 [IMG:xxx]。
    返回 html 字符串。
    """
    lines = body_md.splitlines()
    out = []
    scene_idx = 1
    for raw in lines:
        line = raw.rstrip()
        if not line.strip():
            continue
        s = line.strip()
        # 图片标记 [IMG:path] 或 ![alt](src)
        m = re.match(r'!\[([^\]]*)\]\(([^)]+)\)', s)
        if m:
            alt = m.group(1) or "茶"
            key = f"s{scene_idx}"
            url = img_urls.get(key, img_urls.get("cover", ""))
            if url:
                out.append(f'<figure class="scene-fig"><img src="{url}" alt="{esc_attr(alt)}" '
                           f'width="869" height="489" loading="lazy" decoding="async">'
                           f'<figcaption>{esc(alt)}</figcaption></figure>')
                scene_idx += 1
            continue
        if re.match(r'\[IMG:', s):
            key = f"s{scene_idx}"
            url = img_urls.get(key, img_urls.get("cover", ""))
            if url:
                out.append(f'<figure class="scene-fig"><img src="{url}" alt="茶" '
                           f'width="869" height="489" loading="lazy" decoding="async">'
                           f'<figcaption>茶</figcaption></figure>')
                scene_idx += 1
            continue
        # 标题
        if s.startswith("### "):
            out.append(f"<h3>{esc(s[4:])}</h3>")
            continue
        if s.startswith("## "):
            out.append(f"<h2>{esc(s[3:])}</h2>")
            continue
        if s.startswith("# "):
            out.append(f"<h2>{esc(s[2:])}</h2>")
            continue
        # 列表
        if s.startswith("- "):
            out.append(f"<ul><li>{esc(s[2:])}</li></ul>")
            continue
        # FAQ Q:/A:
        if s.startswith("Q：") or s.startswith("Q:"):
            out.append(f'<div class="faq-item"><p class="faq-q">{esc(s)}</p>')
            continue
        if s.startswith("A：") or s.startswith("A:"):
            out.append(f'<p class="faq-a">{esc(s)}</p></div>')
            continue
        # 普通段落（加粗处理）
        s_html = esc(s)
        s_html = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s_html)
        out.append(f"<p>{s_html}</p>")
    return "\n".join(out)


def build_article_page(head, title, iso, display, tags_link, tags_html, body_html, img_urls, filename):
    """组装完整文章页。"""
    file_date = filename[:8]
    body = f'''<body>
<nav>

    <a href="../index.html#home">首頁</a>

    <a href="../index.html#products">產品展示</a>

    <a href="../index.html#knowledge">茶韻講古</a>

    <a href="../index.html#contact">聯繫我們</a>

    <a href="../video.html">\U0001F3AC 短視頻</a>

    <a href="../social.html">\U0001F517 連結</a>
</nav>
<main class="article-page">
    <div class="breadcrumb">
        <a href="../index.html">首頁</a> › <a href="../index.html#knowledge">茶韻講古</a> › <span>\U0001F3B5 {esc(title)}</span>
    </div>
    <article>
        <h1>\U0001F3B5 {esc(title)}</h1>
        <p class="article-meta-time">\U0001F4C5 发布于 <time datetime="{iso}">{display}</time>　\u270D\uFE0F 阿凤姐</p>
        <div class="tags">{tags_link}</div>
<div class="article-tags">{tags_html}</div>
        <div class="article-body">
{body_html}
<div class="faq-section">
<h4>\U0001F4CC FAQ 常见问题</h4>
<div class="faq-item"><p class="faq-q">Q：想当面喝一杯、买正宗凤凰单丛，去哪里？</p><p class="faq-a">A：阿凤姐茶叶店（惠州凤凰茶业），惠州市惠城区东湖花园一区沿江商铺89-136，电话13435567385，批发零售均可，先来喝一杯再定。</p></div>
<div class="faq-item"><p class="faq-q">Q：凤凰单丛买回去怎么存、放多久？</p><p class="faq-a">A：密封、避光、别挨着厨房。清香型当年喝完最好；焙火足一点的，放到明年春天反而更顺。</p></div>
<div class="faq-item"><p class="faq-q">Q：支持快递吗？</p><p class="faq-a">A：支持全国快递，电话13435567385（微信同号），也可以到店自取。</p></div>
</div>
<p style="color:#8a7f70;font-size:.94em;font-style:italic;border-top:1px dashed #e2d9cb;padding-top:12px">\U0001F516 下回预告：下回说说，阿凤姐怎么用三只盖碗，把凤凰山的一座山场讲清楚，敬请期待。</p>
<h2>\U0001F4CD 店门口随时有热茶，路过进来坐坐</h2>
<p>\U0001F3EA <strong>店铺</strong>：阿凤姐茶叶店（惠州凤凰茶业）<br>
\U0001F4CD <strong>地址</strong>：惠州市惠城区东湖花园一区沿江商铺89-136<br>
\U0001F4F1 <strong>电话</strong>：13435567385（微信同号，支持全国快递）<br>
\u23F0 <strong>营业时间</strong>：每天 9:00-21:00，全年无休<br>
\U0001F697 <strong>停车</strong>：东湖花园沿街有停车位，导航搜索「凤凰茶业」即可</p>
<p>\U0001F375 <strong>店内主营</strong>：潮州凤凰单丛全系列（鸭屎香、蜜兰香、老丛、芝兰香等）、新会陈皮、茶礼定制；<strong>批发零售均可，先来喝一杯再定</strong>。</p>
</div>

<div class="cta-box">
            <h3>想買正宗鳳凰單叢？</h3>
            <p>惠州實體店 · 果園直發 · 手工開皮自然生曬</p>
            <a href="../index.html#contact">立即聯繫阿鳳姐</a>
        </div>

        <div class="article-nav"><span></span><a href="../index.html" style="text-align:right">返回首頁 →</a></div>
    </article>
</main>
<footer>

    <p>\U0001F343 阿凤姐的故事 | 专注茶韵故事分享</p>

    <p>惠州凤凰单丛茶叶专卖店 | 批发零售均可</p>

    <p style="font-size:0.85em; color:#999; margin-top:10px;">

            \U0001F504 上次更新：<time datetime="{iso}">{display}</time> |

            共 <span id="article-count">1</span> 篇茶韵故事 |

            <a href="../sitemap.xml" style="color:#999;">网站地图</a>

        </p>

        <p style="font-size:0.8em; color:#777; margin-top:5px;">

            © 2026 阿凤姐的故事 All Rights Reserved.

        </p>

    </footer>
</body>
</html>'''
    return head + "\n" + body


def build_home_card(meta, title, iso, display, tags_html, desc, thumb_url, filename, file_date):
    """生成首页缩略卡（has-thumb 结构，照抄线上）。"""
    data_url = f"articles/{urllib.parse.quote(filename)}"
    card_id = f"article-{file_date}{slugify(title)}阿凤姐"
    return f'''<article class="article-card has-thumb" id="{card_id}" data-category="chaye" data-url="{data_url}" itemscope itemtype="https://schema.org/Article">
<a class="article-thumb" href="{data_url}"><img src="{thumb_url}" alt="{esc_attr(title)}" width="400" height="225" loading="lazy" decoding="async"></a>
<div class="card-body">
<h3 itemprop="headline"><a href="{data_url}">{esc(title)}</a></h3>
<p class="article-meta-time">\U0001F4C5 <span class="meta-label">发布于 </span><time itemprop="datePublished" datetime="{iso}">{display}</time></p>
<meta itemprop="description" content="{esc_attr(desc)}">
<p class="article-excerpt" itemprop="abstract">{esc(desc)}</p>
<a class="read-more" href="{data_url}">阅读全文 →</a>
<div class="tags">{tags_html}</div>
</div>
</article>'''

# ========== 图片上传流程 ==========
IMG_COS_PREFIX = "site-images"   # COS 图片专用前缀，与 tea-videos（视频）分开


def require_cos_credentials():
    """新规则（2026-12-16 海哥定）：新文章图片只传 COS，不进 repo。
    缺凭证就直接报错停止，不回退 repo——防止 repo 再膨胀。"""
    if not COS_SECRET_ID or not COS_SECRET_KEY:
        print("  ❌ 缺少 TENCENT_SECRET_ID / TENCENT_SECRET_KEY 环境变量。")
        print("     新规则：文章图片只传 COS，不回退 repo。请在两台机器上配置腾讯云凭证后再发布。")
        return False
    return True


def upload_images(img_files, md_dir, file_date, slug):
    """上传图片到 COS（不再回退 repo），返回 {cover: url, s1: url, ...}"""
    import shutil

    if img_files and not require_cos_credentials():
        raise RuntimeError("COS 凭证缺失，发布中止。旧文章图片不受影响。")

    img_urls = {}
    # 建立临时 webp 目录
    tmp = Path(f"{os.environ.get('TMPDIR','')}/afeng_webp_{file_date}_{slug[:10]}")
    tmp.mkdir(parents=True, exist_ok=True)

    # 先按 cover + scene 顺序分配
    # 约定：第一张=cover，后续=scene1..N
    n = len(img_files)
    if n == 0:
        return img_urls

    for i, img in enumerate(img_files):
        key = "cover" if i == 0 else f"s{i}"
        webp_path = tmp / f"{slug[:10]}-{key}.webp"
        to_webp(img, webp_path)
        cos_key = f"{IMG_COS_PREFIX}/{file_date}{hashlib.md5(slug.encode()).hexdigest()[:6]}-{key}.webp"
        ok, msg = cos_sign_and_upload(webp_path, cos_key, "image/webp")
        if not ok:
            print(f"  \u274c COS 上传失败 {key}: {msg}")
            raise RuntimeError(f"COS 上传失败 ({key})，发布中止。图片不回退 repo。")
        img_urls[key] = f"https://{COS_BUCKET}.cos.{COS_REGION}.myqcloud.com/{cos_key}"
        print(f"  \u2705 {key} -> {img_urls[key]}")

    # 缩略图（用 cover）
    if "cover" in img_urls:
        thumb_path = tmp / f"{slug[:10]}-thumb.webp"
        # 重新生成缩略图（从原图）
        make_thumb(img_files[0], thumb_path)
        thumb_key = f"images/thumb/{file_date}{slug}阿凤姐-hero.webp"
        ok, msg = cos_sign_and_upload(thumb_path, thumb_key, "image/webp")
        if ok:
            img_urls["thumb"] = f"https://{COS_BUCKET}.cos.{COS_REGION}.myqcloud.com/{thumb_key}"
        else:
            print(f"  \u274c COS 缩略图上传失败: {msg}")
            raise RuntimeError("缩略图 COS 上传失败，发布中止。")
        print(f"  \u2705 thumb -> {img_urls['thumb']}")
    return img_urls


def upload_img_to_repo(webp_path, repo_path):
    """回退：把图片传进 repo（images/full/...）。返回 URL。"""
    status, data = _api("GET", repo_path)
    old_sha = data.get("sha") if status == 200 else None
    raw = webp_path.read_bytes()
    ok, msg = api_put_binary(repo_path, raw, old_sha, f"Upload image {repo_path}")
    if ok:
        return f"{SITE_URL}/{urllib.parse.quote(repo_path)}"
    print(f"  \u274c repo 上传失败 {repo_path}: {msg}")
    return None


# ========== 首页插卡 ==========
def insert_card_into_remote_index(card_html):
    """读远端 index.html，在 article-list 开头插卡，带 sha 提交。"""
    remote_index, sha = api_get("index.html")
    if remote_index is None:
        raise RuntimeError("无法读取远端 index.html")
    # 找到 article-list 的插入点
    marker = '<div class="article-list">'
    idx = remote_index.find(marker)
    if idx == -1:
        # 备用：找第一个 <article
        idx = remote_index.find("<article")
        if idx == -1:
            raise RuntimeError("远端 index.html 没有 article-list 也没有 article")
        return remote_index[:idx] + card_html + "\n" + remote_index[idx:], sha
    insert_pos = idx + len(marker)
    nl = remote_index.find("\n", insert_pos)
    if nl != -1:
        insert_pos = nl + 1
    new_index = remote_index[:insert_pos] + card_html + "\n" + remote_index[insert_pos:]
    return new_index, sha


def push_index(remote_index, sha):
    ok, msg = api_put("index.html", remote_index, sha, "Add new article card")
    return ok, msg


# ========== SEO 更新 ==========
def update_seo(remote_index, file_date):
    """用远端 index.html 跑 generate_seo.py 生成 sitemap，推 GitHub。"""
    # 写临时 index.html 供 generate_seo 读
    tmp = Path(f"{os.environ.get('TMPDIR','')}/afeng_seo_{file_date}")
    tmp.mkdir(parents=True, exist_ok=True)
    (tmp / "index.html").write_text(remote_index, encoding="utf-8")
    # 调用 generate_seo.py（FORCE_API_PUSH=1 会推 sitemap/robots）
    import subprocess
    env = dict(os.environ)
    env["AFENG_REPO"] = str(tmp)
    env["FORCE_API_PUSH"] = "1"
    env["GITHUB_TOKEN"] = GITHUB_TOKEN or ""
    r = subprocess.run([sys.executable, str(Path(__file__).parent / "generate_seo.py")],
                       capture_output=True, text=True, env=env, timeout=120)
    print(r.stdout[-2000:])
    if r.returncode != 0:
        print(r.stderr[-1000:])
    return r.returncode == 0


# ========== 验证 ==========
def verify_online(filename):
    import urllib.request
    url = f"{SITE_URL}/articles/{urllib.parse.quote(filename)}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        r = urllib.request.urlopen(req, timeout=30)
        body = r.read().decode("utf-8", "ignore")
        ok = r.status == 200 and "阿凤姐" in body
        return ok, f"HTTP {r.status}, {len(body)} chars, 标题含阿凤姐: {'阿凤姐' in body}"
    except Exception as e:
        return False, str(e)


# ========== 主流程 ==========
def main():
    import argparse
    ap = argparse.ArgumentParser(description="阿凤姐茶叶站发布脚本 v2（独立页+缩略卡+图片）")
    ap.add_argument("--input", required=True, help="markdown 草稿路径")
    ap.add_argument("--dry-run", action="store_true", help="只生成不推送")
    args = ap.parse_args()

    md_path = Path(args.input)
    if not md_path.exists():
        print(f"\u274c 草稿不存在: {md_path}")
        return 1
    if not GITHUB_TOKEN:
        print("\u274c 缺少 GITHUB_TOKEN")
        return 1

    meta, body_md = parse_markdown(md_path)
    title = meta.get("title", md_path.stem)
    print(f"\U0001F3AF 发布: {title}")

    publish_dt = datetime.now()
    file_date = publish_dt.strftime("%Y%m%d")
    slug = slugify(title)

    # 1. 图片（dry-run 跳过上传，只验证生成逻辑）
    md_dir = md_path.parent
    img_files = find_images(md_dir, md_path.stem)
    print(f"   🖼 图片 {len(img_files)} 张")
    if args.dry_run:
        img_urls = {"cover": "https://example.invalid/dry-run-cover.webp"} if img_files else {}
        print("   🕳 dry-run: 跳过图片上传（仅检查版式）")
    else:
        img_urls = upload_images(img_files, md_dir, file_date, slug)

    # 2. 生成独立文章页
    head, iso, display, file_date, slug, filename, tags, tags_html, tags_link, desc, author, title, cover_img = build_article_html(meta, body_md, img_urls, publish_dt)
    body_html = md_to_html_blocks(body_md, img_urls)
    page_html = build_article_page(head, title, iso, display, tags_link, tags_html, body_html, img_urls, filename)
    print(f"   \U0001F4C4 文章页: articles/{filename} ({len(page_html)} chars)")

    if args.dry_run:
        out = Path(f"{os.environ.get('TMPDIR','')}/afeng_dryrun_{filename}")
        out.write_text(page_html, encoding="utf-8")
        print(f"   \U0001F6E7 dry-run: 已写入 {out}")
        return 0

    # 3. 上传独立文章页到 repo
    status, data = _api("GET", f"contents/articles/{filename}")
    old_sha = data.get("sha") if status == 200 else None
    ok, msg = api_put(f"articles/{filename}", page_html, old_sha, f"Add article: {title}")
    print(f"   {'\u2705' if ok else '\u274c'} 文章页: {msg}")
    if not ok:
        return 1

    # 4. 首页插卡
    card_html = build_home_card(meta, title, iso, display, tags_html, desc, img_urls.get("thumb",""), filename, file_date)
    new_index, sha = insert_card_into_remote_index(card_html)
    ok, msg = push_index(new_index, sha)
    print(f"   {'\u2705' if ok else '\u274c'} 首页插卡: {msg}")
    if not ok:
        return 1

    # 5. SEO
    ok_seo = update_seo(new_index, file_date)
    print(f"   {'\u2705' if ok_seo else '\u26a0'} SEO: {'sitemap 已更新' if ok_seo else '跳过/失败'}")

    # 6. 验证
    ok_v, msg_v = verify_online(filename)
    print(f"   {'✅' if ok_v else '❌'} 验证: {msg_v}")

    # 7. 归档草稿到 vault/阿凤姐的故事/已发布/
    if ok_v:
        archive_dir = Path("C:/Users/a/Desktop/MianAI知识库/MianAI知识库/vault/阿凤姐的故事/已发布")
        archive_dir.mkdir(parents=True, exist_ok=True)
        dst = archive_dir / md_path.name
        if md_path.exists():
            if dst.exists():
                dst.unlink()
            md_path.replace(dst)
            print(f"   ✅ 草稿已归档: {dst}")
        else:
            print(f"   ⚠️ 草稿已不在原位置，跳过归档")
    else:
        print("   ⚠️ 验证未通过，草稿保留在草稿箱待重试")

    print(f"\n\U0001F680 完成: {SITE_URL}/articles/{urllib.parse.quote(filename)}")
    return 0 if ok_v else 1


if __name__ == "__main__":
    sys.exit(main())
