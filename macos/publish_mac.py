#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生蚝破甲 macOS 版 · 一键发布（构建 → 签名清单 → 同步官网镜像 → 上传线上 → 校验）

用法：
    python macos/publish_mac.py                # 全流程（构建 .app zip + update-mac.json + 上传）
    python macos/publish_mac.py --skip-build   # 跳过构建，仅重新生成清单/同步/上传
    python macos/publish_mac.py --skip-upload  # 仅本地构建、镜像与页面同步

与 Windows 版 publish_release.py 共用：
  - updater.APP_VERSION / LOCAL_CHANGELOG / MANIFEST_PUBKEY_B64
  - publish_release.sign_manifest（同一把 Ed25519 私钥 ~/.shenghao-signing-key.txt）
  - 同一 SSH 主机与远端目录、同一本地官网镜像目录、同一 pojia 页面
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _p in (HERE, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import build_mac as B  # noqa: E402
import publish_release as PR  # noqa: E402
import updater  # noqa: E402

MAC_URL_BASE = "https://shenhaox.com/downloads/"


def _md5(path):
    return B._md5(path)


def sync_local_mirror(zip_path, json_path):
    os.makedirs(PR.SITE_DOWNLOADS, exist_ok=True)
    for src in (zip_path, json_path):
        dst = os.path.join(PR.SITE_DOWNLOADS, os.path.basename(src))
        if os.path.isfile(dst) and os.path.getsize(dst) == os.path.getsize(src) and _md5(dst) == _md5(src):
            print("[镜像] 已是最新，跳过:", dst)
            continue
        tmp = dst + ".tmp"
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
        print("[镜像] 已同步:", dst)


def sync_pojia_page_mac(ver, zip_size, zip_md5):
    """在 /pojia/index.html 首屏与底部下载区各加一个 macOS 下载按钮（幂等），并标注跨平台。"""
    page = PR.SITE_POJIA_INDEX
    if not os.path.isfile(page):
        print("[跳过] 未找到破甲页面:", page)
        return None
    with open(page, "r", encoding="utf-8") as f:
        html = f.read()
    mb = "%.1f MB" % (zip_size / 1048576.0)
    zip_name = "ShengHaoPojia-v%s-mac.zip" % ver

    # 先清掉旧的 macOS 按钮，再确定性插入（保证重复执行结果一致、不重复）
    html = re.sub(r'\s*<a class="pj-dl-secondary pj-dl-mac"[^>]*>.*?</a>', '', html, flags=re.S)

    def _mac_btn(indent):
        return (indent + '<a class="pj-dl-secondary pj-dl-mac" href="../downloads/%s" download>'
                '<span>下载 macOS 版（.app）</span>'
                '<span class="pj-dl-sub">%s · macOS 11+</span>'
                '</a>' % (zip_name, mb))

    # 1) 底部下载区：exe 按钮（pj-dl-sub 仅大小）后紧跟 </div></div>
    bottom_pat = re.compile(
        r'(<a class="pj-dl-secondary" href="\.\./downloads/生蚝破甲-v\d+\.\d+\.\d+\.exe" download>\s*'
        r'<span>下载单文件免安装 exe</span>\s*<span class="pj-dl-sub">[^<]*</span>\s*</a>)(\s*</div>\s*</div>)'
    )
    html, n = bottom_pat.subn(lambda m: m.group(1) + "\n                " + _mac_btn("") + m.group(2), html, count=1)
    if n != 1:
        raise RuntimeError("破甲页面底部下载区未匹配到 exe 按钮，无法插入 macOS 下载按钮（页面结构变化？）")
    print("[破甲页面] 底部下载区插入 macOS 按钮: True")

    # 2) 首屏下载区：exe 按钮后紧跟 /rank/ 按钮
    hero_pat = re.compile(
        r'(<a class="pj-dl-secondary" href="\.\./downloads/生蚝破甲-v\d+\.\d+\.\d+\.exe" download>.*?</a>)(\s*<a class="pj-dl-secondary" href="/rank/">)',
        re.S,
    )
    html, n = hero_pat.subn(lambda m: m.group(1) + "\n              " + _mac_btn("") + m.group(2), html, count=1)
    if n != 1:
        raise RuntimeError("破甲页面首屏下载区未匹配到 exe 按钮，无法插入 macOS 下载按钮（页面结构变化？）")
    print("[破甲页面] 首屏下载区插入 macOS 按钮: True")

    # 3) 平台说明与 MD5
    html = html.replace("支持 Windows 10 / 11（64 位）· 免费免登录", "支持 Windows 10 / 11（64 位）与 macOS 11+ · 免费免登录")
    if "macOS 版 ZIP MD5" not in html:
        html = html.replace(
            "安装包 MD5：<code style=\"font-family:Consolas,monospace;font-size:11.5px;color:#334155\">",
            "Windows 安装包 MD5：<code style=\"font-family:Consolas,monospace;font-size:11.5px;color:#334155\">",
        )
        html = html.replace(
            "</code>\n            </div>\n\n            <div class=\"pj-client-pills\"",
            "</code> · macOS 版 ZIP MD5：<code style=\"font-family:Consolas,monospace;font-size:11.5px;color:#334155\">" + zip_md5 + "</code>\n            </div>\n\n            <div class=\"pj-client-pills\"",
        )
    else:
        html = re.sub(r"(macOS 版 ZIP MD5：<code[^>]*>)[0-9a-fA-F]{32}(</code>)", r"\g<1>" + zip_md5 + r"\g<2>", html)

    # 4) 页面底部版本更新日志数据（与 updater.LOCAL_CHANGELOG 同步）
    try:
        data_js = json.dumps(updater.merge_changelogs([], updater.LOCAL_CHANGELOG), ensure_ascii=False)
        html = re.sub(r"renderChangelog\(\[.*?\]\);", lambda _m: "renderChangelog(%s);" % data_js,
                      html, count=1, flags=re.S)
    except Exception as e:
        print("[破甲页面] 更新日志同步失败（忽略）：%s" % e)
    with open(page, "w", encoding="utf-8") as f:
        f.write(html)
    print("[破甲页面] 已同步 macOS 下载按钮与 MD5:", page)
    return page


def upload_mac(ver, zip_path, json_path, page_path=None):
    """事务化上传：先传 .tmp → 远端保留 .bak 替换并校验 zip/json 双 MD5 → 全部通过才删 .bak；失败回滚。"""
    zip_name = os.path.basename(zip_path)
    json_name = "update-mac.json"
    shq = PR.shlex.quote
    remote_dir = PR.REMOTE_DIR
    tmp_dir = tempfile.mkdtemp(prefix="pojia_mac_upload_")
    page_remote = PR.REMOTE_POJIA_INDEX
    page_tmp = page_remote + ".shx_tmp"
    page_bak = page_remote + ".shx_bak"
    page_staged = False
    swapped = False

    def _run(cmd):
        print("[执行]", " ".join(cmd))
        r = subprocess.run(cmd)
        if r.returncode != 0:
            raise RuntimeError("命令失败，退出码: %d" % r.returncode)

    def _ssh(script):
        return subprocess.run(["ssh", "-o", "BatchMode=yes", PR.SSH_HOST, script],
                              capture_output=True, text=True, encoding="utf-8", errors="replace")

    try:
        local_zip = os.path.join(tmp_dir, "mac-zip-upload.tmp")
        local_json = os.path.join(tmp_dir, "update-mac-upload.tmp")
        shutil.copy2(zip_path, local_zip)
        shutil.copy2(json_path, local_json)
        _run(["scp", "-o", "BatchMode=yes", local_zip, "%s:%s/mac-zip-upload.tmp" % (PR.SSH_HOST, remote_dir)])
        _run(["scp", "-o", "BatchMode=yes", local_json, "%s:%s/update-mac-upload.tmp" % (PR.SSH_HOST, remote_dir)])
        if page_path and os.path.isfile(page_path):
            local_page = os.path.join(tmp_dir, "index.html")
            shutil.copy2(page_path, local_page)
            _run(["scp", "-o", "BatchMode=yes", local_page, "%s:%s" % (PR.SSH_HOST, page_tmp)])
            page_staged = True

        fq_zip, fq_json = shq(zip_name), shq(json_name)
        remote_cmd = (
            "cd %s && "
            "([ -f %s ] && cp -p %s %s || true) && ([ -f %s ] && cp -p %s %s || true) && "
            "mv -f mac-zip-upload.tmp %s && mv -f update-mac-upload.tmp %s && chmod 644 %s %s"
            % (shq(remote_dir), fq_zip, fq_zip, shq(zip_name + ".bak"),
               fq_json, fq_json, shq(json_name + ".bak"), fq_zip, fq_json, fq_zip, fq_json)
        )
        r = _ssh(remote_cmd)
        if r.returncode != 0:
            raise RuntimeError("远端替换失败：%s %s" % (r.stdout[-300:], r.stderr[-300:]))
        swapped = True

        # 校验 zip + json 双 MD5
        local_md5_zip, local_md5_json = _md5(zip_path), _md5(json_path)
        chk = _ssh("md5sum %s/%s %s/%s" % (shq(remote_dir), fq_zip, shq(remote_dir), fq_json))
        got = {}
        for line in (chk.stdout or "").splitlines():
            parts = line.strip().split()
            if len(parts) >= 2:
                got[os.path.basename(parts[-1])] = parts[0].lower()
        if got.get(zip_name) != local_md5_zip:
            raise RuntimeError("远端 zip MD5 不一致：本地 %s / 远端 %s" % (local_md5_zip, got.get(zip_name)))
        if got.get(json_name) != local_md5_json:
            raise RuntimeError("远端 update-mac.json MD5 不一致：本地 %s / 远端 %s" % (local_md5_json, got.get(json_name)))

        if page_staged:
            r = _ssh("([ -f %s ] && cp -p %s %s || true) && mv -f %s %s && chmod 644 %s"
                     % (shq(page_remote), shq(page_remote), shq(page_bak), shq(page_tmp), shq(page_remote), shq(page_remote)))
            if r.returncode != 0:
                raise RuntimeError("页面替换失败：%s %s" % (r.stdout[-300:], r.stderr[-300:]))

        # 全部成功：清理 .bak
        _ssh("cd %s && rm -f %s %s; rm -f %s" % (shq(remote_dir), shq(zip_name + ".bak"), shq(json_name + ".bak"),
                                                 shq(page_bak) if page_staged else "/nonexistent-shx-bak"))
    except Exception as e:
        # 回滚：恢复备份的 zip/json 与页面
        try:
            rb = ("cd %s && "
                  "(([ -f %s ] && mv -f %s %s) || rm -f %s) && "
                  "(([ -f %s ] && mv -f %s %s) || rm -f %s); "
                  "rm -f mac-zip-upload.tmp update-mac-upload.tmp %s"
                  % (shq(remote_dir), shq(zip_name + ".bak"), shq(zip_name + ".bak"), fq_zip, fq_zip,
                     shq(json_name + ".bak"), shq(json_name + ".bak"), fq_json, fq_json, shq(page_tmp)))
            if page_staged:
                rb += "; ([ -f %s ] && mv -f %s %s) || true" % (shq(page_bak), shq(page_bak), shq(page_remote))
            _ssh(rb)
        except Exception:
            pass
        sys.exit("macOS 版上传失败（已回滚）：%s" % e)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    print("[上线] macOS v%s 已发布至 %s%s" % (ver, MAC_URL_BASE, zip_name))


def main():
    ap = argparse.ArgumentParser(description="生蚝破甲 macOS 版一键发布")
    ap.add_argument("--skip-build", action="store_true", help="跳过 .app/zip 构建")
    ap.add_argument("--skip-upload", action="store_true", help="不上传服务器")
    args = ap.parse_args()
    ver = updater.APP_VERSION
    print("=== 生蚝破甲 macOS v%s 发布流程 ===" % ver)

    zip_path = os.path.join(ROOT, "dist", "ShengHaoPojia-v%s-mac.zip" % ver)
    json_path = os.path.join(ROOT, "dist", "update-mac.json")
    manifest = None
    if not args.skip_build:
        res = B.build(ver)
        zip_path, json_path, manifest = res["zip"], res["json"], res["manifest"]
    elif not os.path.isfile(zip_path):
        sys.exit("缺少产物: %s" % zip_path)

    # 用现有 zip 重新生成签名清单（--skip-build 时确保清单与 zip 对齐）
    if manifest is None:
        json_path, manifest = B.generate_update_mac_json(ver, zip_path)

    sync_local_mirror(zip_path, json_path)
    page = sync_pojia_page_mac(ver, manifest["size_bytes"], manifest["md5"])
    if not args.skip_upload:
        upload_mac(ver, zip_path, json_path, page)
    else:
        print("[跳过] --skip-upload 已启用，未上传服务器")
    print("[完成] macOS v%s：zip=%s (%d B) MD5=%s SHA256=%s" % (
        ver, os.path.basename(zip_path), manifest["size_bytes"], manifest["md5"], manifest["sha256"]))


if __name__ == "__main__":
    main()
