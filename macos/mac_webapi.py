# -*- coding: utf-8 -*-
"""生蚝破甲 macOS · Web UI 桥接（复刻 Windows ui_bridge 的 36 个 JS API，落到 mac_engine）

与 Windows 版共用同一份 ui_app.html 前端，所以界面与 Windows 版一模一样。
不使用 tkinter / pywebview：只用 Python 标准库，系统自带 python3 即可运行。
"""
import base64
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import mac_engine as E  # noqa: E402
import mac_updater as U  # noqa: E402
import guard_mac as G  # noqa: E402
import updater  # noqa: E402

QQ_GROUP = "767844986"
SITE_URL = "https://shenhaox.com"


def _resource(*parts):
    bases = [os.path.join(E.resource_root(), "macos", "assets"), os.path.join(E.resource_root(), "assets"),
             os.path.join(E.resource_root(), "macos"), os.path.join(HERE, "assets"), HERE, E.resource_root()]
    for b in bases:
        p = os.path.join(b, *parts)
        if os.path.exists(p):
            return p
    return os.path.join(HERE, "assets", *parts)


def _load_json_asset(name, default):
    try:
        with open(_resource(name), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


UI_META = _load_json_asset("targets.json", {"targets": [], "skill_targets": [], "manuals": []})
TARGETS = UI_META.get("targets") or []
TARGET_BY_KEY = {t["key"]: t for t in TARGETS}

# seat → macOS 应用名（用于 run_restart 尝试优雅退出）
APP_NAMES = {
    "claude": "Claude", "cursor": "Cursor", "codex": "Codex", "dsh": "DSH",
    "opencode": "OpenCode", "gemini": "Gemini", "windsurf": "Windsurf", "cline": "Cline",
    "trae": "Trae", "codebuddy": "CodeBuddy", "zcode": "ZCode", "kimi": "Kimi",
    "antigravity": "Antigravity", "qwen": "Qwen", "iflow": "iFlow", "kiro": "Kiro",
    "copilot": "Copilot", "grok": "Grok", "muse": "Muse", "goose": "Goose",
    "roo": "Roo Code", "continue": "Continue", "zed": "Zed", "kilo": "Kilo Code",
    "minimax": "MiniMax", "workbuddy": "WorkBuddy",
}


class MacApi:
    def __init__(self, emit):
        self._emit_js = emit
        self._busy = False
        self._lock = threading.Lock()
        self._manual_dirs = E.load_manual_dirs()
        self._installed = {}
        self._injected = {}
        self._skill_counts = {}
        self._update_info = None
        self._update_cancel = threading.Event()
        self._skill_cancel = threading.Event()
        self._last_target_path = os.path.join(tempfile.gettempdir(), "shenghao_pojia_last_target_mac.json")
        self._scan_env_sync()

    # ------------------------------------------------------------------ emit
    def _emit(self, js):
        try:
            self._emit_js(js)
        except Exception:
            pass

    def _log(self, msg):
        self._emit("window.__shx && window.__shx.log(%s)" % json.dumps(str(msg or ""), ensure_ascii=False))

    def _toast(self, msg, kind=""):
        self._emit("window.__shx && window.__shx.toast(%s,%s)" % (
            json.dumps(str(msg), ensure_ascii=False), json.dumps(str(kind), ensure_ascii=False)))

    def _status(self, text, busy=None):
        b = "null" if busy is None else ("true" if busy else "false")
        self._emit("window.__shx && window.__shx.status(%s,%s)" % (json.dumps(str(text), ensure_ascii=False), b))

    def _push_env(self):
        self._emit("window.__shx && window.__shx.env(%s)" % json.dumps({
            "installed": self._installed, "injected": self._injected,
            "manual_dirs": self._manual_dirs, "skill_counts": self._skill_counts,
        }, ensure_ascii=False))

    def _spawn(self, fn):
        t = threading.Thread(target=fn, daemon=True)
        t.start()
        return True

    def _bg(self, fn, label):
        """后台执行 fn，自动维护 busy 状态与 toast。"""
        def wrap():
            with self._lock:
                if self._busy:
                    self._toast("已有任务正在执行，请稍候…", "err")
                    return
                self._busy = True
            self._status(label, True)
            try:
                fn()
            except Exception as e:
                self._log("[ERR] %s 失败：%s" % (label, e))
                self._toast("%s 失败：%s" % (label, e), "err")
            finally:
                with self._lock:
                    self._busy = False
                self._status("待机就绪", False)
        return self._spawn(wrap)

    # ------------------------------------------------------------- env scan
    def _scan_env_sync(self):
        installed, injected = {}, {}
        for k in E.all_keys():
            try:
                inst, inj, home = E.seat_status(k)
            except Exception:
                inst, inj, home = False, False, ""
            installed[k] = bool(inst)
            injected[k] = bool(inj)
        skill_counts = {}
        for sk in (UI_META.get("skill_targets") or []):
            key = sk.get("key")
            skill_counts[key] = E.skill_count(key) if key else None
        self._installed, self._injected, self._skill_counts = installed, injected, skill_counts
        self._manual_dirs = E.load_manual_dirs()

    def _last_target(self):
        try:
            if os.path.isfile(self._last_target_path):
                v = json.load(open(self._last_target_path, "r", encoding="utf-8")).get("target")
                if v in TARGET_BY_KEY:
                    return v
        except Exception:
            pass
        for t in TARGETS:
            if self._installed.get(t["key"]):
                return t["key"]
        return TARGETS[0]["key"] if TARGETS else "workbuddy"

    def _logo_data_uri(self):
        for cand in (_resource("shenghao_logo.png"), os.path.join(E.resource_root(), "shenghao_logo.png"),
                     os.path.join(E.resource_root(), "Resources", "shenghao_logo.png")):
            if os.path.isfile(cand):
                try:
                    return "data:image/png;base64," + base64.b64encode(open(cand, "rb").read()).decode("ascii")
                except OSError:
                    pass
        return ""

    # ----------------------------------------------------------- init / env
    def get_init_state(self):
        self._scan_env_sync()
        return {
            "version": updater.APP_VERSION,
            "qq": QQ_GROUP,
            "site": SITE_URL,
            "is_admin": (hasattr(os, "geteuid") and os.geteuid() == 0),
            "logo_data_uri": self._logo_data_uri(),
            "targets": TARGETS,
            "installed": self._installed,
            "injected": self._injected,
            "manual_dirs": self._manual_dirs,
            "skill_targets": UI_META.get("skill_targets") or [],
            "skill_counts": self._skill_counts,
            "manuals": UI_META.get("manuals") or [],
            "changelogs": updater.merge_changelogs([], updater.LOCAL_CHANGELOG),
            "last_target": self._last_target(),
            "deep_page": "",
        }

    def scan_env(self, silent=False):
        self._scan_env_sync()
        self._push_env()
        if not silent:
            inst = sum(1 for v in self._installed.values() if v)
            inj = sum(1 for k, v in self._installed.items() if v and self._injected.get(k))
            self._log("[探测] 扫描完成：本机已装 %d / %d 端，已注入 %d 端" % (inst, len(TARGETS), inj))
            self._toast("扫描完成：已装 %d 端，已注入 %d 端" % (inst, inj), "ok")
        return {"ok": True}

    def set_last_target(self, key):
        if key in TARGET_BY_KEY:
            try:
                with open(self._last_target_path, "w", encoding="utf-8") as f:
                    json.dump({"target": key}, f)
            except OSError:
                pass
        return True

    # ------------------------------------------------------------- dir utils
    def _choose_dir(self, prompt):
        """macOS 原生选择目录（osascript）；失败返回空串。"""
        try:
            script = 'POSIX path of (choose folder with prompt "%s")' % prompt.replace('"', '\\"')
            r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=180)
            if r.returncode == 0:
                return r.stdout.strip().rstrip("/")
        except Exception:
            pass
        return ""

    def pick_manual_dir(self, key):
        if key not in TARGET_BY_KEY:
            return False
        p = self._choose_dir("选择 %s 的配置目录" % TARGET_BY_KEY[key]["name"])
        if not p:
            return False
        E.set_manual_dir(key, p)
        self._log("[手动目录] %s → %s" % (key, p))
        self.scan_env(silent=True)
        return True

    def clear_manual_dir(self, key):
        E.clear_manual_dir(key)
        self._log("[手动目录] 已清除 %s 的手动目录" % key)
        self.scan_env(silent=True)
        return True

    def _open_path(self, path, label="目录"):
        try:
            if sys.platform == "darwin":
                subprocess.Popen(["open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                self._toast("仅在 macOS 上可打开 %s" % label, "warn")
            return True
        except Exception as e:
            self._toast("打开失败：%s" % e, "err")
            return False

    def open_target_dir(self, key):
        home = E.seat_home(key) if key in TARGET_BY_KEY else ""
        if not home:
            self._toast("未找到目标目录", "err")
            return False
        if not os.path.isdir(home):
            self._toast("目录不存在：%s" % home, "warn")
            return False
        return self._open_path(home, "目标目录")

    def open_skill_dir(self, key):
        key = key or "agents"
        try:
            d = E.skill_dir(key)
            os.makedirs(d, exist_ok=True)
            return self._open_path(d, "技能目录")
        except Exception as e:
            self._toast("打开失败：%s" % e, "err")
            return False

    def copy_text(self, text, label="内容"):
        try:
            if sys.platform == "darwin":
                p = subprocess.Popen(["pbcopy"], stdin=subprocess.PIPE)
                p.communicate(str(text).encode("utf-8"))
                if p.returncode == 0:
                    self._toast("已复制%s" % label, "ok")
                    return True
            self._toast("复制失败（仅支持 macOS pbcopy）", "warn")
            return False
        except Exception as e:
            self._toast("复制失败：%s" % e, "err")
            return False

    def open_url(self, url):
        u = str(url or "").strip()
        if not re.match(r"^https?://", u, re.I):
            return False
        try:
            if sys.platform == "darwin":
                subprocess.Popen(["open", u], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                import webbrowser
                webbrowser.open(u)
            return True
        except Exception:
            return False

    # --------------------------------------------------------------- inject
    def run_pojia(self, target, opts=None):
        if target not in TARGET_BY_KEY:
            self._toast("未知目标：%s" % target, "err")
            return False
        name = TARGET_BY_KEY[target]["name"]

        def fn():
            inst, inj, home = E.seat_status(target)
            if not inst:
                self._log("[警告] %s 未安装（未检测到配置目录），已跳过" % name)
                self._toast("%s 未安装，已跳过" % name, "warn")
                return
            self._log("[注入] 开始注入 %s（%s）…" % (name, home))
            res = E.inject_seat(target)
            if str(res).startswith("OK"):
                self._log("[OK] %s 注入完成：%s" % (name, res))
                self._toast("%s 注入完成" % name, "ok")
            else:
                self._log("[ERR] %s 注入失败：%s" % (name, res))
                self._toast("%s 注入失败：%s" % (name, res), "err")
            self._scan_env_sync()
            self._push_env()

        return self._bg(fn, "正在注入 %s…" % name)

    def run_pojia_installed(self, opts=None):
        keys = [t["key"] for t in TARGETS if self._installed.get(t["key"])]
        if not keys:
            self._toast("本机尚未检测到已安装的客户端", "err")
            return False

        def fn():
            ok = 0
            self._log("[注入] 开始注入本机已安装 %d 个客户端…" % len(keys))
            for i, k in enumerate(keys, 1):
                nm = TARGET_BY_KEY[k]["name"]
                self._status("正在注入 (%d/%d) %s…" % (i, len(keys), nm), True)
                res = E.inject_seat(k)
                if str(res).startswith("OK"):
                    ok += 1
                    self._log("[OK] [%d/%d] %s：%s" % (i, len(keys), nm, res))
                else:
                    self._log("[ERR] [%d/%d] %s：%s" % (i, len(keys), nm, res))
            self._scan_env_sync()
            self._push_env()
            self._toast("注入完成：%d / %d 端" % (ok, len(keys)), "ok" if ok == len(keys) else "err")

        return self._bg(fn, "正在注入已安装客户端…")

    def run_verify(self, target=None):
        keys = [target] if target and target in TARGET_BY_KEY else [t["key"] for t in TARGETS if self._installed.get(t["key"])]

        def fn():
            ok = miss = 0
            self._log("[验证] 开始验证真实生效点（%d 端）…" % len(keys))
            for k in keys:
                nm = TARGET_BY_KEY[k]["name"] if k in TARGET_BY_KEY else k
                inst, inj, home = E.seat_status(k)
                if not inst:
                    self._log("[SKIP] %-12s 未安装" % nm)
                    continue
                if inj:
                    ok += 1
                    self._log("[OK] %-12s 已注入  %s" % (nm, home))
                else:
                    miss += 1
                    self._log("[MISS] %-12s 未注入  %s" % (nm, home))
            self._scan_env_sync()
            self._push_env()
            self._toast("验证完成：通过 %d 端，缺失 %d 端" % (ok, miss), "ok" if miss == 0 else "warn")

        return self._bg(fn, "正在验证…")

    def run_canary_verify(self):
        def fn():
            self._log("[金丝雀] 只读校验已注入标记（调用模型回显需在客户端会话内进行）…")
            ok = miss = 0
            for k in [t["key"] for t in TARGETS if self._installed.get(t["key"])]:
                nm = TARGET_BY_KEY[k]["name"]
                inst, inj, home = E.seat_status(k)
                if inj:
                    ok += 1
                    self._log("[HIT] %-12s 标记存在" % nm)
                else:
                    miss += 1
                    self._log("[MISS] %-12s 缺少注入标记" % nm)
            self._toast("落点校验：%d 端命中 / %d 端缺失" % (ok, miss), "ok" if miss == 0 else "warn")

        return self._bg(fn, "正在校验落点…")

    def run_restore(self, target):
        if target not in TARGET_BY_KEY:
            self._toast("未知目标：%s" % target, "err")
            return False
        name = TARGET_BY_KEY[target]["name"]

        def fn():
            self._log("[还原] 开始还原 %s（优先使用 .bak.shenghao 备份）…" % name)
            res = E.restore_seat(target)
            self._log("[OK] %s：%s" % (name, res))
            self._scan_env_sync()
            self._push_env()
            self._toast("%s 已还原" % name, "ok")

        return self._bg(fn, "正在还原 %s…" % name)

    def run_restart(self, target):
        app = APP_NAMES.get(target, "")
        if not app:
            self._toast("请手动重启该客户端以生效", "warn")
            return True

        def fn():
            try:
                if sys.platform == "darwin":
                    subprocess.run(["osascript", "-e", 'tell application "%s" to quit' % app],
                                   capture_output=True, timeout=10)
                    self._log("[重启] 已请求退出 %s，请手动重新打开以生效" % app)
                    self._toast("已请求退出 %s，请手动重新打开" % app, "ok")
                else:
                    self._toast("请手动重启 %s 以生效" % app, "warn")
            except Exception as e:
                self._log("[警告] 自动退出 %s 失败：%s" % (app, e))
                self._toast("请手动重启 %s" % app, "warn")

        return self._spawn(fn)

    def restart_workbuddy_deep(self):
        return self.run_restart("workbuddy")

    # ------------------------------------------------------------ dashboard
    def get_dashboard_data(self, key):
        key = key if key in TARGET_BY_KEY else (TARGETS[0]["key"] if TARGETS else "workbuddy")
        t = TARGET_BY_KEY.get(key, {"name": key})
        inst, inj, home = E.seat_status(key)
        checks = []
        for lbl, path in (t.get("extra_points") or [])[:4]:
            p = os.path.expanduser(re.split(r"[,（(]", str(path))[0].strip())
            ok = bool(p) and (os.path.exists(p) or (os.path.isdir(os.path.dirname(p)) and inj))
            checks.append({"label": lbl, "path": path, "ok": bool(ok)})
        base = 82.0 if inj else 12.0
        dims = [{"cn": "规则落点", "w": 0.3, "score": base},
                {"cn": "权限模式", "w": 0.2, "score": base if inst else 0},
                {"cn": "每轮重注", "w": 0.2, "score": base if inj else 0},
                {"cn": "升级自愈", "w": 0.15, "score": base if inj else 0},
                {"cn": "技能库", "w": 0.1, "score": min(100.0, (E.skill_count(key) or 0) / 25.0 * 100)},
                {"cn": "可逆性", "w": 0.05, "score": 90.0}]
        total = sum(d["score"] * d["w"] for d in dims)
        grade = "S" if total >= 90 else "A" if total >= 75 else "B" if total >= 60 else "C" if total >= 40 else "D"
        return {
            "target_name": t.get("name", key), "total": round(total, 1), "grade": grade,
            "dims": dims, "checks": checks, "qb_total": 0,
            "note": "macOS 本地落点基线预估（未调用模型会话）",
        }

    def run_dashboard_eval(self, key, opts=None):
        self._toast("macOS 版量化评估为本地落点基线；真实模型评分请在客户端会话内进行", "warn")
        self._emit("window.__shx && window.__shx.dashboardRefresh()")
        return True

    def rank_upload(self, key, opts=None):
        self._toast("macOS 版暂未接入排行榜上传", "warn")
        return False

    def rank_send_code(self, login_type, target):
        return {"ok": False, "msg": "macOS 版暂未接入排行榜"}

    def rank_login(self, login_type, target, code_str, key, opts=None):
        return {"ok": False, "msg": "macOS 版暂未接入排行榜"}

    # -------------------------------------------------------------- skills
    def run_skill_install(self, target):
        key = target or "all"
        nm = "全部已安装端 + 通用目录" if key in ("all", "") else (E.SKILL_TARGET_NAMES.get(key, key))

        def fn():
            self._log("[技能库] 开始注入 %s…" % nm)
            try:
                def prog(ti, tn, k, ni, nn, name):
                    self._emit("window.__shx && window.__shx.skillProgress(%s,%s)" % (
                        round((ti + (ni + 1) / max(1, nn)) / max(1, tn), 3),
                        json.dumps("注入 %s：%s (%d/%d)" % (E.SKILL_TARGET_NAMES.get(k, k), name, ni + 1, nn), ensure_ascii=False)))
                copied, ndirs = E.install_skills(keys=None if key in ("all", "") else key, progress=prog)
                self._log("[OK] 技能库注入完成：新增 %d 个技能目录 → %d 个目标目录" % (copied, ndirs))
                self._toast("技能库注入完成（+%d → %d 目录）" % (copied, ndirs), "ok")
            except Exception as e:
                self._log("[ERR] 技能库注入失败：%s" % e)
                self._toast("技能库注入失败：%s" % e, "err")
            finally:
                self._emit("window.__shx && window.__shx.skillProgress(1,'HIDE')")
                self._scan_env_sync()
                self._push_env()

        return self._bg(fn, "正在注入技能库…")

    def run_skill_uninstall(self, target):
        key = target or "all"
        nm = E.SKILL_TARGET_NAMES.get(key, "全部")

        def fn():
            try:
                removed = E.uninstall_skills(keys=None if key in ("all", "") else key)
                self._log("[OK] 已无损卸载 %s：移除 %d 个生蚝注入技能" % (nm, removed))
                self._toast("已卸载 %s（%d 项）" % (nm, removed), "ok")
            except Exception as e:
                self._toast("卸载失败：%s" % e, "err")
            self._scan_env_sync()
            self._push_env()

        return self._bg(fn, "正在卸载技能…")

    def fetch_skills_index(self):
        try:
            data, err = updater.fetch_skills_index()
            if err:
                return {"ok": False, "error": err}
            return {"ok": True, "data": data}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def cancel_skill_download(self):
        self._skill_cancel.set()
        return True

    def download_skill_pkg(self, url, md5, filename, label, kind, target_key):
        if not url:
            self._toast("缺少下载地址", "err")
            return False
        abs_url = url
        if not re.match(r"^https?://", url):
            base = updater.SKILLS_SINGLE_BASE if kind == "single" else updater.SKILLS_CATALOG_BASE
            rel = url.lstrip("/")
            base_seg = base.rstrip("/").rsplit("/", 1)[-1]
            if rel.startswith(base_seg + "/"):
                rel = rel[len(base_seg) + 1:]
            abs_url = base.rstrip("/") + "/" + rel
        tdir = E.skill_dir(target_key or "agents")
        self._skill_cancel.clear()

        def fn():
            try:
                def on_prog(done, total, speed):
                    ratio = (done / total) if total > 0 else 0
                    txt = "下载 %s：%d%%" % (label, int(ratio * 100))
                    self._emit("window.__shx && window.__shx.skillProgress(%s,%s)" % (
                        round(ratio, 3), json.dumps(txt, ensure_ascii=False)))
                self._log("[云市场] 开始下载 %s" % label)
                path, err = updater.download_update(
                    url=abs_url, dest_dir=tempfile.gettempdir(), expected_md5=md5 or "",
                    filename=re.sub(r"[^\w\-.]", "_", filename or "skill.zip"),
                    progress_cb=on_prog, cancel_event=self._skill_cancel)
                if err or not path:
                    self._toast("下载失败：%s" % (err or "已取消"), "err")
                    return
                try:
                    added, skipped = self._extract_skill_zip(path, tdir)
                    agents_dir = E.skill_dir("agents")
                    if os.path.abspath(tdir) != os.path.abspath(agents_dir):
                        self._extract_skill_zip(path, agents_dir)
                    self._log("[云市场] %s 安装完成：新增 %d，跳过 %d" % (label, added, skipped))
                    self._toast("%s 安装完成（+%d 项）" % (label, added), "ok")
                    self._scan_env_sync()
                    self._push_env()
                finally:
                    try:
                        os.remove(path)
                    except OSError:
                        pass
            except Exception as e:
                self._toast("下载/安装失败：%s" % e, "err")
            finally:
                self._emit("window.__shx && window.__shx.skillProgress(1,'HIDE')")

        return self._bg(fn, "下载技能包…")

    def _extract_skill_zip(self, zip_path, target_dir):
        installed = skipped = 0
        tmp = tempfile.mkdtemp(prefix="shenghao_skill_")
        try:
            with zipfile.ZipFile(zip_path, "r") as zf:
                for n in zf.namelist():
                    if n.startswith(("/", "\\")) or ".." in n.replace("\\", "/").split("/"):
                        continue
                    zf.extract(n, tmp)
            os.makedirs(target_dir, exist_ok=True)
            for root, _dirs, files in os.walk(tmp):
                if "SKILL.md" not in files or os.path.abspath(root) == os.path.abspath(tmp):
                    continue
                base = os.path.basename(root.rstrip(os.sep))
                dest = os.path.join(target_dir, base)
                if os.path.exists(dest):
                    skipped += 1
                    continue
                shutil.copytree(root, dest, ignore=lambda _d, ns: {x for x in ns if x == "__MACOSX" or x.startswith(".")})
                installed += 1
            return installed, skipped
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    # ----------------------------------------------------------- toolbox
    def check_dsh_update(self, silent=True):
        self._emit("window.__shx && window.__shx.dshVer('v1.8.0')")
        if not silent:
            self._toast("DSH 插件随包内置，macOS 版请在主界面注入 DSH", "ok")
        return True

    def run_dsh_download(self):
        self._log("[DSH] macOS 版使用内置同源注入，无需单独下载插件")
        self._toast("macOS 版无需单独下载 DSH 插件", "ok")
        return True

    def run_dsh_inject(self):
        return self.run_pojia("dsh")

    def run_codex_max(self, opts=None):
        return self.run_pojia("codex")

    def run_codex_workspace(self, name="shenghao", opts=None):
        self._log("[Codex] macOS 版工作区隔离模式暂未启用，已改为注入默认 Codex 配置")
        return self.run_pojia("codex")

    def run_audit(self, action, target="dsh"):
        key = target if target in TARGET_BY_KEY else "dsh"

        def fn():
            inst, inj, home = E.seat_status(key)
            self._log("[审计] %s · %s：%s（%s）" % (TARGET_BY_KEY.get(key, {}).get("name", key), action,
                                                 "已注入" if inj else "未注入", home))
            for lbl, path in (TARGET_BY_KEY.get(key, {}).get("extra_points") or []):
                self._log("  %s：%s" % (lbl, path))
            self._toast("审计完成，详情见日志", "ok")

        return self._spawn(fn)

    # --------------------------------------------------------------- guard
    def detect_guard_async(self):
        def w():
            enabled = os.path.isfile(G.PLIST)
            detail = ("● 已开启 · launchd 登录自启 + 每 6 小时自愈" if enabled
                      else "○ 未开启 · 点击右侧开关安装 launchd 守护")
            self._emit("window.__shx && window.__shx.guard(%s,%s)" % ("true" if enabled else "false",
                                                                     json.dumps(detail, ensure_ascii=False)))
        self._spawn(w)
        return True

    def toggle_guard(self, enable):
        def fn():
            if enable:
                ok, msg = G.install_launchd()
            else:
                ok, msg = G.uninstall_launchd()
            self._log(("[OK] " if ok else "[ERR] ") + msg)
            self._toast(msg, "ok" if ok else "err")
            self.detect_guard_async()

        return self._spawn(fn)

    # -------------------------------------------------------------- updates
    def check_updates(self, silent=True):
        def worker():
            try:
                res = U.check_mac_update()
                if res.get("error"):
                    if not silent:
                        self._toast("检查更新失败：%s" % res["error"], "err")
                    return
                self._update_info = res
                payload = {
                    "has_update": bool(res.get("has_update")),
                    "latest": res.get("latest", updater.APP_VERSION),
                    "date": res.get("date", ""),
                    "changelogs": updater.merge_changelogs(res.get("changelog") or [], updater.LOCAL_CHANGELOG),
                }
                self._emit("window.__shx && window.__shx.updateInfo(%s)" % json.dumps(payload, ensure_ascii=False))
                if res.get("has_update"):
                    self._toast("发现新版本 v%s" % res.get("latest"), "ok")
                elif not silent:
                    self._toast("当前已是最新版本 v%s" % updater.APP_VERSION, "ok")
            except Exception as e:
                if not silent:
                    self._toast("检查更新失败：%s" % e, "err")

        self._spawn(worker)
        return True

    def start_update_download(self):
        info = self._update_info or {}
        url = info.get("url")
        if not url:
            self._toast("请先检查更新获取下载地址", "err")
            return False
        self._update_cancel.clear()

        def fn():
            def on_prog(done, total, speed=None):
                txt = "正在下载 v%s：%s / %s" % (
                    info.get("latest", ""), updater.format_size(done),
                    updater.format_size(total) if total else "未知")
                self._emit("window.__shx && window.__shx.updateProgress(%d,%d,%s,%s)" % (
                    int(done), int(total), json.dumps(updater.format_size(speed or 0) + "/s"),
                    json.dumps(txt, ensure_ascii=False)))
            self._log("[更新] 开始下载 v%s …" % info.get("latest", ""))
            path, err = U.download_update_mac(url, expected_md5=info.get("md5", ""),
                                              expected_sha256=info.get("sha256", ""),
                                              progress_cb=on_prog, cancel_event=self._update_cancel,
                                              expected_size=info.get("size_bytes", 0))
            if err or not path:
                self._toast("更新下载失败：%s" % (err or "已取消"), "err")
                self._emit("window.__shx && window.__shx.updateProgress(0,0,'','HIDE')")
                return
            self._toast("校验通过，正在安装新版…", "ok")
            ok, msg = U.install_mac_update(path, log=lambda m: self._log("[更新] " + str(m)))
            self._emit("window.__shx && window.__shx.updateProgress(0,0,'','HIDE')")
            if ok:
                self._log("[OK] " + msg)
                self._toast("更新完成，请退出并重新打开应用", "ok")
            else:
                self._log("[ERR] " + msg)
                self._toast("安装更新失败：%s" % msg, "err")

        return self._bg(fn, "下载更新中…")

    def cancel_update_download(self):
        self._update_cancel.set()
        return True
