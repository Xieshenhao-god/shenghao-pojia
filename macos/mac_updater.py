# -*- coding: utf-8 -*-
"""生蚝破甲 macOS 版 · 更新器（与 Windows 版共用 updater.py 的 Ed25519 验签 / 哈希 / TLS 白名单）

更新清单：https://shenhaox.com/downloads/update-mac.json
结构（与 Windows update.json 同 schema 子集 + sig）：
  { "version","date","url","md5","sha256","size_bytes","notes","changelog","sig_alg","sig" }
签名对象与 Windows 完全一致：updater.canonical_manifest_bytes(manifest)
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))


def _add_root():
    for base in (os.environ.get("SHENGHAO_APP_ROOT", ""), HERE, os.path.dirname(HERE)):
        if base and base not in sys.path:
            sys.path.insert(0, base)


def _root():
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(HERE) if os.path.isdir(os.path.join(os.path.dirname(HERE), "macos")) else HERE


if _root() not in sys.path:
    sys.path.insert(0, _root())
import updater  # noqa: E402

MAC_MANIFEST_URL = "https://shenhaox.com/downloads/update-mac.json"


def check_mac_update(current=None, url=MAC_MANIFEST_URL, timeout=15):
    current = current or updater.APP_VERSION
    res = {
        "has_update": False, "latest": current, "current": current, "date": "", "url": "",
        "md5": "", "sha256": "", "size_bytes": 0, "notes": "",
        "changelog": updater.merge_changelogs([], updater.LOCAL_CHANGELOG),
        "sig_status": "", "error": "", "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    try:
        info = updater._fetch_json(url, timeout=timeout)
    except Exception as e:
        res["error"] = "无法连接更新服务器：%s" % e
        return res
    if not isinstance(info, dict):
        res["error"] = "更新清单格式无效"
        return res
    # 与 Windows 同一套 Ed25519 验签策略（fail-closed）
    sig_status, sig_err = updater.verify_manifest_signature(info)
    res["sig_status"] = sig_status
    if sig_status == "invalid":
        res["error"] = "更新清单验签失败：%s" % sig_err
        return res
    plat = str(info.get("platform", "") or "").strip().lower()
    if plat and plat != "macos":
        res["error"] = "更新清单平台不匹配（期望 macos，实际 %s）" % plat
        return res
    latest = str(info.get("version", "")).strip().lstrip("vV")
    if not latest:
        res["error"] = "更新清单缺少 version 字段"
        return res
    dl_url = str(info.get("url", "")).strip()
    if dl_url:
        ok, uerr = updater.validate_download_url(dl_url)
        if not ok:
            res["error"] = "更新清单下载地址被拒绝：%s" % uerr
            return res
    res["latest"] = latest
    res["date"] = str(info.get("date", "")).strip()
    res["url"] = dl_url
    res["md5"] = str(info.get("md5", "")).strip().lower()
    res["sha256"] = str(info.get("sha256", "")).strip().lower()
    try:
        res["size_bytes"] = int(info.get("size_bytes") or 0)
    except (TypeError, ValueError):
        res["size_bytes"] = 0
    res["notes"] = str(info.get("notes", "")).strip()
    res["force"] = bool(info.get("force"))
    res["min_os"] = str(info.get("min_os", "") or "").strip()
    if isinstance(info.get("changelog"), list):
        res["changelog"] = updater.merge_changelogs(info["changelog"], updater.LOCAL_CHANGELOG)
    # macOS 版本门槛：清单声明 11.0+ 而本机更低时拒绝
    if sys.platform == "darwin":
        try:
            import platform as _plat
            rel = _plat.mac_ver()[0] or ""
            major = int(rel.split(".")[0]) if rel else 0
            if major and res["min_os"].startswith("11") and major < 11:
                res["error"] = "当前系统 macOS %s 低于更新要求（macOS 11+）" % rel
                return res
        except Exception:
            pass
    res["has_update"] = updater.version_gt(latest, current)
    return res


def download_update_mac(url, dest_dir=None, expected_md5="", expected_sha256="", progress_cb=None, cancel_event=None, timeout=60, expected_size=0):
    """下载 macOS 更新包，强制 https 白名单 + 哈希校验（可选字节数校验）。返回 (path, err)。"""
    try:
        url = updater.encode_url(url)
    except Exception:
        pass
    ok, err = updater.validate_download_url(url)
    if not ok:
        return None, "下载地址被拒绝：%s" % err
    if not expected_md5 and not expected_sha256:
        return None, "更新清单缺少校验值（MD5/SHA-256），已拒绝下载"
    own_dir = False
    if not dest_dir:
        dest_dir = tempfile.mkdtemp(prefix="shx_mac_upd_")
        own_dir = True
    name = urllib.parse.unquote(os.path.basename(url.split("?")[0])) or "ShengHaoPojia-mac.zip"
    path = os.path.join(dest_dir, name)
    req = urllib.request.Request(url, headers={"User-Agent": "ShengHaoPojia-Mac/%s" % updater.APP_VERSION})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=updater._ssl_context()) as resp, open(path, "wb") as f:
            total = 0
            try:
                total_hint = int(resp.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                total_hint = 0
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("用户已取消下载")
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                total += len(chunk)
                if progress_cb:
                    progress_cb(total, total_hint)
    except Exception as e:
        _rm_quiet(path)
        if own_dir:
            shutil.rmtree(dest_dir, ignore_errors=True)
        return None, "下载失败：%s" % e
    if expected_size and int(expected_size) > 0:
        try:
            if os.path.getsize(path) != int(expected_size):
                _rm_quiet(path)
                if own_dir:
                    shutil.rmtree(dest_dir, ignore_errors=True)
                return None, "更新包大小不符：期望 %d 字节，实际 %d 字节" % (int(expected_size), os.path.getsize(path))
        except OSError:
            pass
    hok, herr = updater._verify_file_hash(path, expected_md5, expected_sha256)
    if not hok:
        _rm_quiet(path)
        if own_dir:
            shutil.rmtree(dest_dir, ignore_errors=True)
        return None, "更新包校验失败：%s" % herr
    return path, ""


def _rm_quiet(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _app_target_dir():
    """优先安装到 /Applications（可写时），否则 ~/Applications。"""
    for d in ("/Applications", os.path.expanduser("~/Applications")):
        try:
            if os.path.isdir(d) and os.access(d, os.W_OK):
                return d
        except Exception:
            pass
    d = os.path.expanduser("~/Applications")
    os.makedirs(d, exist_ok=True)
    return d


def install_mac_update(path, log=print):
    """安装已校验的更新包（.zip 内含 .app 或 .dmg）。返回 (ok, msg)。"""
    if os.name != "posix" or sys.platform != "darwin":
        return False, "仅 macOS 支持安装 .app 更新（当前平台：%s）" % sys.platform
    target_dir = _app_target_dir()
    workdir = tempfile.mkdtemp(prefix="shx_mac_install_")
    mnt = None
    try:
        low = path.lower()
        if low.endswith(".dmg"):
            mnt = os.path.join(workdir, "mnt")
            os.makedirs(mnt, exist_ok=True)
            subprocess.run(["hdiutil", "attach", "-nobrowse", "-quiet", "-mountpoint", mnt, path], check=True)
            apps = [os.path.join(mnt, n) for n in os.listdir(mnt) if n.endswith(".app")]
            if not apps:
                return False, "dmg 中未找到 .app"
            src_app = apps[0]
        elif low.endswith(".zip"):
            subprocess.run(["ditto", "-x", "-k", path, workdir], check=True)
            apps = []
            for root, dirs, _files in os.walk(workdir):
                for d in list(dirs):
                    if d.endswith(".app"):
                        apps.append(os.path.join(root, d))
                        dirs.remove(d)
            if not apps:
                return False, "zip 中未找到 .app"
            src_app = apps[0]
        else:
            return False, "不支持的更新包类型：%s" % os.path.basename(path)
        name = os.path.basename(src_app.rstrip("/"))
        dst = os.path.join(target_dir, name)
        old = dst + ".old"
        # 先请求退出正在运行的旧实例，避免替换运行中 bundle 与双实例
        try:
            if log:
                log("正在请求退出旧版应用…")
            subprocess.run(["osascript", "-e", 'tell application "%s" to quit' % os.path.splitext(name)[0]],
                           capture_output=True, timeout=8, check=False)
            time.sleep(0.6)
            subprocess.run(["pkill", "-f", os.path.join(dst, "Contents", "MacOS")], check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(0.3)
        except Exception:
            pass
        if os.path.exists(old):
            shutil.rmtree(old, ignore_errors=True)
        if os.path.exists(dst):
            os.replace(dst, old)
        try:
            subprocess.run(["ditto", src_app, dst], check=True)
        except Exception:
            if os.path.exists(old) and not os.path.exists(dst):
                os.replace(old, dst)
            raise
        # 确保启动器可执行（历史上 zip 权限丢失过）并清隔离；存在 codesign 时补 ad-hoc 签名
        try:
            for fn in os.listdir(os.path.join(dst, "Contents", "MacOS")):
                os.chmod(os.path.join(dst, "Contents", "MacOS", fn), 0o755)
        except OSError:
            pass
        subprocess.run(["xattr", "-cr", dst], check=False)
        if shutil.which("codesign"):
            subprocess.run(["codesign", "--force", "--deep", "--sign", "-", dst], check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        shutil.rmtree(old, ignore_errors=True)
        try:
            subprocess.Popen(["open", dst])
        except Exception:
            pass
        return True, "已安装新版并启动：%s" % dst
    except Exception as e:
        return False, "安装更新失败：%s" % e
    finally:
        if mnt:
            try:
                subprocess.run(["hdiutil", "detach", mnt, "-force", "-quiet"], check=False,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                pass
            mnt = None
        shutil.rmtree(workdir, ignore_errors=True)
        # 清理下载更新包的临时目录（shx_mac_upd_*）
        try:
            parent = os.path.dirname(os.path.abspath(path))
            if os.path.basename(parent).startswith("shx_mac_upd_"):
                shutil.rmtree(parent, ignore_errors=True)
        except Exception:
            pass
