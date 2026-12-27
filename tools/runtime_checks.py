"""Read the last BepInEx session on demand, without attaching to the game."""

import re
from datetime import datetime
from pathlib import Path

import bepinex_live
import live_deploy as live

SCENE = {
    "MainMenu": "主菜单",
    "PvpScreen": "对战入场",
    "EndOfDayScreen": "过天",
    "EndOfGameScreen": "结算",
}
LEVELS = ("正常", "注意", "错误", "信息")


def runtime_report(studio=None):
    game = live.find_game()
    root = game.game_dir.resolve()
    active = live.state()
    rows = []
    if "pending" in active:
        return [("错误", "部署", "操作中断", "请回到角色绑定，点击恢复中断操作。")]
    try:
        loader = bepinex_live.inspect(root)
        rows.append(
            (
                "注意" if loader.files else "正常",
                "加载器",
                loader.label,
                ("缺失文件\n" + "\n".join(loader.files))
                if loader.files
                else "已核对核心文件和启动配置。取消部署时保留共享加载器。",
            )
        )
    except (OSError, ValueError, RuntimeError) as exc:
        rows.append(("错误", "加载器", "BepInEx 检查失败", str(exc)))
    if not active:
        rows.append(
            ("信息", "部署", "尚未部署", "先部署并启动游戏，再刷新即可查看本次插件运行情况。")
        )
    else:
        try:
            live.check_game(game, active)
            from compiled_packs import tree_id

            if not re.fullmatch("[0-9a-f]{32}", active["release"]):
                raise ValueError("部署记录中的版本目录无效。")
            folder = live.LIVE / "releases" / active["release"]
            cache = active.get("cache") or {}
            if (
                not folder.is_dir()
                or len(list((folder / "mods").glob("*/mod.json"))) != active["count"]
            ):
                raise ValueError("已部署的皮肤包数量不符，请重新部署。")
            if cache.get("release") and tree_id(folder) != cache["release"]:
                raise ValueError("已部署的皮肤或兼容记录有变动，请重新部署。")
            if studio is not None and (
                len(studio.bindings) != active["count"]
                or (cache.get("source") and studio.deployment_key() != cache["source"])
            ):
                rows.append(
                    (
                        "信息",
                        "方案",
                        "当前方案有未部署的修改",
                        "日志反映的是已部署的方案。退出游戏后点击部署到游戏以更新。",
                    )
                )
            rows.append(
                (
                    "正常",
                    "部署",
                    f"已部署 {active['count']} 个槽位",
                    f"构建 {game.build_id}  ·  {root}\n已核对游戏资源、插件、配置和原始备份。",
                )
            )
        except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
            rows.append(("错误", "部署", "文件检查失败", str(exc)))
    log = root / "BepInEx/LogOutput.log"
    if not log.is_file():
        return rows + [("信息", "游戏日志", "尚无运行记录", str(log))]
    with log.open("rb") as file:
        file.seek(max(0, log.stat().st_size - 8 * 1024 * 1024))
        text = file.read().decode("utf-8-sig", errors="replace")
    stamp = datetime.fromtimestamp(log.stat().st_mtime).strftime("%m-%d %H:%M:%S")
    rows.append(
        (
            "信息",
            "游戏日志",
            "最近写入 " + stamp,
            f"只读最近一次可识别的启动记录，最多读取末尾 8 MB。点击刷新获取新事件。\n{log}",
        )
    )
    return rows + parse_session(text, active)


def parse_session(text, active):
    # Never conflate a stale log with the current release, even when pack counts match.
    text = re.split(r"(?m)^\[Message\s*:\s*BepInEx\]\s*BepInEx \d", text)[-1]
    starts = list(re.finditer(r"Loading \[The Bazaar Skin Manager Runtime ([^\]]+)\]", text))
    if not starts:
        return [
            (
                "信息",
                "插件",
                "未发现启动记录",
                "请启动游戏后刷新。日志被截断或未启用时也可能没有记录。",
            )
        ]
    start = starts[-1]
    version = start.group(1)
    lines = re.findall(
        r"(?mi)^\[(\w+)\s*:\s*The Bazaar Skin Manager Runtime\]\s*([^\r\n]*)", text[start.end() :]
    )
    folder = next(
        (
            body.split(" at: ", 1)[1]
            for _, body in lines
            if body.startswith("Scanning external skin packs at: ")
        ),
        "",
    )
    if (
        not active
        or not folder
        or Path(folder.strip()) != live.LIVE / "releases" / active["release"] / "mods"
    ):
        reason = (
            "此日志不属于当前部署，启动游戏后刷新。"
            if folder
            else "尚未读到皮肤目录，插件可能仍在启动或已停用。"
        )
        return [("信息", "插件", f"检测到 {version}，未关联当前部署", reason + "\n" + folder)] + [
            ("错误" if level == "Error" else "注意", "启动", "启动日志", body)
            for level, body in lines
            if level in ("Warning", "Error") or "disabled by configuration" in body
        ][:10]
    rows = []
    loaded = None
    routes = 0
    output = False
    voices = set()
    entry = board = ""
    opponent = {}
    decisions = {}
    packs = {}
    actions = {}
    old_actions = set()
    issues = {}
    for level, body in lines:
        if level in ("Warning", "Error", "Fatal"):
            issues[body] = level
        if m := re.match(r"Loaded (\d+) enabled skin pack", body):
            loaded = int(m[1])
        if m := re.match(r"Predecoded (\d+) exact", body):
            routes += int(m[1])
        if m := re.match(r"Confirmed first external voice playback for (.*) from (.*) \(", body):
            voices.add((m[2], m[1]))
        if body.startswith("Voice entry "):
            entry = body[12:]
        if body.startswith("Voice board "):
            board = body[12:]
        if m := re.match(r"Voice opponent (intro|board) (.+)", body):
            opponent[m[1]] = m[2]
        if body.startswith("Portrait route:") and "owner=opponent " in body:
            if hit := re.search(r"pack=(\S+).*action=(\S+)", body):
                opponent["portrait"] = hit[1] + (
                    " · 已替换" if hit[2] == "applied" else " · 沿用原图"
                )
        if m := re.match(r"Voice decision (\S+) (\S+) (.+)", body):
            decisions.setdefault(m[1], set()).add(m[2] + " · " + m[3])
        if "Verified external voice reached" in body:
            output = True
        if m := re.match(r"Pack ready (\S+) routes=(\d+)", body):
            packs[m[1]] = int(m[2])
        if m := re.match(r"Scene check (\S+) (\w+) (\w+) (.*)", body):
            key = (m[1], m[2])
            if m[3] == "waiting" and key in actions:
                continue
            actions[key] = (m[3], m[4])
        if body.startswith("Scene Spine playback "):
            old_actions.add(body)
    rows.append(
        (
            "正常" if loaded is not None else "信息",
            "插件",
            f"运行时 {version}" + (" 已加载" if loaded is not None else " 正在加载或未完成"),
            folder,
        )
    )
    if loaded is not None:
        rows.append(
            (
                "正常" if loaded == active["count"] else "错误",
                "皮肤",
                f"加载 {loaded} / {active['count']} 个槽位",
                "\n".join(f"{k}   ·   {v} 条语音路由" for k, v in packs.items())
                or "此版本仅报告加载总数。",
            )
        )
    rows.append(
        (
            "信息",
            "语音配置",
            f"预解码 {routes} 条路由",
            f"入口 {entry or '旧版未记录'}\n局内皮肤 {board or '未记录'}\n"
            + (
                "Unity 曾检测到音频输出。仅凭该信号无法区分选角和对局。"
                if output
                else "未观察到 Unity 输出确认。"
            ),
        )
    )
    if opponent or "opponent-played" in decisions:
        hits = sorted(decisions.get("opponent-played", set()))
        rows.append(
            (
                "正常" if hits else "信息",
                "真人对手",
                "已触发对手替换语音" if hits else "尚无对手语音替换记录",
                f"入场皮肤 {opponent.get('intro', '未记录')}\n"
                f"战斗皮肤 {opponent.get('board', '未记录')}\n"
                f"战斗头像 {opponent.get('portrait', '未记录')}\n" + "\n".join(hits),
            )
        )
    for category, label in (
        ("menu_voice", "选角语音"),
        ("hero_voice", "局内英雄"),
        ("merchant_voice", "商人语音"),
    ):
        hits = sorted((k, v) for k, v in voices if v.startswith(category + "/"))
        if category == "merchant_voice" and not hits:
            continue
        message = f"已触发 {len(hits)} 个皮肤与事件组合" if hits else "尚无替换成功记录"
        rows.append(
            (
                "正常" if hits else "信息",
                label,
                message,
                "\n".join(k + " · " + v for k, v in hits)
                or "只统计该类替换实际启动播放的记录。请在对应场景触发一次后刷新。",
            )
        )
    messages = {
        "no-pack": "本局皮肤未匹配有语音的包",
        "opponent-no-pack": "对手皮肤未匹配语音包，保留原声",
        "opponent-unmapped": "对手语音事件未匹配",
        "opponent-played": "对手替换语音已开始播放",
        "hook-fallback": "按英雄事件匹配到已配置的语音",
        "no-audio-object": "游戏尚未提供英雄语音对象",
        "no-hook": "该角色没有这个语音事件",
        "no-guid": "事件没有可用的音频 ID",
        "unmapped": "事件 ID 或触发条件未匹配",
        "category": "事件类别不符",
        "play-failed": "替换音频未能开始播放",
        "native": "沿用游戏内部处理",
        "disabled": "非教程语音已关闭",
        "replay": "回放模式",
        "tutorial": "教程语音优先",
        "chance": "未达到游戏播放概率",
        "busy": "当前语音不可打断",
        "deferred": "检测到延迟重试",
    }
    for reason, events in sorted(decisions.items()):
        status = (
            "注意"
            if reason
            in {
                "no-pack",
                "opponent-unmapped",
                "no-audio-object",
                "no-guid",
                "unmapped",
                "category",
                "play-failed",
            }
            else "信息"
        )
        rows.append(
            (
                status,
                "语音判定",
                messages.get(reason, reason),
                "本次运行曾出现下列情况，同一皮肤和事件仅记录一次。\n" + "\n".join(sorted(events)),
            )
        )
    if not actions and not old_actions:
        rows.append(
            (
                "信息",
                "场景",
                "尚无动作记录",
                "进入相应场景后刷新。未配置的动作可能沿用游戏原有逻辑。",
            )
        )
    for (pack, scene), (status, action) in sorted(actions.items()):
        label = {"ok": "播放成功", "missing": "动作未能启动", "waiting": "尚未匹配到活动模型"}.get(
            status, status
        )
        rows.append(
            (
                {"ok": "正常", "missing": "错误"}.get(status, "注意"),
                SCENE.get(scene, scene),
                f"{label} · {action}",
                pack + "\n瞬时加载也可能暂时找不到模型，可稍后刷新。",
            )
        )
    for action in sorted(old_actions):
        rows.append(("正常", "场景", "已观察到动作播放", action))
    for body, level in issues.items():
        rows.append(("注意" if level == "Warning" else "错误", "插件日志", body[:74], body))
    return rows
