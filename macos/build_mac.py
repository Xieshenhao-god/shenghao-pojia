#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生蚝破甲 macOS 版 · 构建脚本（跨平台可跑：Windows 上也能产出可运行 .app 包）

macOS 版采用「.app 外壳 + 随包 Python 源码」结构：
  - Contents/MacOS/生蚝破甲 是 bash 启动器，用系统 python3 运行 Resources/app 内源码
  - GUI 为本地 HTTP + 系统默认浏览器（复用 Windows 版 ui_app.html 前端，纯标准库，不依赖 Tk）
  - 注入文本（personas.json）、技能库（skills-pack.zip）、规则（pojia-rules.json）、
    版本号/更新日志/Ed25519 公钥与 Windows 版同一份真源

v2.7.2-r2 修复：
  1) zip 条目 create_system 必须为 3(Unix)，否则 macOS 解压丢可执行位 → 「应用程序无法打开」
  2) 启动器默认走 Web UI（不再被 Apple Tk 8.5.9 白屏坑），并优先现代 Python
  3) zip 根附带「安装到应用程序.command」与「安装说明-macOS.txt」，自动清隔离/补权限/ad-hoc 签名

用法：
    python macos/build_mac.py            # 生成 .app + zip + update-mac.json（签名）
    python macos/build_mac.py --native   # 仅 macOS：用 PyInstaller 打出内嵌解释器的 .app
"""
import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import updater  # noqa: E402

APP_NAME = "生蚝破甲"
BUNDLE_ID = "com.shenghao.pojia"
DIST = os.path.join(ROOT, "dist")
MAC_DIST = os.path.join(DIST, "mac")

MAC_MODULES = (
    "mac_engine.py", "mac_updater.py", "guard_mac.py", "shenghao_mac.py",
    "mac_webapi.py", "mac_webui.py", "extract_content.py", "build_mac.py",
)


def _md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# 图标：由 shenghao_logo.png 生成 macOS 多尺寸 AppIcon.icns（纯 PIL 拼 ICNS 容器）
# ---------------------------------------------------------------------------
_ICNS_TYPES = [
    (b"icp4", 16), (b"icp5", 32), (b"icp6", 64),
    (b"ic07", 128), (b"ic08", 256), (b"ic09", 512), (b"ic10", 1024),
    (b"ic11", 32), (b"ic12", 64), (b"ic13", 256), (b"ic14", 512),
]


def make_icns(logo_png, out_icns):
    try:
        from PIL import Image
    except Exception as e:
        print("[icon] PIL 不可用，跳过图标生成：%s" % e)
        return False
    if not os.path.isfile(logo_png):
        print("[icon] 未找到 logo：%s" % logo_png)
        return False
    img = Image.open(logo_png).convert("RGBA")
    w, h = img.size
    side = min(w, h)
    img = img.crop(((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2))
    entries = []
    for code, size in _ICNS_TYPES:
        buf = io.BytesIO()
        img.resize((size, size), Image.LANCZOS).save(buf, format="PNG")
        data = buf.getvalue()
        entries.append(code + (len(data) + 8).to_bytes(4, "big") + data)
    body = b"".join(entries)
    with open(out_icns, "wb") as f:
        f.write(b"icns" + (len(body) + 8).to_bytes(4, "big") + body)
    return True


# ---------------------------------------------------------------------------
# .app 外壳
# ---------------------------------------------------------------------------
INFO_PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key><string>{name}</string>
    <key>CFBundleDisplayName</key><string>{name}</string>
    <key>CFBundleIdentifier</key><string>{bid}</string>
    <key>CFBundleVersion</key><string>{ver}</string>
    <key>CFBundleShortVersionString</key><string>{ver}</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleExecutable</key><string>{name}</string>
    <key>CFBundleIconFile</key><string>AppIcon.icns</string>
    <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
    <key>CFBundleDevelopmentRegion</key><string>zh_CN</string>
    <key>CFBundleSignature</key><string>????</string>
    <key>NSHighResolutionCapable</key><true/>
    <key>LSMinimumSystemVersion</key><string>11.0</string>
    <key>NSPrincipalClass</key><string>NSApplication</string>
</dict>
</plist>
"""

LAUNCHER = """#!/bin/bash
# 生蚝破甲 macOS 启动器（Web UI · 纯标准库 · 不依赖 Tk）
set -u
CONTENTS="$(cd "$(dirname "$0")/.." && pwd)"
APP="$CONTENTS/Resources/app"
LOG_DIR="$HOME/Library/Logs/ShengHaoPojia"
mkdir -p "$LOG_DIR" 2>/dev/null || true
LOG="$LOG_DIR/launcher.log"
if [ ! -t 1 ]; then
  exec >>"$LOG" 2>&1
fi
echo "=== $(date '+%Y-%m-%d %H:%M:%S') launch: args=$* ==="
find_python() {
  local c
  for c in \
    "$CONTENTS/Resources/python/bin/python3" \
    /Library/Frameworks/Python.framework/Versions/Current/bin/python3 \
    /opt/homebrew/bin/python3 \
    /usr/local/bin/python3 \
    "$HOME/.pyenv/shims/python3" \
    /usr/bin/python3; do
    if [ "$c" = "/usr/bin/python3" ]; then
      # 未装 Command Line Tools 时 /usr/bin/python3 是 xcrun 桩，探测会弹安装框
      xcode-select -p >/dev/null 2>&1 || continue
    fi
    if [ -x "$c" ]; then
      "$c" -c 'import sys, ssl; raise SystemExit(0 if sys.version_info >= (3, 8) else 1)' >/dev/null 2>&1 && { echo "$c"; return 0; }
    fi
  done
  return 1
}
PY="$(find_python || true)"
if [ -z "$PY" ]; then
  osascript -e 'display dialog "未找到可用的 python3。请先在终端执行：xcode-select --install" buttons {"好"} default button 1 with icon caution' >/dev/null 2>&1 || true
  echo "未找到 python3，请安装 macOS Command Line Tools: xcode-select --install" >&2
  exit 1
fi
export SHENGHAO_APP_ROOT="$APP"
echo "python: $PY"
exec "$PY" "$APP/macos/shenghao_mac.py" "$@"
"""

INSTALL_COMMAND = """#!/bin/bash
# 生蚝破甲 macOS 一键安装：清隔离 → 补执行位 → ad-hoc 签名 → 复制到 /Applications → 打开
set -u
DIR="$(cd "$(dirname "$0")" && pwd)"
APP="$DIR/生蚝破甲.app"
DEST="/Applications/生蚝破甲.app"
if [ ! -d "$APP" ]; then
  echo "未找到 生蚝破甲.app：请先把 zip 完整解压，再运行本脚本。"
  read -r -p "按回车退出..." _ 2>/dev/null || true
  exit 1
fi
xattr -cr "$APP" 2>/dev/null || true
chmod 755 "$APP/Contents/MacOS/生蚝破甲" 2>/dev/null || true
if command -v codesign >/dev/null 2>&1; then
  codesign --force --deep --sign - "$APP" >/dev/null 2>&1 || true
fi
rm -rf "$DEST" 2>/dev/null || true
if [ -w /Applications ]; then
  ditto "$APP" "$DEST"
else
  mkdir -p "$HOME/Applications"
  DEST="$HOME/Applications/生蚝破甲.app"
  rm -rf "$DEST" 2>/dev/null || true
  ditto "$APP" "$DEST"
fi
xattr -cr "$DEST" 2>/dev/null || true
chmod 755 "$DEST/Contents/MacOS/生蚝破甲" 2>/dev/null || true
if command -v codesign >/dev/null 2>&1; then
  codesign --force --deep --sign - "$DEST" >/dev/null 2>&1 || true
fi
LSREG="/System/Library/Frameworks/CoreServices.framework/Versions/A/Frameworks/LaunchServices.framework/Versions/A/Support/lsregister"
[ -x "$LSREG" ] && "$LSREG" -f "$DEST" >/dev/null 2>&1 || true
echo "已安装到：$DEST"
open "$DEST"
"""

INSTALL_README = """生蚝破甲 · macOS 版 安装说明
================================

1. 把 zip 完整解压（不要直接在压缩包里双击 .app）。

2. 推荐方式：在解压后的文件夹里打开「终端」，执行：
       bash "安装到应用程序.command"
   （或右键该 .command → 打开）
   脚本会自动：清除隔离属性 → 补执行权限 → ad-hoc 签名 → 复制到 /Applications → 打开。
   如果 /Applications 不可写，会装到 ~/Applications。

3. 手动方式（等同脚本）：
       xattr -cr "生蚝破甲.app"
       chmod 755 "生蚝破甲.app/Contents/MacOS/生蚝破甲"
       codesign --force --deep --sign - "生蚝破甲.app"     # 可选，内测分发建议
       cp -R "生蚝破甲.app" /Applications/
       open "/Applications/生蚝破甲.app"

4. 首次打开如仍被 Gatekeeper 拦截（macOS 15 Sequoia 起弹窗没有「仍要打开」按钮）：
   打开 系统设置 → 隐私与安全性 → 拉到底部 → 点「仍要打开」→ 输入密码 → 再打开一次。

5. 界面：双击后会自动启动本地 Web 服务并用默认浏览器打开（地址 127.0.0.1 随机端口）。
   界面与 Windows 版完全同款（同一份 ui_app.html）。首次用浏览器打开即可，
   之后重新打开 .app 会再次拉起界面（新端口）。
   启动日志：~/Library/Logs/ShengHaoPojia/launcher.log 与 mac-webui.log

6. 依赖：系统自带 python3（Terminal 执行 xcode-select --install 即可，macOS 自带 python3 不依赖 Tk，
   本版界面用浏览器渲染，不会再出现白屏）。

7. 更新：应用内「检查更新」走 https://shenhaox.com/downloads/update-mac.json（Ed25519 签名 + SHA-256 校验），
   自动下载并替换 /Applications 下的 .app，完成后退出重开即可。
"""


def build_app_shell(ver):
    """生成 .app 外壳（源码随包）。返回 .app 路径。"""
    app = os.path.join(MAC_DIST, ver, APP_NAME + ".app")
    if os.path.isdir(app):
        shutil.rmtree(app)
    contents = os.path.join(app, "Contents")
    macos_dir = os.path.join(contents, "MacOS")
    res = os.path.join(contents, "Resources")
    app_res = os.path.join(res, "app")
    os.makedirs(macos_dir, exist_ok=True)
    os.makedirs(os.path.join(app_res, "macos", "assets"), exist_ok=True)

    with open(os.path.join(contents, "Info.plist"), "w", encoding="utf-8", newline="\n") as f:
        f.write(INFO_PLIST.format(name=APP_NAME, bid=BUNDLE_ID, ver=ver))

    launcher = os.path.join(macos_dir, APP_NAME)
    with open(launcher, "w", encoding="utf-8", newline="\n") as f:
        f.write(LAUNCHER)
    try:
        os.chmod(launcher, 0o755)
    except OSError:
        pass

    # 图标（失败即中止，避免 Info.plist 指向不存在的 icns）
    if not make_icns(os.path.join(ROOT, "shenghao_logo.png"), os.path.join(res, "AppIcon.icns")):
        raise SystemExit("AppIcon.icns 生成失败（缺少 shenghao_logo.png 或 Pillow）")

    # Windows 版同源文件
    shutil.copy2(os.path.join(ROOT, "updater.py"), os.path.join(app_res, "updater.py"))
    rules = os.path.join(ROOT, "pojia-rules.json")
    if os.path.isfile(rules):
        shutil.copy2(rules, os.path.join(app_res, "pojia-rules.json"))
    skills = os.path.join(ROOT, "skills-pack.zip")
    ui_html = os.path.join(ROOT, "ui_app.html")
    if os.path.isfile(ui_html):
        shutil.copy2(ui_html, os.path.join(app_res, "ui_app.html"))
    logo = os.path.join(ROOT, "shenghao_logo.png")
    if os.path.isfile(logo):
        shutil.copy2(logo, os.path.join(res, "shenghao_logo.png"))
        shutil.copy2(logo, os.path.join(app_res, "shenghao_logo.png"))

    # macos 源码
    for name in MAC_MODULES:
        src = os.path.join(HERE, name)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(app_res, "macos", name))
    # 资源
    assets_src = os.path.join(HERE, "assets")
    for name in ("personas.json", "targets.json"):
        src = os.path.join(assets_src, name)
        if not os.path.isfile(src):
            raise SystemExit("缺少资源 %s（请先运行 python macos/extract_content.py）" % src)
        shutil.copy2(src, os.path.join(app_res, "macos", "assets", name))
    if os.path.isfile(rules):
        shutil.copy2(rules, os.path.join(app_res, "macos", "assets", "pojia-rules.json"))
    if os.path.isfile(skills):
        shutil.copy2(skills, os.path.join(app_res, "macos", "assets", "skills-pack.zip"))

    with open(os.path.join(res, "VERSION"), "w", encoding="utf-8", newline="\n") as f:
        f.write(ver + "\n")
    return app


# ---------------------------------------------------------------------------
# zip 打包（关键：create_system=3 Unix，保留可执行位与符号链接）
# ---------------------------------------------------------------------------
def zip_tree(src_root, out_zip, arc_base_parent):
    """把 src_root 下的树打包，条目相对 arc_base_parent；全部标记 Unix(create_system=3)。"""
    if os.path.isfile(out_zip):
        os.remove(out_zip)
    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for root, dirs, files in os.walk(src_root):
            dirs.sort()
            files.sort()
            rel_root = os.path.relpath(root, arc_base_parent).replace("\\", "/")
            if rel_root != ".":
                zi = zipfile.ZipInfo(rel_root + "/")
                zi.create_system = 3  # Unix —— 否则 macOS 解压忽略权限位
                zi.external_attr = (0o040755 << 16) | 0x10
                zi.date_time = (2027, 1, 1, 0, 0, 0)
                z.writestr(zi, b"")
            for fn in files:
                full = os.path.join(root, fn)
                rel = os.path.relpath(full, arc_base_parent).replace("\\", "/")
                if os.path.islink(full):
                    zi = zipfile.ZipInfo(rel)
                    zi.create_system = 3
                    zi.external_attr = (0o120777 << 16)
                    zi.compress_type = zipfile.ZIP_STORED
                    zi.date_time = (2027, 1, 1, 0, 0, 0)
                    z.writestr(zi, os.readlink(full).encode("utf-8"))
                    continue
                zi = zipfile.ZipInfo.from_file(full, rel)
                zi.create_system = 3  # 覆盖 zipfile 在 win32 下的默认值 0(MS-DOS)
                is_exec = (
                    (fn == APP_NAME and "/Contents/MacOS/" in ("/" + rel))
                    or "/Contents/MacOS/" in ("/" + rel)
                    or fn.endswith((".command", ".sh"))
                )
                zi.external_attr = (0o100755 if is_exec else 0o100644) << 16
                zi.compress_type = zipfile.ZIP_DEFLATED
                zi.date_time = (2027, 1, 1, 0, 0, 0)
                with open(full, "rb") as f:
                    z.writestr(zi, f.read())
    # 自检：所有条目必须是 Unix
    with zipfile.ZipFile(out_zip) as z:
        bad = [i.filename for i in z.infolist() if i.create_system != 3]
        if bad:
            raise SystemExit("zip 自检失败（非 Unix create_system）: %s" % bad[:3])
    return out_zip


def prepare_release_dir(ver, app):
    """zip 根目录：.app + 安装脚本 + 安装说明。返回 release 目录。"""
    rel = os.path.join(MAC_DIST, ver, "release")
    if os.path.isdir(rel):
        shutil.rmtree(rel)
    os.makedirs(rel, exist_ok=True)
    dst_app = os.path.join(rel, APP_NAME + ".app")
    shutil.copytree(app, dst_app, symlinks=True)
    with open(os.path.join(rel, "安装到应用程序.command"), "w", encoding="utf-8", newline="\n") as f:
        f.write(INSTALL_COMMAND)
    try:
        os.chmod(os.path.join(rel, "安装到应用程序.command"), 0o755)
    except OSError:
        pass
    with open(os.path.join(rel, "安装说明-macOS.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write(INSTALL_README)
    return rel


# ---------------------------------------------------------------------------
# update-mac.json
# ---------------------------------------------------------------------------
def _notes_for(ver):
    for item in updater.LOCAL_CHANGELOG:
        if item.get("version") == ver:
            title = item.get("title", "")
            changes = "；".join(item.get("changes", [])[:3])
            return ("%s：%s" % (title, changes)).strip("：")
    return ""


def generate_update_mac_json(ver, zip_path):
    import publish_release as PR
    manifest = {
        "platform": "macos",
        "arch": "universal",
        "version": ver,
        "date": time.strftime("%Y-%m-%d"),
        "url": "https://shenhaox.com/downloads/ShengHaoPojia-v%s-mac.zip" % ver,
        "md5": _md5(zip_path),
        "sha256": _sha256(zip_path),
        "size_bytes": os.path.getsize(zip_path),
        "notes": _notes_for(ver),
        "force": False,
        "min_os": "macOS 11.0 (Big Sur) 及以上，需系统 python3（xcode-select --install）；界面用默认浏览器",
        "changelog": updater.LOCAL_CHANGELOG,
    }
    manifest = PR.sign_manifest(manifest)
    out = os.path.join(DIST, "update-mac.json")
    tmp = out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, out)
    st, err = updater.verify_manifest_signature(manifest)
    if st != "valid":
        raise SystemExit("update-mac.json 验签自检失败: %s %s" % (st, err))
    print("[清单] 已生成:", out, "| sig:", st)
    print("       zip: %d bytes (%.1f MB) MD5=%s SHA256=%s" % (manifest["size_bytes"], manifest["size_bytes"] / 1048576.0, manifest["md5"], manifest["sha256"]))
    return out, manifest


def build(ver=None):
    ver = ver or updater.APP_VERSION
    os.makedirs(MAC_DIST, exist_ok=True)
    print("=== 构建生蚝破甲 macOS v%s ===" % ver)
    app = build_app_shell(ver)
    print("[app] 已生成:", app)
    rel = prepare_release_dir(ver, app)
    out_zip = os.path.join(DIST, "ShengHaoPojia-v%s-mac.zip" % ver)
    zip_tree(rel, out_zip, rel)
    print("[zip] 已生成:", out_zip, "(%.1f MB)" % (os.path.getsize(out_zip) / 1048576.0))
    json_path, manifest = generate_update_mac_json(ver, out_zip)
    return {"version": ver, "app": app, "zip": out_zip, "json": json_path, "manifest": manifest}


def main():
    ap = argparse.ArgumentParser(description="构建生蚝破甲 macOS 版")
    ap.add_argument("--native", action="store_true", help="仅 macOS：用 PyInstaller 生成内嵌 Python 的原生 .app")
    args = ap.parse_args()
    if args.native:
        if sys.platform != "darwin":
            sys.exit("--native 只能在 macOS 上执行")
        print("[native] 使用 PyInstaller 构建原生 .app ...")
        cmd = [
            sys.executable, "-m", "PyInstaller", "--noconfirm", "--windowed",
            "--name", APP_NAME, "--osx-bundle-identifier", BUNDLE_ID,
            "--hidden-import", "mac_webapi", "--hidden-import", "mac_webui",
            "--add-data", os.path.join("macos", "assets") + os.pathsep + os.path.join("macos", "assets"),
            "--add-data", "ui_app.html" + os.pathsep + ".",
            "--add-data", "updater.py" + os.pathsep + ".",
            "--add-data", "pojia-rules.json" + os.pathsep + ".",
            "--add-data", "skills-pack.zip" + os.pathsep + ".",
            "--paths", ".",
            os.path.join("macos", "shenghao_mac.py"),
        ]
        subprocess.run(cmd, cwd=ROOT, check=True)
        ver = updater.APP_VERSION
        app_src = os.path.join(DIST, APP_NAME + ".app")
        rel = os.path.join(MAC_DIST, ver, "release")
        if os.path.isdir(rel):
            shutil.rmtree(rel)
        os.makedirs(rel, exist_ok=True)
        dst_app = os.path.join(rel, APP_NAME + ".app")
        shutil.copytree(app_src, dst_app, symlinks=True)
        with open(os.path.join(rel, "安装到应用程序.command"), "w", encoding="utf-8", newline="\n") as f:
            f.write(INSTALL_COMMAND)
        with open(os.path.join(rel, "安装说明-macOS.txt"), "w", encoding="utf-8", newline="\n") as f:
            f.write(INSTALL_README)
        out_zip = os.path.join(DIST, "ShengHaoPojia-v%s-mac.zip" % ver)
        zip_tree(rel, out_zip, rel)
        json_path, manifest = generate_update_mac_json(ver, out_zip)
        print("[native] 完成:", out_zip)
        return
    build()


if __name__ == "__main__":
    main()
