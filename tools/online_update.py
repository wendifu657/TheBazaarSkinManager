"""Signed GitHub Releases for the Windows portable manager. No game files here."""

import hashlib
import json
import os
import re
import secrets
from dataclasses import dataclass
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from nacl.exceptions import BadSignatureError
from nacl.signing import VerifyKey
from update_key import PUBLIC_KEY

REPOSITORY = "wendifu657/TheBazaarSkinManager"
RELEASES = "https://github.com/" + REPOSITORY + "/releases"
MANIFEST = "update.json"
ASSET = "BazaarSkinManager.exe"
TARGETS = ("大巴扎皮肤管理器.exe", ASSET)
WORK = ".bazaar-update"
MAX_SIZE = 256 * 1024 * 1024
MAX_INDEX = 512 * 1024
FORMAT = "bazaar-win64-v1"


class Cancelled(Exception):
    pass


class RangeUnavailable(Exception):
    pass


def version(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"(?:0|[1-9]\d{0,4})(?:\.(?:0|[1-9]\d{0,4})){2}", value, re.ASCII
    ):
        raise ValueError("版本号须为三段数字。")
    return tuple(map(int, value.split(".")))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def blocks(data):
    # Content-defined boundaries resynchronize after insertions in a onefile archive.
    start = 0
    while start < len(data):
        end = min(len(data), start + 512 * 1024)
        boundary = data.find(b"\x97\x3b", start + 96 * 1024, end)
        if boundary >= 0:
            end = boundary + 2
        yield digest(data[start:end]), start, end
        start = end


def canonical(data):
    return json.dumps(
        data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode()


def verified(raw, public=PUBLIC_KEY):
    try:
        if len(raw) > MAX_INDEX:
            raise ValueError()
        envelope = json.loads(raw)
        item = envelope["release"]
        VerifyKey(bytes.fromhex(public)).verify(
            canonical(item), bytes.fromhex(envelope["signature"])
        )
        version(item["version"])
        if item["format"] != FORMAT or item["repository"] != REPOSITORY:
            raise ValueError()
        if not isinstance(item["notes"], str) or len(item["notes"]) > 6000:
            raise ValueError()
        if not re.fullmatch("[0-9a-f]{64}", item["sha256"]):
            raise ValueError()
        if type(item["size"]) is not int or not 0 < item["size"] <= MAX_SIZE:
            raise ValueError()
        rows = item["blocks"]
        if not isinstance(rows, list) or not 1 <= len(rows) <= 3000:
            raise ValueError()
        total = 0
        for sha, size in rows:
            if (
                not re.fullmatch("[0-9a-f]{64}", sha)
                or type(size) is not int
                or not 0 < size <= 524288
            ):
                raise ValueError()
            total += size
        if total != item["size"]:
            raise ValueError()
    except (KeyError, TypeError, ValueError, RecursionError, BadSignatureError) as error:
        raise ValueError("更新清单或签名无效，已停止更新。") from error
    return item


def request(url, headers=None):
    r = urlopen(
        Request(
            url,
            headers={
                "User-Agent": "BazaarSkinManager-Updater",
                "Accept-Encoding": "identity",
                **(headers or {}),
            },
        ),
        timeout=15,
    )
    target = urlsplit(r.url)
    if target.scheme != "https" or target.hostname not in {
        "github.com",
        "release-assets.githubusercontent.com",
        "objects.githubusercontent.com",
    }:
        r.close()
        raise ValueError("更新地址异常。")
    return r


def latest():
    try:
        with request(f"{RELEASES}/latest/download/{MANIFEST}") as r:
            return r.read(MAX_INDEX + 1)
    except HTTPError as exc:
        exc.close()
        if exc.code == 404:
            return None
        raise


@dataclass
class Plan:
    raw: bytes
    item: dict
    original: str
    ranges: list
    reuse: list

    @property
    def transfer(self):
        return sum(end - start for start, end in self.ranges)


def plan(raw, current, exe, public=PUBLIC_KEY):
    item = verified(raw, public)
    if version(item["version"]) <= version(current):
        return None
    data = exe.read_bytes()
    local = {sha: (a, b) for sha, a, b in blocks(data)}
    ranges = []
    reuse = []
    start = 0
    for sha, size in item["blocks"]:
        end = start + size
        if sha in local:
            a, b = local[sha]
            if b - a != size:
                raise ValueError("更新块大小不一致。")
            reuse.append((start, a, b))
        elif ranges and ranges[-1][1] == start:
            ranges[-1] = (ranges[-1][0], end)
        else:
            ranges.append((start, end))
        start = end
    return Plan(raw, item, digest(data), ranges, reuse)


def workspace(home):
    path = home / WORK
    if path.resolve() != path:
        raise ValueError("更新目录不能使用链接。")
    path.mkdir(exist_ok=True)
    return path


def write(path, data):
    tmp = path.with_name(path.name + "." + secrets.token_hex(8) + ".tmp")
    try:
        with tmp.open("xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def fetch(url, start, end, total, progress, cancel):
    partial = (start, end) != (0, total)
    headers = {"Range": f"bytes={start}-{end - 1}"} if partial else {}
    with request(url, headers) as response:
        if partial and response.status == 200:
            raise RangeUnavailable("网络未支持分段下载。")
        if partial:
            if (
                response.status != 206
                or response.headers.get("Content-Range") != f"bytes {start}-{end - 1}/{total}"
            ):
                raise ValueError("GitHub 返回的文件范围不正确。")
        elif response.status != 200:
            raise ValueError("GitHub 返回的文件不完整。")
        result = bytearray()
        while len(result) < end - start:
            if cancel.is_set():
                raise Cancelled()
            piece = response.read(min(65536, end - start - len(result)))
            if not piece:
                raise ValueError("下载中断，请重试。")
            result.extend(piece)
            progress(len(result))
        if response.read(1):
            raise ValueError("下载大小不符。")
        return result


def assemble(job, exe, progress, cancel, full=False, download=fetch):
    item = job.item
    data = exe.read_bytes()
    if digest(data) != job.original:
        raise ValueError("本地版本已改变，请重新检查。")
    total = item["size"]
    result = bytearray(total)
    for dst, a, b in job.reuse:
        result[dst : dst + b - a] = data[a:b]
    transferred = 0
    ranges = [(0, total)] if full else job.ranges
    url = f"{RELEASES}/download/v{item['version']}/{ASSET}"
    for start, end in ranges:
        if cancel.is_set():
            raise Cancelled()
        for attempt in range(3):
            try:
                chunk = download(
                    url,
                    start,
                    end,
                    total,
                    lambda n, offset=transferred: progress(offset + n),
                    cancel,
                )
                break
            except OSError:
                if attempt == 2:
                    raise
                if cancel.wait(0.6 * (attempt + 1)):
                    raise Cancelled()
        if len(chunk) != end - start:
            raise ValueError("更新块不完整。")
        result[start:end] = chunk
        transferred += end - start
    if cancel.is_set():
        raise Cancelled()
    if digest(result) != item["sha256"]:
        raise ValueError("合并后的程序校验失败，原程序保持不变。")
    return result
