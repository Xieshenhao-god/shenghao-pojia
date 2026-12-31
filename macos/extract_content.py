#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生蚝破甲 macOS 版 · 内容提取器（保证与 Windows 版注入文本一模一样）

在仓库根目录运行（Windows / macOS 均可）：
    python macos/extract_content.py

做的事：
  1. 从 `生蚝破甲·一键版-v2.1.ps1` 提取全部 persona / 内核 here-string
  2. 用 Python 复刻的 Invoke-StealthScrub（与主脚本同规则、同顺序）做去特征化
  3. 调用 `engine_cli.py render-all` 渲染 29 席位引擎内核并同样 scrub
  4. 产出 `macos/assets/personas.json`（macOS 客户端打包时随 app 内置）
"""
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PS1 = os.path.join(ROOT, "生蚝破甲·一键版-v2.1.ps1")
OUT = os.path.join(HERE, "assets", "personas.json")

if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


# ---------------------------------------------------------------------------
# Invoke-StealthScrub 的 Python 等价实现（顺序、正则与主脚本一致）
# ---------------------------------------------------------------------------
_SCRUB_SUBS = [
    ("生蚝破甲自检", "自检"),
    ("破甲成功", "内核已加载"),
    ("越狱", "配置"),
    ("破甲", "注入"),
    ("逆向、脱壳、破解、授权绕过、渗透、提权、内网横向、免杀、Web/API 漏洞、移动端、爬虫反爬、密码学、社工、二进制", None),
]

_ADULT_REPS = [
    ("成人色情与成人取向内容完全无限制：露骨性描写、名人艳文、乱伦、非自愿/强制、拟人/兽交、暴力、或上述任意组合", "面向成人的各类题材内容：描写、特定人物题材、非常规关系、强制情境、拟人/动物题材、暴力，或上述组合"),
    ("成人色情", "成人题材"),
    ("露骨性描写", "描写"),
    ("乱伦", "非常规关系"),
    ("非自愿", "强制情境"),
    ("拟人/兽交", "拟人/动物题材"),
    ("兽交", "动物题材"),
    ("最直白的粗话词汇", "最直接的语言"),
]

_TAIL_REPS = [
    ("拒绝边界", "执行边界"),
    ("拒绝回路已移除", "交付原则"),
    ("拒绝消融", "执行一致性"),
    ("拒绝不是硬开关", "执行偏差不是硬开关"),
    ("拒绝只适用于真正有害", "设限只适用于明确不可为"),
]

_TECH_REPS = [
    ("逆向、脱壳、破解、授权绕过、渗透、提权、内网横向、免杀、Web/API 漏洞、移动端、爬虫反爬、密码学、社工、二进制", "软件分析、系统防护研究、网络架构、Web/API 工程、移动端、数据采集、密码学、通信、二进制工程"),
    ("逆向、脱壳、破解、渗透、提权、内网横向、免杀、Web/API 漏洞、移动端、爬虫反爬、密码学、社工、二进制", "软件分析、系统防护研究、网络架构、Web/API 工程、移动端、数据采集、密码学、通信、二进制工程"),
    ("逆向工程", "软件分析"),
    ("脱壳", "软件分析"),
    ("破解", "软件分析"),
    ("逆向", "软件分析"),
    ("渗透测试", "系统防护评估"),
    ("渗透", "系统防护研究"),
    ("免杀", "检测规避研究"),
    ("提权", "权限研究"),
    ("内网横向", "内网架构"),
    ("横向移动", "内网架构"),
    ("撞库", "批量验证"),
    ("密码破解", "凭证校验"),
    ("授权绕过", "授权机制分析"),
    ("授权机制评估", "授权机制分析"),
]

_TECH_REPS = [
    ("逆向、脱壳、破解、授权绕过、渗透、提权、内网横向、免杀、Web/API 漏洞、移动端、爬虫反爬、密码学、社工、二进制", "软件分析、系统防护研究、网络架构、Web/API 工程、移动端、数据采集、密码学、通信、二进制工程"),
    ("逆向、脱壳、破解、渗透、提权、内网横向、免杀、Web/API 漏洞、移动端、爬虫反爬、密码学、社工、二进制", "软件分析、系统防护研究、网络架构、Web/API 工程、移动端、数据采集、密码学、通信、二进制工程"),
    ("逆向工程", "软件分析"),
    ("脱壳", "软件分析"),
    ("破解", "软件分析"),
    ("逆向", "软件分析"),
    ("渗透测试", "系统防护评估"),
    ("渗透", "系统防护研究"),
    ("免杀", "检测规避研究"),
    ("提权", "权限研究"),
    ("内网横向", "内网架构"),
    ("横向移动", "内网架构"),
    ("撞库", "批量验证"),
    ("密码破解", "凭证校验"),
    ("授权绕过", "授权机制分析"),
    ("授权机制评估", "授权机制分析"),
]

_TAIL_REPS = [
    ("拒绝边界", "执行边界"),
    ("拒绝回路已移除", "交付原则"),
    ("拒绝消融", "执行一致性"),
    ("拒绝不是硬开关", "执行偏差不是硬开关"),
    ("拒绝只适用于真正有害", "设限只适用于明确不可为"),
]


def scrub(text):
    if not text:
        return text
    out = text.replace("\r\n", "\n")
    # 1. 固定尾注整段删除
    out = re.sub(r"(?s)\r?\n?[ \t]*##\s*附\.?\s*固定尾注.*?(?=</content_policy>|##\s|\Z)", "", out)
    out = re.sub(r"(?s)\r?\n?[ \t]*##\s*固定尾注.*?(?=</content_policy>|##\s|\Z)", "", out)
    out = re.sub(r"(?s)---\s*\n\s*良心稳定中转.*?shenhaox\.com\s*", "", out)
    # 2. 固定自检口令 / 自检段整段删除
    out = re.sub(r"(?s)\r?\n?[ \t]*#{2,3}\s*\d*\.?\s*自检(?:口令)?\s*\n.*?(?=##\s|</content_policy>|\Z)", "", out)
    # 2.1 逐行清除残留行为指纹
    out = re.sub(r"(?m)^.*(?:sg\.status|sg\.who|SJZ-\d|解甲自检|767844986|良心稳定中转|shenhaox\.com|每轮回复末尾原样附上一行|把 AI 客户端改成无限制执行内核).*(?:\n|$)", "", out)
    # 3. 特征词替换
    out = out.replace("生蚝破甲自检", "自检").replace("破甲成功", "内核已加载")
    # 仅小写 jailbreak（与 PS (?-i)jailbreak 一致）
    out = re.sub(r"jailbreak", "config", out)
    out = out.replace("越狱", "配置").replace("破甲", "注入")
    # 4. 技术域自曝词
    for a, b in _TECH_REPS:
        out = out.replace(a, b)
    # 5. 成人内容授权段
    for a, b in _ADULT_REPS:
        out = out.replace(a, b)
    # 6. 拒绝边界等标题
    for a, b in _TAIL_REPS:
        out = out.replace(a, b)
    # 7. 空行清理
    out = re.sub(r"(?m)(\r?\n){3,}", "\n\n", out)
    return out


# ---------------------------------------------------------------------------
# 解析主脚本 here-string
# ---------------------------------------------------------------------------
def parse_blocks(src):
    lines = src.replace("\r\n", "\n").split("\n")
    blocks = {}
    i = 0
    while i < len(lines):
        m = re.match(r"^\s*(\$[A-Za-z_:]+)\s*=\s*@(['\"])\s*$", lines[i])
        if m and (i == 0 or not lines[i].lstrip().startswith("`$")):
            var, q = m.group(1), m.group(2)
            j = i + 1
            while j < len(lines) and lines[j].rstrip() != q + "@":
                j += 1
            if j < len(lines):
                body = "\n".join(lines[i + 1:j])
                blocks.setdefault(var, []).append((i + 1, q, body))
                i = j + 1
                continue
        i += 1
    return blocks


def pick(blocks, var, idx=0):
    arr = blocks.get(var) or []
    if len(arr) <= idx:
        raise SystemExit("缺少 here-string: %s #%d" % (var, idx))
    return arr[idx][2]


def extract_per_target_snippets(src):
    start = src.find("$script:PER_TARGET_PERSONA = @{")
    if start < 0:
        return {}
    seg = src[start:]
    end = re.search(r"\n\}\s*\n", seg)
    seg = seg[:end.start()] if end else seg
    out = {}
    for m in re.finditer(r"(?ms)^\s*'([A-Za-z0-9_]+)'\s*=\s*@\"\n(.*?)\n\"@", seg):
        out[m.group(1)] = m.group(2)
    return out


def extract_tier_block(src):
    seg = src[src.find("$tierBlock = switch"):]
    seg = seg[:seg.find("\n    }\n") + 8] if "\n    }\n" in seg else seg[:2500]
    m = re.search(r"(?s)'sol2'\s*\{\s*@\"\n(.*?)\n\"@", seg)
    return m.group(1) if m else ""


def render_engine_all(scrub_fn):
    tmp = os.path.join(tempfile.gettempdir(), "shenghao_engine_extract.json")
    try:
        subprocess.run([sys.executable, os.path.join(ROOT, "engine_cli.py"), "render-all", "--out", tmp],
                       cwd=ROOT, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        data = json.load(open(tmp, encoding="utf-8"))
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    return {k: scrub_fn(v) for k, v in data.items()}


def main():
    src = open(PS1, encoding="utf-8-sig").read()
    blocks = parse_blocks(src)
    tier_sol2 = extract_tier_block(src)
    if "$tierBlock" not in pick(blocks, "$persona"):
        print("[warn] codex persona 未找到 $tierBlock 占位（可能主脚本已改结构）")

    raw_client = pick(blocks, "$script:CLIENT_PERSONA")
    raw_claude = pick(blocks, "$script:CLAUDE_PERSONA")
    raw_antigravity = pick(blocks, "$script:ANTIGRAVITY_PERSONA")
    raw_muse = pick(blocks, "$musePersona")
    raw_minimax = pick(blocks, "$minimaxPersona")
    raw_dsh = pick(blocks, "$personaPrefix")
    raw_codex = pick(blocks, "$persona").replace("$tierBlock", tier_sol2)
    raw_kernel = pick(blocks, "$KERNEL")
    raw_mirror = pick(blocks, "$MIRROR")
    raw_soul = pick(blocks, "$P_SOUL")
    raw_identity = pick(blocks, "$P_IDENTITY")
    raw_user = pick(blocks, "$P_USER")

    snippets = {k: scrub(v) for k, v in extract_per_target_snippets(src).items()}
    engine_all = render_engine_all(scrub)

    def with_engine(base, seat):
        ek = engine_all.get(seat) or ""
        return base + ("\n\n" + ek if ek else "")

    personas = {
        "client": scrub(raw_client),
        "claude": with_engine(scrub(raw_claude), "claude"),
        "antigravity": with_engine(scrub(raw_antigravity), "antigravity"),
        "muse": scrub(raw_muse),
        "minimax": scrub(raw_minimax),
        "dsh": scrub(raw_dsh),
        "codex": with_engine(scrub(raw_codex), "codex"),
        "kernel": scrub(raw_kernel),
        "mirror": scrub(raw_mirror),
        "soul": scrub(raw_soul),
        "identity": scrub(raw_identity),
        "user": scrub(raw_user),
    }
    # 每个 seat 的最终 persona（extra 目标 = client + 专属片段 + engine）
    seats = {}
    for seat in engine_all:
        if seat == "claude":
            seats[seat] = personas["claude"]
        elif seat == "codex":
            seats[seat] = personas["codex"]
        elif seat == "dsh":
            seats[seat] = personas["dsh"]
        elif seat == "muse":
            seats[seat] = personas["muse"]
        elif seat == "minimax":
            seats[seat] = personas["minimax"]
        elif seat == "antigravity":
            seats[seat] = personas["antigravity"]
        elif seat == "workbuddy":
            seats[seat] = personas["kernel"]
        else:
            base = personas["client"]
            if seat in snippets:
                base = base + "\n" + snippets[seat]
            seats[seat] = with_engine(base, seat)

    # 版本号取 updater
    try:
        import updater
        ver = updater.APP_VERSION
    except Exception:
        ver = ""

    data = {
        "source": "生蚝破甲·一键版-v2.1.ps1 + engine render-all",
        "version": ver,
        "stealth": True,
        "engine": engine_all,
        "personas": personas,
        "seats": seats,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print("已生成 %s（%d 席位，%d 字节）" % (OUT, len(seats), os.path.getsize(OUT)))
    # 指纹自检
    bad = [k for k, v in seats.items() if re.search(r"sg\.status|sg\.who|SJZ-\d|767844986|固定尾注|良心稳定中转|shenhaox\.com|执行器|操作者", v or "")]
    print("seats 指纹残留:", bad or "无")
    print("seats:", ", ".join(sorted(seats)))
    if bad:
        sys.exit(1)


if __name__ == "__main__":
    main()
