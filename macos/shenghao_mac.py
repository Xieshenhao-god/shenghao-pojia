#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生蚝破甲 macOS 版 · 图形控制台 + CLI

- 29 端一键注入 / 还原 / 验证，注入文本与 Windows 版同源（macos/assets/personas.json）
- 技能库：同一份 skills-pack.zip，装到 ~/.agents/skills 及各已安装客户端
- 更新：同一 APP_VERSION / 同一 LOCAL_CHANGELOG / 同一 Ed25519 公钥，走 update-mac.json
- 自愈：launchd（~/Library/LaunchAgents/com.shenghao.pojia.guard.plist）

CLI：
    python3 shenghao_mac.py --inject-all | --restore-all | --verify
    python3 shenghao_mac.py --install-skills | --check-update | --update
    python3 shenghao_mac.py --guard
无参数：启动本地 Web UI（系统默认浏览器打开与 Windows 版同一份 ui_app.html 前端）。
--tk  ：回退旧 tkinter 界面（仅现代 Tk >= 8.6 可用；Apple 自带 Tk 8.5 在 macOS 12+ 会白屏，已弃用）。
"""
import argparse
import os
import queue
import sys
import threading
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (HERE, os.path.dirname(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import mac_engine as E  # noqa: E402
import mac_updater as U  # noqa: E402
import guard_mac as G  # noqa: E402

try:
    import updater  # noqa: E402
    APP_VERSION = updater.APP_VERSION
except Exception:
    APP_VERSION = E.PERSONAS.get("version", "")


def cmd_inject_all(keys=None, log=print):
    ok = 0
    for k in (keys or E.all_keys()):
        inst, inj, home = E.seat_status(k)
        if not inst:
            log("  [SKIP] %-12s 未安装" % k)
            continue
        res = E.inject_seat(k)
        log("  [%s] %-12s %s" % ("OK" if res.startswith("OK") else "BAD", k, res))
        if res.startswith("OK"):
            ok += 1
    return ok


def cmd_restore_all(keys=None, log=print):
    for k in (keys or E.all_keys()):
        inst, inj, home = E.seat_status(k)
        inst2, inj2, _ = E.seat_status(k)
        if not inst and not E.was_injected(k):
            continue
        res = E.restore_seat(k)
        log("  [%s] %-12s %s" % ("OK" if res.startswith("OK") else "BAD", k, res))


def cmd_verify(log=print):
    res = E.verify_all()
    for k, v in res.items():
        if not v["installed"]:
            continue
        log("  [%s] %-12s %s" % ("OK" if v["injected"] else "MISS", k, v["home"]))
    return res


def cmd_install_skills(log=print):
    try:
        copied, ndirs = E.install_skills()
        log("[OK] 技能库已安装：新增 %d 个技能目录 → %d 个目标目录" % (copied, ndirs))
        return True
    except Exception as e:
        log("[BAD] 技能库安装失败：%s" % e)
        return False


def cmd_update(log=print):
    r = U.check_mac_update()
    if r["error"]:
        log("[更新] 检查失败：%s" % r["error"])
        return False
    log("[更新] 当前 v%s，线上 v%s（验签：%s）" % (r["current"], r["latest"], r["sig_status"]))
    if not r["has_update"]:
        log("[更新] 已是最新版本")
        return True
    path, err = U.download_update_mac(r["url"], expected_md5=r["md5"], expected_sha256=r["sha256"], expected_size=r.get("size_bytes", 0))
    if err:
        log("[更新] 下载失败：%s" % err)
        return False
    ok, msg = U.install_mac_update(path, log=log)
    log(("[OK] " if ok else "[BAD] ") + msg)
    return ok


# ---------------------------------------------------------------------------
# GUI
# ---------------------------------------------------------------------------
def run_gui(no_update_check=False):
    """默认界面：本地 HTTP + 系统浏览器，复用 Windows 同款 ui_app.html（纯标准库，不依赖 Tk）。"""
    import mac_webui
    return mac_webui.run_web_ui(no_update_check=no_update_check)


def run_tk_gui(no_update_check=False):
    """旧 tkinter 界面（仅 --tk 使用）。Apple 自带 Tk 8.5 白屏，已弃用。"""
    import tkinter as tk
    from tkinter import messagebox, scrolledtext, ttk
    if float(tk.TkVersion) < 8.6:
        raise SystemExit("当前 Python 的 Tk 版本为 %s（macOS 系统自带 Tk 8.5 在 macOS 12+ 会白屏），"
                         "请直接不带 --tk 启动 Web UI。" % tk.TkVersion)
    root = tk.Tk()
    root.title("生蚝破甲 macOS v%s" % APP_VERSION)
    root.geometry("980x680")
    root.minsize(860, 600)

    header = tk.Frame(root, bg="#0f172a", height=64)
    header.pack(fill="x")
    tk.Label(header, text="生蚝破甲 · macOS", bg="#0f172a", fg="#f8fafc",
             font=("PingFang SC", 18, "bold")).pack(side="left", padx=18, pady=14)
    tk.Label(header, text="v%s　内容/版本/规则/技能库与 Windows 版同源同步" % APP_VERSION,
             bg="#0f172a", fg="#94a3b8", font=("PingFang SC", 11)).pack(side="left", padx=6)

    body = tk.Frame(root)
    body.pack(fill="both", expand=True, padx=14, pady=10)

    left = tk.Frame(body)
    left.pack(side="left", fill="y")
    tk.Label(left, text="目标（29 端）", font=("PingFang SC", 12, "bold")).pack(anchor="w")
    lb = tk.Listbox(left, width=34, height=24, font=("Menlo", 11), selectmode="extended", exportselection=False)
    lb.pack(fill="y", expand=True, pady=4)

    right = tk.Frame(body)
    right.pack(side="left", fill="both", expand=True, padx=(12, 0))

    btns = tk.Frame(right)
    btns.pack(fill="x")
    status_lbl = tk.Label(right, text="", anchor="w", fg="#475569")
    status_lbl.pack(fill="x", pady=(6, 0))

    logbox = scrolledtext.ScrolledText(right, height=20, font=("Menlo", 10), state="disabled")
    logbox.pack(fill="both", expand=True, pady=(4, 0))

    q = queue.Queue()
    keys = E.all_keys()
    status_map = {}

    def log(msg):
        q.put(("log", str(msg)))

    def refresh():
        status_map.clear()
        lb.delete(0, "end")
        for i, k in enumerate(keys):
            inst, inj, home = E.seat_status(k)
            status_map[k] = (inst, inj, home)
            if inj:
                mark = "● 已注入"
            elif inst:
                mark = "○ 已安装未注入"
            else:
                mark = "· 未安装"
            lb.insert("end", "%-12s %s" % (k, mark))
        inst_n = sum(1 for v in status_map.values() if v[0])
        inj_n = sum(1 for v in status_map.values() if v[1])
        status_lbl.config(text="本机已安装 %d / 29 端，已注入 %d 端" % (inst_n, inj_n))

    def selected_or_all():
        sel = [keys[i] for i in lb.curselection()]
        return sel

    def run_bg(fn, title):
        if getattr(run_bg, "busy", False):
            log("[提示] 正在执行：%s" % getattr(run_bg, "title", ""))
            return
        run_bg.busy = True
        run_bg.title = title
        status_lbl.config(text="执行中：%s ..." % title)

        def worker():
            try:
                fn()
            except Exception:
                log("[ERR] 异常：\n" + traceback.format_exc())
            finally:
                q.put(("done", title))

        threading.Thread(target=worker, daemon=True).start()

    def pump():
        try:
            while True:
                kind, payload = q.get_nowait()
                if kind == "log":
                    logbox.config(state="normal")
                    logbox.insert("end", payload + "\n")
                    logbox.see("end")
                    logbox.config(state="disabled")
                elif kind == "done":
                    run_bg.busy = False
                    status_lbl.config(text="完成：%s" % payload)
                    refresh()
        except queue.Empty:
            pass
        root.after(80, pump)

    def on_inject_all():
        def fn():
            log("[注入] 已安装的全部目标...")
            n = cmd_inject_all(log=log)
            log("[注入] 完成，成功 %d 端" % n)
        run_bg(fn, "一键注入（已安装全部）")

    def on_inject_sel():
        sel = selected_or_all()
        if not sel:
            messagebox.showinfo("提示", "请先在左侧选择目标（可多选）")
            return
        run_bg(lambda: (log("[注入] 选中：%s" % ", ".join(sel)), cmd_inject_all(sel, log=log)), "注入选中")

    def on_restore_sel():
        sel = selected_or_all()
        if not sel:
            messagebox.showinfo("提示", "请先在左侧选择目标（可多选）")
            return
        if not messagebox.askyesno("确认还原", "将还原以下目标：%s\n（优先从 .bak.shenghao 恢复）" % ", ".join(sel)):
            return
        run_bg(lambda: cmd_restore_all(sel, log=log), "还原选中")

    def on_verify():
        run_bg(lambda: (log("[验证] 真实生效点..."), cmd_verify(log=log)), "仅验证状态")

    def on_skills():
        run_bg(lambda: (log("[技能库] 安装技能包..."), cmd_install_skills(log=log)), "安装技能库")

    def on_check_update():
        def worker():
            r = U.check_mac_update()
            if r["error"]:
                log("[更新] 检查失败：%s" % r["error"])
                return
            log("[更新] 当前 v%s，线上 v%s，验签=%s" % (r["current"], r["latest"], r["sig_status"]))
            if not r["has_update"]:
                log("[更新] 已是最新版本")
                return
            log("[更新] 发现新版本 v%s（%s）" % (r["latest"], r["notes"]))
            # 主线程弹窗（Tk 非线程安全，禁止在 worker 线程直接调 messagebox）
            def ask():
                if not messagebox.askyesno("发现更新", "线上新版本 v%s\n是否现在下载并更新？" % r["latest"]):
                    return
                def dl():
                    path, err = U.download_update_mac(r["url"], progress_cb=lambda d, t: log("[更新] 已下载 %d / %d 字节" % (d, t)),
                                                      expected_md5=r["md5"], expected_sha256=r["sha256"])
                    if err:
                        log("[更新] 下载失败：%s" % err)
                        return
                    ok, msg = U.install_mac_update(path, log=log)
                    log(("[OK] " if ok else "[BAD] ") + msg)
                run_bg(dl, "下载并安装更新")
            root.after(0, ask)
        run_bg(worker, "检查更新")

    def on_guard_install():
        def fn():
            ok, msg = G.install_launchd()
            log(("[OK] " if ok else "[BAD] ") + msg)
        run_bg(fn, "安装 launchd 守护")

    def on_guard_uninstall():
        def fn():
            ok, msg = G.uninstall_launchd()
            log(("[OK] " if ok else "[BAD] ") + msg)
        run_bg(fn, "卸载 launchd 守护")

    btn_defs = [
        ("↻ 刷新", refresh), ("⚡ 一键注入（已安装全部）", on_inject_all), ("注入选中", on_inject_sel),
        ("↩ 还原选中", on_restore_sel), ("仅验证状态", on_verify), ("安装技能库", on_skills),
        ("检查/下载更新", on_check_update), ("安装自愈守护", on_guard_install), ("卸载自愈守护", on_guard_uninstall),
    ]
    for i, (txt, fn) in enumerate(btn_defs):
        b = ttk.Button(btns, text=txt, command=fn)
        b.grid(row=i // 5, column=i % 5, sticky="ew", padx=3, pady=3)
    for c in range(5):
        btns.columnconfigure(c, weight=1)

    def initial_check():
        r = U.check_mac_update()
        if r["error"]:
            log("[更新] 检查失败：%s" % r["error"])
        elif r["has_update"]:
            log("[更新] 发现新版本 v%s，可在「检查/下载更新」一键升级" % r["latest"])
        else:
            log("[更新] 当前已是最新 v%s（验签：%s）" % (r["current"], r["sig_status"]))

    refresh()
    log("生蚝破甲 macOS v%s 已启动。左侧选中目标后可注入/还原；先点「一键注入」即可。" % APP_VERSION)
    if not no_update_check:
        threading.Thread(target=initial_check, daemon=True).start()
    root.after(80, pump)
    root.mainloop()


def main():
    ap = argparse.ArgumentParser(description="生蚝破甲 macOS")
    ap.add_argument("--inject-all", action="store_true")
    ap.add_argument("--restore-all", action="store_true")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--install-skills", action="store_true")
    ap.add_argument("--check-update", action="store_true")
    ap.add_argument("--update", action="store_true")
    ap.add_argument("--guard", action="store_true")
    ap.add_argument("--no-update-check", action="store_true")
    ap.add_argument("--web", action="store_true", help="启动本地 Web UI（默认）")
    ap.add_argument("--tk", action="store_true", help="回退旧 tkinter 界面（需要 Tk >= 8.6）")
    ap.add_argument("--no-browser", action="store_true", help="Web UI 不自动打开浏览器（仅打印地址）")
    args = ap.parse_args()
    if args.guard:
        G.guard_pass(verbose=True)
        return 0
    if args.inject_all:
        cmd_inject_all(log=print)
        return 0
    if args.restore_all:
        cmd_restore_all(log=print)
        return 0
    if args.verify:
        cmd_verify(log=print)
        return 0
    if args.install_skills:
        return 0 if cmd_install_skills(log=print) else 1
    if args.check_update:
        r = U.check_mac_update()
        print(("检查失败：%s" % r["error"]) if r["error"] else
              ("当前 v%s / 线上 v%s / 验签=%s / 有更新=%s" % (r["current"], r["latest"], r["sig_status"], r["has_update"])))
        return 0 if not r["error"] else 1
    if args.update:
        return 0 if cmd_update(log=print) else 1
    if args.tk:
        run_tk_gui(no_update_check=args.no_update_check)
        return 0
    if args.no_browser:
        import mac_webui
        return mac_webui.run_web_ui(no_update_check=args.no_update_check, open_browser=False)
    run_gui(no_update_check=args.no_update_check)
    return 0


if __name__ == "__main__":
    sys.exit(main())
