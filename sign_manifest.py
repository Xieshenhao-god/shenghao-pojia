#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生蚝破甲 · 更新清单 Ed25519 签名工具（P0-1，纯标准库）

用法：
  python sign_manifest.py --genkey [--out private_key.txt]
  python sign_manifest.py --sign dist/update.json --key <BASE64_SEED> | --key-file private_key.txt
  python sign_manifest.py --verify dist/update.json --pubkey <BASE64_PUB>
  python sign_manifest.py --set-pubkey <BASE64_PUB> [--target updater.py]

说明：
  - 私钥是 32 字节 Ed25519 seed 的 base64，**切勿提交到仓库/发给别人**；日常放环境变量
    SHENGHAO_SIGNING_KEY_FILE 或 SHENGHAO_SIGNING_KEY_B64，publish_release.py 会自动签名 update.json。
  - 公钥写入 updater.py 的 MANIFEST_PUBKEY_B64（或用 --set-pubkey 自动写），并随客户端发版。
  - 客户端 updater.check_update() 遇到签名无效的清单直接拒绝；公钥非空时无签名清单同样拒绝。
"""
import argparse
import base64
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import updater  # noqa: E402


def _read_key(args):
    if getattr(args, "key", None):
        return base64.b64decode(args.key.strip())
    if getattr(args, "key_file", None):
        return base64.b64decode(open(args.key_file, "r", encoding="utf-8").read().strip())
    return None


def cmd_genkey(args):
    seed = os.urandom(32)
    pub = updater.ed25519_public_from_seed(seed)
    seed_b64 = base64.b64encode(seed).decode("ascii")
    pub_b64 = base64.b64encode(pub).decode("ascii")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(seed_b64 + "\n")
        try:
            os.chmod(args.out, 0o600)
        except Exception:
            pass
        print("私钥（base64，已写入 %s，务必保密、勿提交仓库）：" % args.out)
        print("  " + seed_b64)
    else:
        print("私钥（base64，务必保密、勿提交仓库；可设 SHENGHAO_SIGNING_KEY_B64 或存文件后用 SHENGHAO_SIGNING_KEY_FILE）：")
        print("  " + seed_b64)
    print("公钥（base64，写入 updater.py 的 MANIFEST_PUBKEY_B64）：")
    print("  " + pub_b64)
    return 0


def cmd_sign(args):
    seed = _read_key(args)
    if not seed or len(seed) != 32:
        print("错误：需要 --key 或 --key-file，且必须是 32 字节 Ed25519 seed 的 base64", file=sys.stderr)
        return 2
    path = args.sign
    manifest = json.loads(open(path, "r", encoding="utf-8-sig").read())
    manifest.pop("sig", None)
    manifest["sig_alg"] = "ed25519"
    sig = updater.ed25519_sign(seed, updater.canonical_manifest_bytes(manifest))
    manifest["sig"] = base64.b64encode(sig).decode("ascii")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)
    pub_b64 = base64.b64encode(updater.ed25519_public_from_seed(seed)).decode("ascii")
    print("已签名：%s" % path)
    print("sig_alg=ed25519 sig=%s..." % manifest["sig"][:24])
    print("对应公钥（应写入 updater.MANIFEST_PUBKEY_B64）：%s" % pub_b64)
    return 0


def cmd_verify(args):
    manifest = json.loads(open(args.verify, "r", encoding="utf-8-sig").read())
    status, err = updater.verify_manifest_signature(manifest, args.pubkey or None)
    print("status=%s %s" % (status, err))
    return 0 if status == "valid" else 1


def cmd_set_pubkey(args):
    target = args.target or os.path.join(HERE, "updater.py")
    raw = open(target, "rb").read()
    bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    pat = re.compile(r'^MANIFEST_PUBKEY_B64\s*=\s*"[^"]*"', re.M)
    if not pat.search(text):
        print("错误：%s 中未找到 MANIFEST_PUBKEY_B64 常量" % target, file=sys.stderr)
        return 2
    new_line = 'MANIFEST_PUBKEY_B64 = "%s"' % args.set_pubkey.strip()
    text = pat.sub(lambda m: new_line, text, count=1)
    data = text.encode("utf-8")
    if bom:
        data = b"\xef\xbb\xbf" + data
    with open(target, "wb") as f:
        f.write(data)
    print("已写入 %s：%s" % (target, new_line))
    return 0


def main():
    ap = argparse.ArgumentParser(description="生蚝破甲 · 更新清单 Ed25519 签名工具")
    ap.add_argument("--genkey", action="store_true", help="生成 Ed25519 密钥对（私钥+公钥 base64）")
    ap.add_argument("--out", default="", help="--genkey 时把私钥写入该文件")
    ap.add_argument("--sign", default="", help="给指定 update.json 追加 sig_alg/sig")
    ap.add_argument("--verify", default="", help="校验指定 update.json 的签名")
    ap.add_argument("--key", default="", help="私钥 seed 的 base64（或改用 --key-file）")
    ap.add_argument("--key-file", default="", help="私钥文件（内容为 seed 的 base64）")
    ap.add_argument("--pubkey", default="", help="公钥 base64（--verify 或 --set-pubkey 用）")
    ap.add_argument("--set-pubkey", default="", help="把公钥写入 updater.py 的 MANIFEST_PUBKEY_B64")
    ap.add_argument("--target", default="", help="--set-pubkey 的目标文件（默认 updater.py）")
    args = ap.parse_args()
    if args.genkey:
        return cmd_genkey(args)
    if args.sign:
        return cmd_sign(args)
    if args.verify:
        return cmd_verify(args)
    if args.set_pubkey:
        return cmd_set_pubkey(args)
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
