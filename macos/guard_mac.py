#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生蚝破甲 macOS · 自愈守护（launchd 触发，等价 Windows 守护计划任务）

用法：
    python3 guard_mac.py --once            # 巡检一次（默认）
    python3 guard_mac.py --install         # 安装 launchd 守护（RunAtLoad + 每 6 小时）
    python3 guard_mac.py --uninstall       # 卸载守护
"""
import argparse
import json
import os
import plistlib
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import mac_engine as E  # noqa: E402

GUARD_DIR = os.path.expanduser("~/.shenghao-guard-mac")
LOG_FILE = os.path.join(GUARD_DIR, "guard.log")
LOCK_FILE = os.path.join(GUARD_DIR, "guard.lock")
PLIST = os.path.expanduser("~/Library/LaunchAgents/com.shenghao.pojia.guard.plist")
LABEL = "com.shenghao.pojia.guard"


def log(level, seat, detail):
    try:
        os.makedirs(GUARD_DIR, exist_ok=True)
        # 日志轮转：>1MB 保留最近 500 行（临时文件 + os.replace 原子替换）
        try:
            if os.path.isfile(LOG_FILE) and os.path.getsize(LOG_FILE) > 1048576:
                with open(LOG_FILE, "r", encoding="utf-8", errors="replace") as rf:
                    lines = rf.read().splitlines()[-500:]
                tmp = LOG_FILE + ".tmp.%d" % os.getpid()
                with open(tmp, "w", encoding="utf-8") as wf:
                    wf.write("\n".join(lines) + "\n")
                os.replace(tmp, LOG_FILE)
        except OSError:
            pass
        line = "%s | %-4s | %-10s | %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), level, seat, detail)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def _lock():
    os.makedirs(GUARD_DIR, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            return True
        except FileExistsError:
            # 超过 1 小时的僵尸锁直接清理
            try:
                if time.time() - os.path.getmtime(LOCK_FILE) > 3600:
                    os.remove(LOCK_FILE)
                    continue
            except OSError:
                pass
            return False
    return False


def _unlock():
    try:
        os.remove(LOCK_FILE)
    except OSError:
        pass


def guard_pass(verbose=True):
    if not _lock():
        if verbose:
            print("[SKIP] 另一个守护进程正在运行")
        return {"ok": 0, "healed": 0, "bad": 0, "skip": 0}
    summary = {"ok": 0, "healed": 0, "bad": 0, "skip": 0}
    try:
        if verbose:
            print("============================================")
            print("  生蚝破甲 macOS · 守护自愈（launchd）")
            print("  版本: %s" % E.PERSONAS.get("version", ""))
            print("============================================")
        for key in E.all_keys():
            try:
                inst, inj, home = E.seat_status(key)
            except Exception as e:
                summary["bad"] += 1
                log("ERR", key, str(e))
                continue
            if not inst:
                summary["skip"] += 1
                if verbose:
                    print("  [SKIP] %-12s 未安装" % key)
                continue
            if inj:
                E._mark_state(key, home, True)
                summary["ok"] += 1
                if verbose:
                    print("  [OK] %-12s 注入完好" % key)
                log("OK", key, "完好")
                continue
            if not E.was_injected(key):
                summary["skip"] += 1
                if verbose:
                    print("  [SKIP] %-12s 已安装但未注入（无状态锚点，不自动注入）" % key)
                log("SKIP", key, "已安装但未注入")
                continue
            if verbose:
                print("  [BAD] %-12s 注入失效，触发自愈重注..." % key)
            log("BAD", key, "注入失效，触发自愈")
            try:
                res = E.inject_seat(key)
            except Exception as e:
                res = "ERR %s" % e
            inst2, inj2, home2 = E.seat_status(key)
            if inj2:
                summary["healed"] += 1
                summary["ok"] += 1
                if verbose:
                    print("  [OK] %-12s 自愈后复查通过（%s）" % (key, res))
                log("OK", key, "自愈后复查通过")
            else:
                summary["bad"] += 1
                if verbose:
                    print("  [BAD] %-12s 自愈失败（%s）" % (key, res))
                log("BAD", key, "自愈失败：" + str(res))
        if verbose:
            print("")
            print("  汇总: OK=%d  自愈=%d  BAD=%d  SKIP=%d" % (summary["ok"], summary["healed"], summary["bad"], summary["skip"]))
        return summary
    finally:
        _unlock()


def _program_args():
    """返回 (可执行, 参数列表) — 打包 app 用自身 --guard；源码运行用 python3 guard_mac.py。"""
    if getattr(sys, "frozen", False):
        return sys.executable, [sys.executable, "--guard"]
    return sys.executable, [sys.executable, os.path.join(HERE, "guard_mac.py"), "--once"]


def install_launchd():
    os.makedirs(os.path.dirname(PLIST), exist_ok=True)
    exe, args = _program_args()
    payload = {
        "Label": LABEL,
        "ProgramArguments": args,
        "RunAtLoad": True,
        "StartInterval": 6 * 3600,
        "StandardOutPath": os.path.join(GUARD_DIR, "launchd.out.log"),
        "StandardErrorPath": os.path.join(GUARD_DIR, "launchd.err.log"),
    }
    os.makedirs(GUARD_DIR, exist_ok=True)
    with open(PLIST, "wb") as f:
        plistlib.dump(payload, f)
    try:
        subprocess.run(["launchctl", "bootout", "gui/%d" % os.getuid(), PLIST], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass
    try:
        r = subprocess.run(["launchctl", "bootstrap", "gui/%d" % os.getuid(), PLIST], check=False,
                           capture_output=True, text=True)
        ok = (r.returncode == 0)
    except Exception as e:
        return False, "launchctl bootstrap 失败：%s（plist 已写入 %s）" % (e, PLIST)
    if not ok:
        # 老系统回退 load
        subprocess.run(["launchctl", "load", "-w", PLIST], check=False)
    return True, "已安装 launchd 守护：%s（登录自启 + 每 6 小时巡检）" % LABEL


def uninstall_launchd():
    try:
        subprocess.run(["launchctl", "bootout", "gui/%d" % os.getuid(), PLIST], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass
    try:
        subprocess.run(["launchctl", "unload", "-w", PLIST], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass
    try:
        if os.path.exists(PLIST):
            os.remove(PLIST)
    except OSError:
        pass
    return True, "已卸载 launchd 守护"


def main():
    ap = argparse.ArgumentParser(description="生蚝破甲 macOS 守护")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--guard", action="store_true", help="兼容入口：等同 --once")
    ap.add_argument("--install", action="store_true")
    ap.add_argument("--uninstall", action="store_true")
    args = ap.parse_args()
    if args.install:
        ok, msg = install_launchd()
        print(("[OK] " if ok else "[ERR] ") + msg)
        return 0 if ok else 1
    if args.uninstall:
        ok, msg = uninstall_launchd()
        print(("[OK] " if ok else "[ERR] ") + msg)
        return 0 if ok else 1
    guard_pass(verbose=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
