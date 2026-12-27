"""Local release builder. The private signing seed never enters a release directory."""

import argparse
import ctypes
import os
from pathlib import Path

from nacl.signing import SigningKey

KEYFILE = Path(os.environ["LOCALAPPDATA"]) / "BazaarSkinManager" / "publisher" / "release-key.dpapi"
PUBLIC = Path(__file__).with_name("update_key.py")


def protect(data, decrypt=False):
    from ctypes import wintypes as wt

    class Blob(ctypes.Structure):
        _fields_ = [("length", wt.DWORD), ("ptr", ctypes.c_void_p)]

    buf = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.addressof(buf))
    dest = Blob()
    dll = ctypes.windll.crypt32
    fn = dll.CryptUnprotectData if decrypt else dll.CryptProtectData
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(dest)):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(dest.ptr, dest.length)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(dest.ptr))


def init():
    if PUBLIC.exists() or KEYFILE.exists():
        raise SystemExit("签名密钥已存在，不会覆盖。")
    key = SigningKey.generate()
    KEYFILE.parent.mkdir(parents=True, exist_ok=True)
    with KEYFILE.open("xb") as f:
        f.write(protect(bytes(key)))
    with PUBLIC.open("x", encoding="utf8") as f:
        f.write(f'PUBLIC_KEY = "{bytes(key.verify_key).hex()}"\n')
    print("已创建由本机 Windows 用户保护的发布密钥。")


def sign(data, ver, notes, key):
    from online_update import FORMAT, REPOSITORY, blocks, canonical, digest, verified

    record = {
        "repository": REPOSITORY,
        "format": FORMAT,
        "version": ver,
        "notes": notes,
        "size": len(data),
        "sha256": digest(data),
        "blocks": [[sha, b - a] for sha, a, b in blocks(data)],
    }
    raw = canonical({"release": record, "signature": key.sign(canonical(record)).signature.hex()})
    verified(raw, bytes(key.verify_key).hex())
    return raw


def build(exe, out, notes):
    import pefile
    from bazaar_skin_manager import MANAGER_VERSION
    from online_update import ASSET, MANIFEST, PUBLIC_KEY, RELEASES, verified, write

    key = SigningKey(protect(KEYFILE.read_bytes(), True))
    if bytes(key.verify_key).hex() != PUBLIC_KEY:
        raise ValueError("签名密钥与程序公钥不匹配。")
    data = exe.read_bytes()
    with pefile.PE(data=data) as pe:
        fields = pe.FileInfo[0][0].StringTable[0].entries
        ver = fields[b"ProductVersion"].decode()
        if ver != MANAGER_VERSION or fields[b"ProductName"].decode() != "大巴扎皮肤管理器":
            raise ValueError("版本或产品名称不符，请先重新构建。")
    raw = sign(data, ver, notes, key)
    verified(raw)
    folder = out / ("v" + ver)
    folder.mkdir(parents=True, exist_ok=True)
    if any(p.name not in (MANIFEST, ASSET) for p in folder.iterdir()):
        raise ValueError("发布目录包含其他文件，请另选空目录。")
    write(folder / ASSET, data)
    write(folder / MANIFEST, raw)
    print(f"版本 v{ver} 已签名，请仅上传以下两个文件到 {RELEASES}/new")
    print(folder / ASSET, folder / MANIFEST, sep="\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--init", action="store_true")
    p.add_argument("--exe", type=Path, default=Path("dist/大巴扎皮肤管理器.exe"))
    p.add_argument("--output", type=Path, default=Path("dist/releases"))
    p.add_argument("--notes", type=Path, default=Path("release-notes.md"))
    args = p.parse_args()
    if args.init:
        init()
    else:
        build(args.exe, args.output, args.notes.read_text("utf-8-sig").strip())
