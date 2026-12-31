# -*- coding: utf-8 -*-
"""
生蚝破甲 · 一键构建与发布脚本
流程：
  1. 调用 build_v2.2.py 打包单文件 exe
  2. 调用 Inno Setup (ISCC.exe) 编译 Setup 安装包
  3. 计算字节数与 MD5，从 updater.LOCAL_CHANGELOG 生成最新 update.json
  4. 同步 Setup / exe / update.json 到本地官网镜像目录
  5. （可选，默认开启）上传至生产服务器 root@45.78.12.48:/var/www/shengao-site/downloads/

用法：
  python publish_release.py               # 全流程构建并上传
  python publish_release.py --skip-upload # 仅本地构建与生成 update.json
  python publish_release.py --skip-build  # 跳过重新打包，仅生成 update.json 并上传
"""
import os
import sys
import json
import shutil
import hashlib
import shlex
import argparse
import subprocess
import tempfile
import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import updater

SITE_DOWNLOADS = r"D:\生蚝\生蚝的网站\官网前端\shengao-site\downloads"
ISS_PATH = os.path.join(HERE, "生蚝破甲-setup.iss")
ISCC_CANDIDATES = [
    os.path.join(os.environ.get("LOCALAPPDATA", ""), r"Programs\Inno Setup 6\ISCC.exe"),
    r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    r"C:\Program Files\Inno Setup 6\ISCC.exe",
]
SSH_HOST = "root@45.78.12.48"
REMOTE_DIR = "/var/www/shengao-site/downloads"


def find_iscc():
    for p in ISCC_CANDIDATES:
        if p and os.path.isfile(p):
            return p
    w = shutil.which("iscc")
    return w


def md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(262144), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(262144), b""):
            h.update(chunk)
    return h.hexdigest().lower()


DEFAULT_SIGNING_KEY_FILE = os.path.join(os.path.expanduser("~"), ".shenghao-signing-key.txt")


def _signing_seed():
    """读取发布签名私钥（32 字节 Ed25519 seed 的 base64）：
    优先环境变量 SHENGHAO_SIGNING_KEY_B64 / SHENGHAO_SIGNING_KEY_FILE，其次默认私钥文件 ~/.shenghao-signing-key.txt。
    """
    key_b64 = (os.environ.get("SHENGHAO_SIGNING_KEY_B64") or "").strip()
    key_file = (os.environ.get("SHENGHAO_SIGNING_KEY_FILE") or "").strip()
    if not key_b64:
        if not key_file or not os.path.isfile(key_file):
            key_file = DEFAULT_SIGNING_KEY_FILE
        if key_file and os.path.isfile(key_file):
            key_b64 = open(key_file, "r", encoding="utf-8").read().strip()
    if not key_b64:
        return None
    import base64
    seed = base64.b64decode(key_b64)
    if len(seed) != 32:
        raise SystemExit("SHENGHAO_SIGNING_KEY_B64 不是 32 字节 Ed25519 seed 的 base64")
    return seed


def sign_manifest(manifest):
    """P0-1：若配置了发布签名私钥，则给清单加 Ed25519 签名（sig_alg + sig）；否则保持未签名。"""
    seed = _signing_seed()
    if not seed:
        print("[签名] 未配置 SHENGHAO_SIGNING_KEY_B64 / SHENGHAO_SIGNING_KEY_FILE，本次清单不签名（客户端未配公钥时仍兼容）")
        return manifest
    import base64
    manifest["sig_alg"] = "ed25519"
    sig = updater.ed25519_sign(seed, updater.canonical_manifest_bytes(manifest))
    manifest["sig"] = base64.b64encode(sig).decode("ascii")
    pub_b64 = base64.b64encode(updater.ed25519_public_from_seed(seed)).decode("ascii")
    print("[签名] update.json 已用 Ed25519 签名；对应公钥（应写入 updater.MANIFEST_PUBKEY_B64）: %s" % pub_b64)
    return manifest


def run_step(cmd, cwd=HERE):
    print("[执行]", " ".join(cmd))
    r = subprocess.run(cmd, cwd=cwd)
    if r.returncode != 0:
        sys.exit("命令失败，退出码: %d" % r.returncode)


def build_artifacts(ver):
    py = sys.executable
    run_step([py, os.path.join(HERE, "build_v2.2.py")])

    iscc = find_iscc()
    if not iscc:
        sys.exit("未找到 Inno Setup 6 (ISCC.exe)")

    src_dir = os.path.join(HERE, "dist", "生蚝破甲-v%s-dir" % ver)
    src_exe = os.path.join(src_dir, "生蚝破甲.exe")
    if not os.path.isfile(src_exe):
        sys.exit("缺少 --onedir 打包产物: " + src_exe)

    run_step([
        iscc,
        "/DMyAppVersion=" + ver,
        "/DSrcDir=" + src_dir,
        ISS_PATH,
    ])


def generate_update_json(ver, setup_path, exe_path):
    setup_md5 = md5_file(setup_path)
    setup_sha256 = sha256_file(setup_path)
    setup_size = os.path.getsize(setup_path)
    exe_md5 = md5_file(exe_path)
    exe_sha256 = sha256_file(exe_path)
    exe_size = os.path.getsize(exe_path)

    latest_entry = None
    for item in updater.LOCAL_CHANGELOG:
        if item.get("version") == ver:
            latest_entry = item
            break

    notes = ""
    date_str = ""
    if latest_entry:
        date_str = latest_entry.get("date", "")
        title = latest_entry.get("title", "")
        changes = "；".join(latest_entry.get("changes", [])[:3])
        notes = ("%s：%s" % (title, changes)).strip("：")

    skills_zip_path = os.path.join(HERE, "skills-pack.zip")
    skills_md5 = ""
    skills_sha256 = ""
    skills_size = 0
    if os.path.isfile(skills_zip_path):
        skills_md5 = md5_file(skills_zip_path)
        skills_sha256 = sha256_file(skills_zip_path)
        skills_size = os.path.getsize(skills_zip_path)

    manifest = {
        "version": ver,
        "date": date_str,
        "url": "https://shenhaox.com/downloads/生蚝破甲-v%s-Setup.exe" % ver,
        "md5": setup_md5,
        "sha256": setup_sha256,
        "size_bytes": setup_size,
        "portable_url": "https://shenhaox.com/downloads/生蚝破甲-v%s.exe" % ver,
        "portable_md5": exe_md5,
        "portable_sha256": exe_sha256,
        "portable_size_bytes": exe_size,
        "notes": notes,
        "force": False,
        "changelog": updater.LOCAL_CHANGELOG,
    }
    if skills_md5:
        manifest["skills_pack_url"] = updater.SKILLS_PACK_URL
        manifest["skills_pack_md5"] = skills_md5
        manifest["skills_pack_sha256"] = skills_sha256
        manifest["skills_pack_size_bytes"] = skills_size

    # P0-1：配置了私钥则签名（sig 字段不参与签名计算）；写出前 fail-closed 自检
    manifest = sign_manifest(manifest)
    _sig_st, _sig_err = updater.verify_manifest_signature(manifest)
    if _sig_st != "valid":
        raise SystemExit("update.json 验签自检失败（%s：%s）——请检查发布私钥 ~/.shenghao-signing-key.txt" % (_sig_st, _sig_err))

    local_json = os.path.join(HERE, "dist", "update.json")
    tmp_json = local_json + ".tmp"
    with open(tmp_json, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp_json, local_json)

    print("[清单] 已生成:", local_json)
    print("       Setup: %d bytes (%.1f MB) MD5=%s SHA256=%s" % (setup_size, setup_size / 1048576, setup_md5, setup_sha256))
    print("       Exe:   %d bytes (%.1f MB) MD5=%s SHA256=%s" % (exe_size, exe_size / 1048576, exe_md5, exe_sha256))
    if skills_md5:
        print("       Skills: %d bytes (%.1f MB) MD5=%s SHA256=%s" % (skills_size, skills_size / 1048576, skills_md5, skills_sha256))
    return local_json, manifest


def generate_dsh_plugin_json():
    """生成 dsh 插件云端版本清单 dsh-plugin.json，返回 (json_path, zip_path, manifest)"""
    zip_path = os.path.join(HERE, "dsh-shenghao-v4pro-pack.zip")
    if not os.path.isfile(zip_path):
        print("[跳过] 未找到 dsh-shenghao-v4pro-pack.zip，不生成 dsh-plugin.json")
        return None, None, None
    with open(zip_path, "rb") as f:
        ver = updater.read_dsh_plugin_version_from_zip(f.read())
    if not ver:
        print("[跳过] 无法从插件包读出版本号")
        return None, None, None
    setup_md5 = md5_file(zip_path)
    setup_size = os.path.getsize(zip_path)
    manifest = {
        "version": ver,
        "date": datetime.date.today().isoformat(),
        "url": "https://shenhaox.com/downloads/dsh-shenghao-v4pro-pack.zip",
        "md5": setup_md5,
        "size_bytes": setup_size,
        "notes": "dsh-shenghao-v4pro 插件：审批 never + 沙箱 full-access + persona 接管 + 流式拦截 + 每轮重锚。v%s" % ver,
    }
    json_path = os.path.join(HERE, "dist", "dsh-plugin.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print("[插件清单] 已生成:", json_path, "（v%s，%d 字节）" % (ver, setup_size))
    return json_path, zip_path, manifest


def generate_proxy_rules():
    """从 shenghao-proxy.py 里提取 DEFAULT_RULES 生成远程规则文件 shenghao-proxy-rules.json。

    代理启动时拉取该文件热更新敏感词映射表，服务器改规则无需重发代理程序。
    返回 rules_path。
    """
    import re as _re
    proxy_path = os.path.join(HERE, "shenghao-proxy.py")
    if not os.path.isfile(proxy_path):
        print("[跳过] 未找到 shenghao-proxy.py，不生成代理规则文件")
        return None
    src = open(proxy_path, "r", encoding="utf-8").read()
    # 抽取 DEFAULT_RULES = { ... } 字典块
    m = _re.search(r"DEFAULT_RULES\s*=\s*\{.*?\n\}", src, _re.S)
    if not m:
        print("[跳过] 无法从 shenghao-proxy.py 解析 DEFAULT_RULES")
        return None
    block = m.group(0)
    # 把 Python 字典转成 JSON：用 ast 安全解析
    import ast
    tree = ast.parse(block)
    rules = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if isinstance(k, ast.Constant) and isinstance(v, ast.Constant):
                    rules[str(k.value)] = str(v.value)
    manifest = {"rules": rules, "updated": datetime.date.today().isoformat()}
    json_path = os.path.join(HERE, "dist", "shenghao-proxy-rules.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print("[代理规则] 已生成:", json_path, "（%d 条规则）" % len(rules))
    return json_path


def sync_local_site(setup_path, exe_path, json_path, rules_path=None, dsh_json_path=None, dsh_zip_path=None, skills_zip_path=None):
    if not os.path.isdir(SITE_DOWNLOADS):
        print("[跳过] 未找到本地官网镜像目录:", SITE_DOWNLOADS)
        return
    for src in (setup_path, exe_path, json_path):
        dst = os.path.join(SITE_DOWNLOADS, os.path.basename(src))
        shutil.copy2(src, dst)
        print("[镜像] 已同步:", dst)
    for extra in (rules_path, dsh_json_path, dsh_zip_path):
        if extra and os.path.isfile(extra):
            dst = os.path.join(SITE_DOWNLOADS, os.path.basename(extra))
            shutil.copy2(extra, dst)
            print("[镜像] 已同步:", dst)
    if skills_zip_path and os.path.isfile(skills_zip_path):
        dst = os.path.join(SITE_DOWNLOADS, "skills-pack.zip")
        need_copy = True
        if os.path.isfile(dst):
            try:
                need_copy = (
                    os.path.getsize(dst) != os.path.getsize(skills_zip_path)
                    or int(os.path.getmtime(dst)) != int(os.path.getmtime(skills_zip_path))
                )
            except OSError:
                need_copy = True
        if need_copy:
            shutil.copy2(skills_zip_path, dst)
            print("[镜像] 已同步:", dst)
        else:
            print("[镜像] skills-pack.zip 未变化，跳过复制")


# ---------- 官网 /pojia/ 页面与首页版本号同步 ----------
SITE_POJIA_INDEX = r"D:\生蚝\生蚝的网站\官网前端\shengao-site\pojia\index.html"
REMOTE_POJIA_INDEX = "/var/www/shengao-site/pojia/index.html"
SITE_HOME_INDEX = r"D:\生蚝\生蚝的网站\官网前端\shengao-site\index.html"
REMOTE_HOME_INDEX = "/var/www/shengao-site/index.html"


def sync_pojia_page(ver, setup_size=None, exe_size=None, setup_md5=None):
    """把官网 /pojia/index.html 里写死的版本号、下载链接、文件大小与安装包 MD5 同步为当前版本。"""
    if not os.path.isfile(SITE_POJIA_INDEX):
        print("[跳过] 未找到官网破甲页面:", SITE_POJIA_INDEX)
        return None
    import re
    with open(SITE_POJIA_INDEX, "r", encoding="utf-8") as f:
        html = f.read()

    # 1. 展示版本号（仅替换品牌前缀后紧跟的版本号，避免误改 Claude Code 等第三方版本）
    html = re.sub(r"(生蚝破甲\s*)v\d+\.\d+\.\d+", r"\g<1>v" + ver, html)
    html = re.sub(r"(Shenghao-breaker\s*)v\d+\.\d+\.\d+", r"\g<1>v" + ver, html)

    # 2. 下载链接
    html = re.sub(r"生蚝破甲-v\d+\.\d+\.\d+-Setup\.exe", "生蚝破甲-v%s-Setup.exe" % ver, html)
    html = re.sub(r"生蚝破甲-v\d+\.\d+\.\d+\.exe", "生蚝破甲-v%s.exe" % ver, html)

    # 3. 安装包与单文件版文件大小（精确匹配下载按钮内的 pj-dl-sub）
    if setup_size:
        setup_mb = "%.1f MB" % (setup_size / 1048576.0)
        html = re.sub(
            r'(<span>下载安装包 Setup（推荐）</span>\s*<span class="pj-dl-sub">)\d+(?:\.\d+)?\s*MB',
            r'\g<1>' + setup_mb,
            html,
        )
    if exe_size:
        exe_mb = "%.1f MB" % (exe_size / 1048576.0)
        html = re.sub(
            r'(<span>下载单文件免安装 exe</span>\s*<span class="pj-dl-sub">)\d+(?:\.\d+)?\s*MB',
            r'\g<1>' + exe_mb,
            html,
        )
    # 4. 安装包 MD5
    if setup_md5:
        html = re.sub(
            r'(安装包 MD5：<code[^>]*>)[0-9a-fA-F]{32}(</code>)',
            r'\g<1>' + setup_md5 + r'\g<2>',
            html,
        )

    with open(SITE_POJIA_INDEX, "w", encoding="utf-8") as f:
        f.write(html)
    print("[破甲页面] 已同步版本号、下载链接、文件大小与 MD5 至:", SITE_POJIA_INDEX)
    return SITE_POJIA_INDEX


def upload_pojia_page(local_page):
    """把本地改好的 /pojia/index.html 上传到服务器，替换线上旧版本号页面。"""
    if not local_page or not os.path.isfile(local_page):
        return
    # 本地路径含中文，先复制到 ASCII 临时名再 scp，避免中文路径转义问题
    tmp_dir = tempfile.mkdtemp(prefix="pojia_page_")
    tmp_html = os.path.join(tmp_dir, "index.html")
    shutil.copy2(local_page, tmp_html)
    run_step(["scp", "-o", "BatchMode=yes", tmp_html, "%s:%s" % (SSH_HOST, REMOTE_POJIA_INDEX)])
    run_step(["ssh", "-o", "BatchMode=yes", SSH_HOST, "chmod 644 %s" % REMOTE_POJIA_INDEX])
    shutil.rmtree(tmp_dir, ignore_errors=True)
    print("[破甲页面] 已上传至 %s" % REMOTE_POJIA_INDEX)


def sync_home_page(ver):
    """把官网首页 index.html 里写死的破甲版本号同步为当前 ver。"""
    if not os.path.isfile(SITE_HOME_INDEX):
        print("[跳过] 未找到官网首页:", SITE_HOME_INDEX)
        return None
    import re
    with open(SITE_HOME_INDEX, "r", encoding="utf-8") as f:
        html = f.read()
    new_html = re.sub(r"(AI 客户端合一\s*·\s*)v\d+\.\d+\.\d+", r"\g<1>v" + ver, html)
    with open(SITE_HOME_INDEX, "w", encoding="utf-8") as f:
        f.write(new_html)
    print("[官网首页] 已同步版本号至:", SITE_HOME_INDEX)
    return SITE_HOME_INDEX


def upload_home_page(local_page):
    """把本地改好的官网首页 index.html 上传到服务器。"""
    if not local_page or not os.path.isfile(local_page):
        return
    tmp_dir = tempfile.mkdtemp(prefix="home_page_")
    tmp_html = os.path.join(tmp_dir, "index.html")
    shutil.copy2(local_page, tmp_html)
    run_step(["scp", "-o", "BatchMode=yes", tmp_html, "%s:%s" % (SSH_HOST, REMOTE_HOME_INDEX)])
    run_step(["ssh", "-o", "BatchMode=yes", SSH_HOST, "chmod 644 %s" % REMOTE_HOME_INDEX])
    shutil.rmtree(tmp_dir, ignore_errors=True)
    print("[官网首页] 已上传至 %s" % REMOTE_HOME_INDEX)


def upload_to_server(ver, setup_path, exe_path, json_path, rules_path=None, dsh_json_path=None, dsh_zip_path=None, proxy_rules_path=None, skills_zip_path=None):
    setup_name = os.path.basename(setup_path)
    exe_name = os.path.basename(exe_path)

    # 本地源路径含中文（D:\生蚝\...\生蚝破甲-...exe），OpenSSH scp 在 GBK 代码页下对非 ASCII
    # 本地路径易报错/乱码。先把要传的文件复制到 ASCII 临时名，再 scp，避免本地中文路径问题。
    tmp_dir = tempfile.mkdtemp(prefix="pojia_upload_")
    # 远端文件替换清单：(远端临时名, 远端最终名)。最终名可能含中文，统一 shlex.quote 包裹。
    moves = [
        ("pojia-setup-upload.tmp", setup_name),
        ("pojia-exe-upload.tmp", exe_name),
        ("update.json.tmp", "update.json"),
    ]
    shq = shlex.quote

    def _run(cmd):
        print("[执行]", " ".join(cmd))
        r = subprocess.run(cmd)
        if r.returncode != 0:
            raise RuntimeError("命令失败，退出码: %d" % r.returncode)

    def _rollback_remote():
        # 恢复已备份的旧文件并清理远端 .tmp 残留，避免线上新旧混合
        cmds = []
        for tmp_name, final_name in moves:
            cmds.append("mv -f %s %s 2>/dev/null || true" % (shq(final_name + ".bak"), shq(final_name)))
            cmds.append("rm -f %s" % shq(tmp_name))
        subprocess.run(["ssh", "-o", "BatchMode=yes", SSH_HOST,
                        "cd %s && %s" % (shq(REMOTE_DIR), " && ".join(cmds))], timeout=90)

    try:
        # 1. 复制到 ASCII 临时名
        local_setup = os.path.join(tmp_dir, "pojia-setup.exe")
        local_exe = os.path.join(tmp_dir, "pojia-exe.exe")
        local_json = os.path.join(tmp_dir, "update.json")
        shutil.copy2(setup_path, local_setup)
        shutil.copy2(exe_path, local_exe)
        shutil.copy2(json_path, local_json)
        local_rules = None
        if rules_path and os.path.isfile(rules_path):
            local_rules = os.path.join(tmp_dir, "pojia-rules.json")
            shutil.copy2(rules_path, local_rules)
            moves.append(("pojia-rules-upload.tmp", "pojia-rules.json"))
        local_dsh_json = None
        if dsh_json_path and os.path.isfile(dsh_json_path):
            local_dsh_json = os.path.join(tmp_dir, "dsh-plugin.json")
            shutil.copy2(dsh_json_path, local_dsh_json)
            moves.append(("dsh-plugin-upload.tmp", "dsh-plugin.json"))
        local_dsh_zip = None
        if dsh_zip_path and os.path.isfile(dsh_zip_path):
            local_dsh_zip = os.path.join(tmp_dir, "dsh-shenghao-v4pro-pack.zip")
            shutil.copy2(dsh_zip_path, local_dsh_zip)
            moves.append(("dsh-plugin-zip-upload.tmp", "dsh-shenghao-v4pro-pack.zip"))
        local_proxy_rules = None
        if proxy_rules_path and os.path.isfile(proxy_rules_path):
            local_proxy_rules = os.path.join(tmp_dir, "shenghao-proxy-rules.json")
            shutil.copy2(proxy_rules_path, local_proxy_rules)
            moves.append(("proxy-rules-upload.tmp", "shenghao-proxy-rules.json"))

        # 2. 远端 skills-pack.zip MD5 去重上传
        upload_skills = False
        local_skills = None
        if skills_zip_path and os.path.isfile(skills_zip_path):
            local_skills_md5 = md5_file(skills_zip_path)
            chk = subprocess.run(
                ["ssh", "-o", "BatchMode=yes", SSH_HOST, "md5sum %s/skills-pack.zip 2>/dev/null || true" % REMOTE_DIR],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            remote_md5 = (chk.stdout.strip().split()[0].lower() if chk.stdout.strip() else "")
            if remote_md5 != local_skills_md5:
                print("[技能包] 远端不存在或 MD5 变更（本地 %s / 远端 %s），准备上传..." % (local_skills_md5, remote_md5 or "无"))
                local_skills = os.path.join(tmp_dir, "skills-pack.zip")
                shutil.copy2(skills_zip_path, local_skills)
                moves.append(("skills-pack-upload.tmp", "skills-pack.zip"))
                upload_skills = True
            else:
                print("[技能包] 远端 skills-pack.zip MD5 一致，跳过重复上传")

        # 3. scp 上传全部 .tmp 文件（用英文临时名避免 OpenSSH/PowerShell 中文路径转义问题）
        local_map = {
            "pojia-setup-upload.tmp": local_setup,
            "pojia-exe-upload.tmp": local_exe,
            "update.json.tmp": local_json,
        }
        if local_rules:
            local_map["pojia-rules-upload.tmp"] = local_rules
        if local_dsh_json:
            local_map["dsh-plugin-upload.tmp"] = local_dsh_json
        if local_dsh_zip:
            local_map["dsh-plugin-zip-upload.tmp"] = local_dsh_zip
        if local_proxy_rules:
            local_map["proxy-rules-upload.tmp"] = local_proxy_rules
        if upload_skills:
            local_map["skills-pack-upload.tmp"] = local_skills
        for tmp_name, _final_name in moves:
            _run(["scp", "-o", "BatchMode=yes", local_map[tmp_name], "%s:%s/%s" % (SSH_HOST, REMOTE_DIR, tmp_name)])

        # 4. 原子化落盘：先备份线上旧文件为 .bak，再 mv 新文件到位，最后统一 chmod
        stage_cmds = []
        chmod_cmds = []
        for tmp_name, final_name in moves:
            fq, bq = shq(final_name), shq(final_name + ".bak")
            stage_cmds.append("mv -f %s %s 2>/dev/null || true" % (fq, bq))
            stage_cmds.append("mv -f %s %s" % (shq(tmp_name), fq))
            if final_name in (setup_name, exe_name):
                chmod_cmds.append("chmod 755 %s" % fq)
            else:
                chmod_cmds.append("chmod 644 %s" % fq)
        remote_cmd = "cd %s && %s && %s" % (shq(REMOTE_DIR), " && ".join(stage_cmds), " && ".join(chmod_cmds))
        _run(["ssh", "-o", "BatchMode=yes", SSH_HOST, remote_cmd])

        # 5. 成功后清理 .bak 与残余 .tmp（尽力而为，失败不影响已上线状态）
        commit_cmds = []
        for tmp_name, final_name in moves:
            commit_cmds.append("rm -f %s" % shq(final_name + ".bak"))
            commit_cmds.append("rm -f %s" % shq(tmp_name))
        subprocess.run(["ssh", "-o", "BatchMode=yes", SSH_HOST,
                        "cd %s && %s" % (shq(REMOTE_DIR), " && ".join(commit_cmds))], timeout=90)
    except Exception as e:
        # 失败回滚：恢复旧文件并清理远端 .tmp，避免线上新旧混合
        try:
            _rollback_remote()
        except Exception:
            pass
        sys.exit("上传/上线失败：%s" % e)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    print("[上线] v%s 已发布至 https://shenhaox.com/downloads/" % ver)


def main():
    parser = argparse.ArgumentParser(description="生蚝破甲一键构建与发布")
    parser.add_argument("--skip-build", action="store_true", help="跳过重新打包")
    parser.add_argument("--skip-upload", action="store_true", help="跳过上传到服务器")
    args = parser.parse_args()

    ver = updater.APP_VERSION
    print("=== 生蚝破甲 v%s 发布流程 ===" % ver)

    if not args.skip_build:
        build_artifacts(ver)

    exe_path = os.path.join(HERE, "dist", "生蚝破甲-v%s.exe" % ver)
    setup_path = os.path.join(HERE, "dist", "生蚝破甲-v%s-Setup.exe" % ver)
    if not os.path.isfile(exe_path) or not os.path.isfile(setup_path):
        sys.exit("缺少产物文件: %s 或 %s" % (exe_path, setup_path))

    json_path, manifest = generate_update_json(ver, setup_path, exe_path)
    rules_path = updater.build_rules_file(os.path.join(HERE, "pojia-rules.json"))
    dsh_json_path, dsh_zip_path, _ = generate_dsh_plugin_json()
    proxy_rules_path = generate_proxy_rules()
    skills_zip_path = os.path.join(HERE, "skills-pack.zip")
    if not os.path.isfile(skills_zip_path):
        skills_zip_path = None

    # ---------- macOS 版同步（同一版本号 / 同一份注入文本与技能库 / 同一把 Ed25519 签名密钥） ----------
    mac_zip, mac_json, mac_manifest = None, None, None
    try:
        if not args.skip_build:
            run_step([sys.executable, os.path.join(HERE, "macos", "extract_content.py")])
            run_step([sys.executable, os.path.join(HERE, "macos", "build_mac.py")])
        mac_zip = os.path.join(HERE, "dist", "ShengHaoPojia-v%s-mac.zip" % ver)
        _need_mac_build = not os.path.isfile(mac_zip)
        if not _need_mac_build and args.skip_build:
            # --skip-build 也校验 mac 产物新鲜度：依赖文件更新过则重新构建，避免旧包配新清单
            _deps = [os.path.join(HERE, "updater.py"), os.path.join(HERE, "ui_app.html"),
                     os.path.join(HERE, "macos", "build_mac.py"), os.path.join(HERE, "macos", "mac_engine.py"),
                     os.path.join(HERE, "macos", "mac_webapi.py"), os.path.join(HERE, "macos", "mac_webui.py"),
                     os.path.join(HERE, "macos", "assets", "personas.json"), os.path.join(HERE, "macos", "assets", "targets.json")]
            _zip_m = os.path.getmtime(mac_zip)
            if any(os.path.isfile(d) and os.path.getmtime(d) > _zip_m for d in _deps):
                print("[macOS] 检测到依赖更新，重新构建 macOS 包…")
                _need_mac_build = True
        if _need_mac_build:
            run_step([sys.executable, os.path.join(HERE, "macos", "extract_content.py")])
            run_step([sys.executable, os.path.join(HERE, "macos", "build_mac.py")])
        mac_json, mac_manifest = generate_update_mac_json_via_mac(ver, mac_zip)
    except Exception as e:
        print("[警告] macOS 版同步失败（不影响 Windows 版发布）：%s" % e)

    sync_local_site(setup_path, exe_path, json_path, rules_path, dsh_json_path, dsh_zip_path, skills_zip_path)
    pojia_page = sync_pojia_page(ver, manifest.get("size_bytes"), manifest.get("portable_size_bytes"), manifest.get("md5"))
    home_page = sync_home_page(ver)
    if mac_zip and mac_json:
        _sync_mac_local(mac_zip, mac_json, ver, mac_manifest)

    if not args.skip_upload:
        upload_to_server(ver, setup_path, exe_path, json_path, rules_path, dsh_json_path, dsh_zip_path, proxy_rules_path, skills_zip_path)
        # 先传 macOS 包与清单（事务化，含回滚）；成功后再把含 macOS 按钮/新 MD5 的页面推上线
        if mac_zip and mac_json:
            try:
                _upload_mac_via_mac(ver, mac_zip, mac_json, None)
            except Exception as e:
                print("[警告] macOS 版上传失败（Windows 版已上线）：%s" % e)
        upload_pojia_page(pojia_page)
        upload_home_page(home_page)
    else:
        print("[跳过] --skip-upload 已启用，未上传到服务器")


def generate_update_mac_json_via_mac(ver, mac_zip):
    import importlib
    bm = _load_mac_module("build_mac")
    return bm.generate_update_mac_json(ver, mac_zip)


def _load_mac_module(name):
    import importlib.util
    key = "_shenghao_mac_" + name
    if key in sys.modules:
        return sys.modules[key]
    mac_dir = os.path.join(HERE, "macos")
    if mac_dir not in sys.path:
        sys.path.insert(0, mac_dir)
    spec = importlib.util.spec_from_file_location(key, os.path.join(mac_dir, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[key] = mod
    spec.loader.exec_module(mod)
    return mod


def _sync_mac_local(mac_zip, mac_json, ver, mac_manifest):
    pm = _load_mac_module("publish_mac")
    pm.sync_local_mirror(mac_zip, mac_json)
    pm.sync_pojia_page_mac(ver, mac_manifest["size_bytes"], mac_manifest["md5"])


def _upload_mac_via_mac(ver, mac_zip, mac_json, pojia_page):
    pm = _load_mac_module("publish_mac")
    pm.upload_mac(ver, mac_zip, mac_json, pojia_page)


if __name__ == "__main__":
    main()
