# -*- coding: utf-8 -*-
"""GitHub API 推送模块（绕过被干扰的 github.com）
背景：本机 github.com:443 常被重置，而 api.github.com 可达。
      git push 没超时就会永久挂起（2026-11-17 卡死 2 小时的根因）。
用法：
    from git_push_api import push_via_api
    sha = push_via_api(REPO)      # 成功返回 commit sha，已最新返回 "up-to-date"，失败抛异常
"""
import base64
import json
import re
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

API = "https://api.github.com"
MIRROR_FILE = "api_mirror.json"


def _is_ancestor(repo, anc, desc):
    r = subprocess.run(["git", "merge-base", "--is-ancestor", anc, desc],
                       cwd=str(repo), capture_output=True)
    return r.returncode == 0


def _load_mirror(repo):
    p = Path(repo) / ".git" / MIRROR_FILE
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _save_mirror(repo, local_sha, remote_sha, branch):
    p = Path(repo) / ".git" / MIRROR_FILE
    p.write_text(json.dumps({"local": local_sha, "remote": remote_sha, "branch": branch},
                            ensure_ascii=False, indent=2), encoding="utf-8")


def _git(repo, *args, binary=False):
    r = subprocess.run(["git"] + list(args), cwd=str(repo),
                       capture_output=True, text=not binary, timeout=180)
    if r.returncode != 0:
        err = r.stderr if not binary else r.stderr.decode("utf-8", "ignore")
        raise RuntimeError(f"git {' '.join(args)} 失败: {err[:300]}")
    return r.stdout


def _token():
    """优先环境变量，其次 ~/.git-credentials"""
    import os
    for k in ("GITHUB_TOKEN", "GH_TOKEN"):
        v = os.environ.get(k)
        if v:
            return v.strip()
    cred = Path.home() / ".git-credentials"
    if cred.exists():
        txt = cred.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"https://[^:@\s]+:([^@\s]+)@github\.com", txt)
        if m:
            return m.group(1)
    raise RuntimeError("找不到 GitHub token（环境变量 GITHUB_TOKEN 或 ~/.git-credentials）")


def _repo_slug(repo):
    url = _git(repo, "remote", "get-url", "origin").strip()
    m = re.search(r"github\.com[:/]([^/]+)/([^/\s]+?)(?:\.git)?$", url)
    if not m:
        raise RuntimeError(f"无法从 remote 解析 owner/repo: {url}")
    return m.group(1), m.group(2)


def _api(path, method="GET", payload=None, tok=None):
    """每次独立连接（本机到 api.github.com 中间链路会掐长连接，keep-alive 复用会 400）"""
    url = path if path.startswith("http") else API + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "afeng-publish"}
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    if data is not None:
        headers["Content-Type"] = "application/json"

    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            with urllib.request.urlopen(req, timeout=75) as r:
                body = r.read()
                return json.loads(body.decode("utf-8")) if body else {}
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "ignore")[:300]
            if e.code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(3 * (attempt + 1))
                last = f"HTTP {e.code} {detail}"
                continue
            raise RuntimeError(f"{method} {path} → HTTP {e.code}: {detail}")
        except Exception as e:
            last = f"{type(e).__name__}: {e}"
            if attempt < 2:
                time.sleep(3 * (attempt + 1))
                continue
            raise RuntimeError(f"{method} {path} 网络失败: {last}") from e
    raise RuntimeError(f"{method} {path} 重试耗尽: {last}")


# 远程 main 被短视频项目共用：这些路径由他们维护，本地副本可能长期落后于远程，
# 不属于茶叶站发布范围。复核时若把它们算进来，每次推送都会误报
# 「本地文件未落到远程」→ 发布脚本 raise → cron 记 failed（2026-12-06 紫砂篇即如此）。
_EXTERNAL_PREFIXES = ("assets/video-covers/", "assets/video/")
_EXTERNAL_FILES = ("video.html", "xhs.html", "robots.txt")


def _is_external(path):
    """是否为短视频项目托管的文件（本站不负责其内容一致性）。"""
    return path.startswith(_EXTERNAL_PREFIXES) or path in _EXTERNAL_FILES


# 站方（glomarket500-oss）两次 commit 明确删除的「未經授權發佈」文章：
#   18870174（12-08 14:10）删文章+卡片+配图；73440746（12-08 15:19）再次清理。
# 本地副本保留备查，但永远不该再推到远程。若把它们算进复核，
# 每次发布会报「10 个文件未落到远程」→ raise → cron 记 failed，而文章其实已上线。
_ABANDONED_MARKS = ("MLX2601", "a20261207428c19")


def _is_abandoned(path):
    """站方已删除、本站不再推送的历史残留文件。"""
    return any(m in path for m in _ABANDONED_MARKS)


def push_via_api(repo, branch="main", log=print):
    repo = Path(repo)
    owner, name = _repo_slug(repo)
    tok = _token()
    local = _git(repo, "rev-parse", "HEAD").strip()
    local_tree = _git(repo, "rev-parse", "HEAD^{tree}").strip()

    ref = _api(f"/repos/{owner}/{name}/git/ref/heads/{branch}", tok=tok)
    remote = ref["object"]["sha"]
    remote_tree = _api(f"/repos/{owner}/{name}/git/commits/{remote}", tok=tok)["tree"]["sha"]

    # 1) 内容已一致（tree 相同）→ 同步完成；API 建的提交与本地 SHA 不同但内容相同
    if remote_tree == local_tree:
        if remote != local:
            _save_mirror(repo, local, remote, branch)
            log(f"  ↳ API 推送：内容已一致（本地 {local[:7]} ≈ 远程 {remote[:7]}），已记录镜像")
        else:
            log("  ↳ API 推送：远程已是最新")
        return "up-to-date"

    # 2) 决定 diff 基线：优先镜像记录，其次"远程是本地祖先"
    mirror = _load_mirror(repo)
    others = set()   # 镜像记录之后，别人在远程推入/改动的文件
    if mirror.get("local") and _is_ancestor(repo, mirror["local"], local):
        base = mirror["local"]
        mb = mirror.get("remote")
        if mb and mb != remote:
            # 远程在镜像之后又前进了：同一 main 还被短视频项目共用（video.html、
            # assets/video-covers/*）。他们的改动由 base_tree 原样保留，只要与本次
            # 要推的文件不重叠，就叠得上去——以前要求 mb == remote，别人一推就永远
            # 不相等，于是每日发布必被这道闸拦下。
            cmp_ = _api(f"/repos/{owner}/{name}/compare/{mb}...{remote}", tok=tok)
            st = cmp_.get("status")
            if st not in ("ahead", "identical"):
                raise RuntimeError(
                    f"远程 {remote[:7]} 与镜像记录 {mb[:7]} 无法连接（status={st}，"
                    f"可能被 force push），拒绝自动推送")
            for f in (cmp_.get("files") or []):
                if f.get("filename"):
                    others.add(f["filename"])
            log(f"  ↳ 远程在镜像之后另有 {len(others)} 个文件被他人改动（原样保留，不覆盖）")
        log(f"  ↳ 用镜像基线 {base[:7]} 计算差异")
    elif _is_ancestor(repo, remote, local):
        base = remote
    else:
        raise RuntimeError(
            f"远程 {remote[:7]} 与本地 {local[:7]} 既不同内容也非祖先关系，"
            f"可能有人在别处推送，需人工处理，拒绝自动推送")

    diff = _git(repo, "-c", "core.quotepath=false",
                "diff", "--name-status", base, local).strip().splitlines()
    # 短视频项目托管的文件（video.html、assets/video-covers/*）各管各的，
    # 本站发布不替他们推，避免互相覆盖封面
    _ext = [ln for ln in diff if _is_external(ln.split("\t")[-1])]
    if _ext:
        diff = [ln for ln in diff if not _is_external(ln.split("\t")[-1])]
        log(f"  ↳ 跳过 {len(_ext)} 个短视频项目文件（不由本站推送）")
    _old = [ln for ln in diff if _is_abandoned(ln.split("\t")[-1])]
    if _old:
        diff = [ln for ln in diff if not _is_abandoned(ln.split("\t")[-1])]
        log(f"  ↳ 跳过 {len(_old)} 个站方已删除的历史文件（MLX2601 等，不再推回）")

    # 同一个文件两边都动过 → 真冲突，必须人工看（其余情况都能安全合并）
    if others and diff:
        mine = set()
        for line in diff:
            parts = line.split("\t")
            if len(parts) >= 2:
                mine.add(parts[-1])
        clash = sorted(mine & others)
        if clash:
            # 基线过期会造成假冲突：上次推送其实成功了，但复核抛错导致镜像没更新，
            # 于是「本地改过 & 远程也改过」的文件内容其实完全一致。
            # 逐文件比 SHA，内容一致的直接放行（2026-12-06 紫砂篇就卡在这里）。
            rtree = _api(f"/repos/{owner}/{name}/git/trees/{remote_tree}?recursive=1", tok=tok)
            rmap = {it["path"]: it["sha"] for it in rtree.get("tree", []) if it["type"] == "blob"}
            lout = _git(repo, "-c", "core.quotepath=false", "ls-tree", "-r", local) or ""
            lmap = {}
            for line in lout.splitlines():
                if "\t" in line:
                    meta, path = line.split("\t", 1)
                    lmap[path] = meta.split()[2]
            real = [p for p in clash if not _is_external(p) and rmap.get(p) != lmap.get(p)]
            if real:
                raise RuntimeError(
                    f"以下 {len(real)} 个文件本地与远程都改过，需人工处理：{real[:5]}")
            log(f"  ↳ {len(clash)} 个文件在基线后两边都动过，但内容已一致（基线过期），放行")

    if not diff:
        _save_mirror(repo, local, remote, branch)
        log("  ↳ 无内容差异，已更新镜像记录")
        return "up-to-date"

    # 6 个线程并行上传（每个请求独立连接）：110 个文件从"逐个 10 秒"降到 2~3 分钟
    import concurrent.futures

    def _upload(p):
        content = _git(repo, "show", f"{local}:{p}", binary=True)
        blob = _api(f"/repos/{owner}/{name}/git/blobs", method="POST",
                    payload={"content": base64.b64encode(content).decode("ascii"),
                             "encoding": "base64"}, tok=tok)
        return p, blob["sha"]

    entries, deleted, to_upload = [], 0, []
    for line in diff:
        parts = line.split("\t")
        status, path = parts[0], parts[-1]
        if status.startswith("D"):
            entries.append({"path": path, "mode": "100644", "type": "blob", "sha": None})
            deleted += 1
        else:
            to_upload.append(path)

    # 2026-11-21：上传 120+ 文件偶发要十几分钟（把 900 秒硬超时顶穿，误报失败）。
    # 提高到 10 线程，并给每个 blob 加重试——单个文件网络抖动不该拖垮整次推送。
    workers = 10
    print(f"  ↳ 上传 {len(to_upload)} 个文件（{workers} 线程并行，失败自动重试）…")

    def _upload_retry(p, tries=3):
        last = None
        for i in range(tries):
            try:
                return _upload(p)
            except Exception as e:
                last = e
                if i < tries - 1:
                    time.sleep(1.5 * (i + 1))
        if last is not None:
            raise last
        raise RuntimeError("上传失败：未知原因")

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        for path, sha in ex.map(_upload_retry, to_upload):
            entries.append({"path": path, "mode": "100644", "type": "blob", "sha": sha})

    log(f"  ↳ API 推送：{len(entries)} 个文件（删除 {deleted}）→ {owner}/{name}")

    tree = _api(f"/repos/{owner}/{name}/git/trees", method="POST",
                payload={"base_tree": remote_tree, "tree": entries}, tok=tok)
    if tree["sha"] == remote_tree:
        # 差异清单非空、但上传后内容与远程逐字节相同（典型：镜像基线过期，
        # 上次自己推的文件被当成待推）。此时建 commit 只会产生空提交，
        # 把 main 的历史灌满垃圾——直接对齐基线收工。
        _save_mirror(repo, local, remote, branch)
        log("  ↳ 内容与远程完全一致（基线曾过期），已对齐镜像记录，未产生空提交")
        return "up-to-date"
    msg = _git(repo, "log", "-1", "--format=%B", local).strip() or "publish"
    commit = _api(f"/repos/{owner}/{name}/git/commits", method="POST",
                  payload={"message": msg, "tree": tree["sha"], "parents": [remote]}, tok=tok)
    _api(f"/repos/{owner}/{name}/git/refs/heads/{branch}", method="PATCH",
         payload={"sha": commit["sha"], "force": False}, tok=tok)

    verify = _api(f"/repos/{owner}/{name}/git/ref/heads/{branch}", tok=tok)["object"]["sha"]
    if verify != commit["sha"]:
        raise RuntimeError(f"API 推送后复核失败：远程 {verify[:7]} ≠ 新提交 {commit['sha'][:7]}")
    # ref 已指到新提交 = 推送确已生效。基线必须在此刻落盘：
    # 若等到内容复核再存，一旦复核报错就 raise，镜像永远停在旧基线，
    # 下次发布会把「本次自己推的文件」当成他人改动 → 假冲突（2026-12-09 故事篇即如此）。
    _save_mirror(repo, local, verify, branch)
    new_tree = _api(f"/repos/{owner}/{name}/git/commits/{verify}", tok=tok)["tree"]["sha"]
    if new_tree != local_tree:
        # 远程 main 还被短视频项目共用（video.html、assets/video-covers/*）：
        # 他们推的文件会由 base_tree 原样保留，于是远程 tree 比本地多出文件。
        # 这不是失败——只要本地的每个文件都已上传且内容一致，本次发布就是完整的。
        rtree = _api(f"/repos/{owner}/{name}/git/trees/{new_tree}?recursive=1", tok=tok)
        rfiles = {it["path"]: it["sha"] for it in rtree.get("tree", []) if it["type"] == "blob"}
        lout = _git(repo, "-c", "core.quotepath=false", "ls-tree", "-r", local) or ""
        lfiles = {}
        for line in lout.splitlines():
            if "\t" in line:
                meta, path = line.split("\t", 1)
                lfiles[path] = meta.split()[2]
        lost = [p for p, sh in lfiles.items()
                if not _is_external(p) and not _is_abandoned(p) and rfiles.get(p) != sh]
        skipped = [p for p in lfiles if _is_external(p) and rfiles.get(p) != lfiles[p]]
        if skipped:
            log(f"  ⓘ {len(skipped)} 个短视频项目托管文件本地与远程不同"
                f"（{skipped[0]} 等），不属本站发布范围，跳过复核")
        if lost:
            raise RuntimeError(
                "API 推送后本地文件未落到远程：%d 个，例如 %s" % (len(lost), lost[:3]))
        log("  ✓ API 推送成功：%s（远程另有 %d 个外部文件已原样保留，本地 %d 个文件全部就位）"
            % (commit["sha"][:7], len(rfiles) - len(lfiles), len(lfiles)))
        _save_mirror(repo, local, verify, branch)
        return commit["sha"]

    _save_mirror(repo, local, verify, branch)
    log(f"  ✓ API 推送成功：{commit['sha'][:7]}（远程 tree 与本地一致，已复核）")
    return commit["sha"]


if __name__ == "__main__":
    import sys
    print(push_via_api(sys.argv[1] if len(sys.argv) > 1 else r"C:\afeng_tea"))
