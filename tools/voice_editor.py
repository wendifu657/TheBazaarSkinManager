"""Non-destructive editing of a pack's logical voice events."""

import json
import shutil
import tkinter as tk
import wave
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from tkinter import filedialog, messagebox, ttk
from uuid import uuid4

from bazaar_skin_manager import sha256_file
from mod_studio_core import _audio_template, _wav_is_runtime_ready
from preview_media import EVENTS, Clip, inside
from studio_v2 import save_json
from voice_player import VoicePlayer


def convert_voice(source, output):
    import miniaudio

    if source.stat().st_size > 64 * 1024 * 1024:
        raise ValueError("语音文件超过 64 MB。")
    if source.suffix.lower() == ".wav" and _wav_is_runtime_ready(source):
        shutil.copyfile(source, output)
    else:
        info = miniaudio.get_file_info(str(source))
        if info.duration > 180:
            raise ValueError("单条语音最长 180 秒。")
        decoded = miniaudio.decode(source.read_bytes(), nchannels=1, sample_rate=22050)
        with wave.open(str(output), "wb") as dst:
            dst.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
            dst.writeframes(decoded.samples.tobytes())
    with wave.open(str(output), "rb") as src:
        if (
            not 0 < src.getnframes() <= 180 * 22050
            or len(src.readframes(src.getnframes())) != 2 * src.getnframes()
        ):
            raise ValueError("无效的语音长度。")


class VoiceDraft:
    def __init__(self, pack, target):
        self.pack = pack
        self.path = inside(pack, pack.state.get("audio_manifest") or "audio-manifest.json")
        template = _audio_template(pack.state["target"])
        self.original = self.path.read_bytes() if self.path.is_file() else None
        self.data = (
            json.loads(self.original.decode("utf-8-sig"))
            if self.original
            else {
                "schema_version": 1,
                "enabled": True,
                "target": template["target"],
                "audio_format": template["audio_format"],
                "playback": template["playback"],
                "fallback": "original",
                "routes": [],
            }
        )
        self.route_map = {r["logical_slot"]: r for r in self.data["routes"]}
        if len(self.route_map) != len(self.data["routes"]):
            raise ValueError("检测到重复的语音事件，未修改清单。")
        self.templates = {r["logical_slot"]: r for r in _audio_template(target)["routes"]}
        self.events = list(dict.fromkeys([*self.templates, *self.route_map]))
        self.tmp = TemporaryDirectory()
        self.pending = {}
        self.dirty = False

    def variants(self, event):
        return self.route_map.get(event, {}).get("variants", [])

    def file(self, variant):
        path = variant["file"]
        return self.pending.get(path) or inside(self.pack, path)

    def add(self, event, files, index=None):
        if index is not None and len(files) != 1:
            raise ValueError("替换时请选择一条语音。")
        additions = []
        for source in files:
            out = Path(self.tmp.name) / (uuid4().hex + ".wav")
            convert_voice(source, out)
            digest = sha256_file(out)
            relative = f"audio/user/{digest}.wav"
            self.pending[relative] = out
            additions.append(dict(file=relative, sha256=digest, weight=1, sample_name=source.stem))
        if not additions:
            return
        if event not in self.route_map:
            route = deepcopy(self.templates[event])
            route["variants"] = []
            self.route_map[event] = route
        items = self.variants(event)
        if index is None:
            items.extend(additions)
        else:
            for key in ["weight", "gain"]:
                if key in items[index]:
                    additions[0][key] = items[index][key]
            items[index] = additions[0]
        self.dirty = True

    def remove(self, event, index):
        self.variants(event).pop(index)
        self.dirty = True

    def settings(self, event, index, weight, gain):
        if not 1 <= weight <= 1000 or not 1 <= gain <= 100:
            raise ValueError("权重为 1–1000，音量为 1–100。")
        entry = self.variants(event)[index]
        if entry.get("weight", 1) != weight or entry.get("gain", 1) != gain / 100:
            entry.update(weight=weight, gain=gain / 100)
            self.dirty = True

    def save(self, enabled, gain):
        if not 1 <= gain <= 100:
            raise ValueError("皮肤总音量为 1–100。")
        current = self.path.read_bytes() if self.path.is_file() else None
        if current != self.original:
            raise RuntimeError("语音清单已在其他窗口修改，请重新打开。")
        data = deepcopy(self.data)
        data["enabled"] = bool(enabled)
        data["editable_v2"] = True
        data.setdefault("playback", {})["gain"] = gain / 100
        data["routes"] = [r for r in self.route_map.values() if r.get("variants")]
        for route in data["routes"]:
            for variant in route["variants"]:
                rel = variant["file"]
                if rel not in self.pending:
                    continue
                dest = inside(self.pack, rel)
                dest.parent.mkdir(parents=True, exist_ok=True)
                if not dest.exists():
                    shutil.copyfile(self.pending[rel], dest)
                if sha256_file(dest) != variant["sha256"]:
                    raise ValueError("新增语音校验失败。")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        save_json(self.path, data)
        relative = self.path.relative_to(self.pack.directory).as_posix()
        if self.pack.state.get("audio_manifest") != relative:
            self.pack.state["audio_manifest"] = relative
            save_json(self.pack.state_path, self.pack.state)
        self.dirty = False

    def close(self):
        self.tmp.cleanup()


class VoiceEditor:
    def __init__(self, audition, *, draft=None, parent=None):
        self.owner = audition
        audition.stop()
        self.in_creator = draft is not None
        pack = draft or audition.pack
        target = (
            pack.state["target"]
            if self.in_creator
            else audition.targets[list(audition.targets)[audition.hero.current()]]
        )
        self.draft = VoiceDraft(pack, target)
        self.player = VoicePlayer()
        self.volume = audition.volume.get() / 100
        self.top = t = tk.Toplevel(parent or audition.frame)
        t.title("语音管理   /   " + pack.state["pack"]["name"])
        t.configure(bg="white", padx=20, pady=18)
        t.geometry("760x615")
        t.minsize(700, 510)
        t.transient((parent or audition.app.root).winfo_toplevel())
        t.protocol("WM_DELETE_WINDOW", self.cancel)
        t.grab_set()
        self.current = None
        self._updating = False
        self.total = tk.IntVar(
            value=round(self.draft.data.get("playback", {}).get("gain", 0.8) * 100)
        )
        self.enabled = tk.BooleanVar(value=self.draft.data.get("enabled", True))
        self.weight = tk.IntVar(value=1)
        self.gain = tk.IntVar(value=100)
        heading = tk.Frame(t, bg="white")
        heading.pack(fill="x")
        audition.app.label(heading, "语音管理", 14, True).pack(side="left")
        ttk.Checkbutton(heading, text="启用替换", variable=self.enabled).pack(side="right")
        ttk.Spinbox(heading, from_=1, to=100, textvariable=self.total, width=5).pack(
            side="right", padx=10
        )
        audition.app.label(heading, "皮肤总音量 %").pack(side="right")
        audition.app.label(
            t, "按触发事件管理台词。移除最后一条后沿用游戏原声，修改应用于使用此皮肤的角色。", 9
        ).pack(anchor="w", pady=8)
        self.choice = ttk.Combobox(
            t,
            state="readonly",
            values=[EVENTS.get(k, k) + "    /    " + k for k in self.draft.events],
        )
        self.choice.pack(fill="x", pady=(0, 9))
        selected = None if self.in_creator else audition.chosen()
        event = audition.rows[selected].event if selected is not None else self.draft.events[0]
        self.event = event
        self.choice.current(self.draft.events.index(event))
        self.choice.bind("<<ComboboxSelected>>", lambda e: self.change_event())
        bottom = tk.Frame(t, bg="white")
        bottom.pack(side="bottom", fill="x", pady=(14, 0))
        ttk.Button(bottom, text="保存语音设置", style="Go.TButton", command=self.save).pack(
            side="right"
        )
        ttk.Button(bottom, text="取消", command=self.cancel).pack(side="right", padx=8)
        self.note = audition.app.label(bottom, "支持 WAV、MP3、FLAC、OGG，可多选添加。", 9)
        self.note.pack(side="left")
        row = tk.Frame(t, bg="white")
        row.pack(side="bottom", fill="x", pady=(12, 0))
        for label, func in [
            ("＋ 添加", lambda: self.add(False)),
            ("替换", lambda: self.add(True)),
            ("移除", self.remove),
            ("试听", self.listen),
            ("停止", self.player.stop),
        ]:
            ttk.Button(row, text=label, width=6, command=func).pack(side="left", padx=(0, 4))
        row = tk.Frame(t, bg="white")
        row.pack(side="bottom", fill="x", pady=(12, 0))
        for label, var, limit in [("播放权重", self.weight, 1000), ("单条音量 %", self.gain, 100)]:
            audition.app.label(row, label).pack(side="left")
            ttk.Spinbox(row, from_=1, to=limit, textvariable=var, width=6).pack(
                side="left", padx=(6, 18)
            )
        self.prob = audition.app.label(row, "")
        self.prob.pack(side="left")
        self.list = audition.app.table(
            t, [("台词", 300), ("权重", 65), ("抽中概率", 96), ("音量", 66)], "browse"
        )
        self.list.bind("<<TreeviewSelect>>", lambda e: self.select())
        self.list.bind("<Double-Button-1>", lambda e: self.listen())
        self.refresh(max(0, audition.rows[selected].number - 1) if selected is not None else 0)
        for var in (self.weight, self.gain, self.total, self.enabled):
            var.trace_add("write", self.on_edit)

    def on_edit(self, *args):
        if self._updating:
            return
        self.draft.dirty = True
        try:
            self.commit()
        except (ValueError, tk.TclError):
            return
        self.update_rows()

    def commit(self):
        if self.current is not None:
            self.draft.settings(self.event, self.current, self.weight.get(), self.gain.get())

    def update_rows(self):
        items = self.draft.variants(self.event)
        total = sum(v.get("weight", 1) for v in items)
        for i, v in enumerate(items):
            weight = v.get("weight", 1)
            values = (
                v.get("sample_name") or Path(v["file"]).stem,
                weight,
                f"{weight / total:.1%}",
                f"{v.get('gain', 1):.0%}",
            )
            if self.list.exists(str(i)):
                self.list.item(str(i), values=values)
            else:
                self.list.insert("", "end", str(i), values=values)
        self.prob.configure(text=f"共 {len(items)} 条" if items else "沿用游戏原声")

    def refresh(self, index=0):
        self.current = None
        self.list.delete(*self.list.get_children())
        self.update_rows()
        if self.list.get_children():
            iid = str(min(index, len(self.list.get_children()) - 1))
            self.list.selection_set(iid)
            self.list.see(iid)
        self.select()

    def change_event(self):
        self.player.stop()
        self.event = self.draft.events[self.choice.current()]
        self.refresh()

    def select(self):
        if not self.list.selection():
            return
        i = int(self.list.selection()[0])
        if self.current == i:
            return
        self.player.stop()
        self.current = i
        v = self.draft.variants(self.event)[i]
        self._updating = True
        self.weight.set(v.get("weight", 1))
        self.gain.set(round(100 * v.get("gain", 1)))
        self._updating = False

    def add(self, replace):
        if replace and self.current is None:
            return
        pick = filedialog.askopenfilename if replace else filedialog.askopenfilenames
        files = pick(parent=self.top, filetypes=[("音频", "*.wav *.mp3 *.flac *.ogg")])
        if not files:
            return
        self.player.stop()
        index = self.current if replace else len(self.draft.variants(self.event))
        try:
            self.draft.add(
                self.event,
                [Path(files)] if replace else list(map(Path, files)),
                index if replace else None,
            )
            self.refresh(index)
        except Exception as exc:
            messagebox.showerror("导入失败", str(exc), parent=self.top)

    def remove(self):
        if self.current is not None:
            self.player.stop()
            self.draft.remove(self.event, self.current)
            self.refresh(self.current)

    def listen(self):
        if self.current is None:
            return
        self.commit()
        v = self.draft.variants(self.event)[self.current]
        clip = Clip(
            self.event,
            self.current + 1,
            self.draft.file(v),
            0,
            self.total.get() / 100 * v.get("gain", 1),
            "",
            "",
            v.get("sha256", ""),
        )
        self.player.play(clip, self.volume)

    def save(self):
        try:
            self.commit()
            self.draft.save(self.enabled.get(), self.total.get())
        except Exception as exc:
            messagebox.showerror("无法保存", str(exc), parent=self.top)
            return
        self.finish()
        if self.in_creator:
            return
        self.owner.load(self.owner.pack)
        self.owner.app.status.set("语音配置已保存。原文件保留，下次部署时生效。")

    def cancel(self):
        if not self.draft.dirty or messagebox.askyesno(
            "放弃修改", "放弃尚未保存的语音修改？", parent=self.top
        ):
            self.finish()

    def finish(self):
        self.player.stop()
        self.draft.close()
        self.top.destroy()
