"""A single Windows waveOut stream. Gain is applied to our own PCM, never the device."""

import ctypes as c
import wave
from array import array

from bazaar_skin_manager import sha256_file


class WaveFormat(c.Structure):
    _pack_ = 1
    _fields_ = [
        ("type", c.c_ushort),
        ("channels", c.c_ushort),
        ("rate", c.c_uint),
        ("bps", c.c_uint),
        ("align", c.c_ushort),
        ("bits", c.c_ushort),
        ("extra", c.c_ushort),
    ]


class WaveHeader(c.Structure):
    _fields_ = [
        ("data", c.c_void_p),
        ("length", c.c_uint),
        ("recorded", c.c_uint),
        ("user", c.c_size_t),
        ("flags", c.c_uint),
        ("loops", c.c_uint),
        ("next", c.c_void_p),
        ("reserved", c.c_size_t),
    ]


api = c.WinDLL("winmm")
for name, types in {
    "Open": [
        c.POINTER(c.c_void_p),
        c.c_uint,
        c.POINTER(WaveFormat),
        c.c_size_t,
        c.c_size_t,
        c.c_uint,
    ],
    "PrepareHeader": [c.c_void_p, c.POINTER(WaveHeader), c.c_uint],
    "UnprepareHeader": [c.c_void_p, c.POINTER(WaveHeader), c.c_uint],
    "Write": [c.c_void_p, c.POINTER(WaveHeader), c.c_uint],
    "GetPosition": [c.c_void_p, c.c_void_p, c.c_uint],
    "Reset": [c.c_void_p],
    "Close": [c.c_void_p],
    "Pause": [c.c_void_p],
    "Restart": [c.c_void_p],
}.items():
    getattr(api, "waveOut" + name).argtypes = types


def checked(code):
    if code:
        message = c.create_unicode_buffer(256)
        api.waveOutGetErrorTextW(code, message, 256)
        raise OSError(f"无法播放语音 ({code}) {message.value}")


class VoicePlayer:
    def __init__(self):
        self.handle = c.c_void_p()
        self.paused = False
        self.header = None
        self.buffer = None
        self.offset = 0
        self.rate = 0
        self.channels = 0

    @property
    def active(self):
        return bool(self.handle)

    @property
    def done(self):
        return self.header is not None and bool(self.header.flags & 1)

    def stop(self):
        if self.active:
            checked(api.waveOutReset(self.handle))
            if self.header is not None and self.header.flags & 2:
                checked(
                    api.waveOutUnprepareHeader(
                        self.handle, c.byref(self.header), c.sizeof(self.header)
                    )
                )
            checked(api.waveOutClose(self.handle))
        self.handle = c.c_void_p()
        self.paused = False
        self.buffer = self.header = None

    def pause(self):
        if self.active:
            suspend = api.waveOutRestart if self.paused else api.waveOutPause
            checked(suspend(self.handle))
            self.paused = not self.paused

    def position(self):
        if not self.active:
            return 0.0
        time = (c.c_uint * 3)(2, 0, 0)  # TIME_SAMPLES; a driver can return TIME_MS or TIME_BYTES
        checked(api.waveOutGetPosition(self.handle, c.byref(time), c.sizeof(time)))
        units = {1: 1000, 2: self.rate, 4: self.rate * self.channels * 2}
        return self.offset + time[1] / units.get(time[0], self.rate)

    def play(self, clip, volume=1.0, offset=0.0):
        self.stop()
        if not clip.path:
            raise ValueError("此事件没有可试听的替换音频")
        if clip.digest and sha256_file(clip.path).lower() != clip.digest.lower():
            raise ValueError("音频文件与皮肤清单校验值不一致")
        with wave.open(str(clip.path), "rb") as w:
            self.rate = w.getframerate()
            self.channels = w.getnchannels()
            if (
                w.getsampwidth() != 2
                or self.channels not in (1, 2)
                or not 8000 <= self.rate <= 96000
            ):
                raise ValueError("需要 PCM 16 位 WAV 音频")
            count = w.getnframes()
            if not 0 < count <= 180 * self.rate:
                raise ValueError("语音长度无效")
            start = max(0, min(int(offset * self.rate), count - 1))
            self.offset = start / self.rate
            w.setpos(start)
            data = w.readframes(count - start)
            if len(data) != (count - start) * self.channels * 2:
                raise ValueError("语音文件不完整")
        gain = max(0, min(1, float(volume) * clip.gain))
        if gain != 1:
            data = array("h", (int(x * gain) for x in memoryview(data).cast("h"))).tobytes()
        align = self.channels * 2
        fmt = WaveFormat(1, self.channels, self.rate, self.rate * align, align, 16, 0)
        checked(api.waveOutOpen(c.byref(self.handle), 0xFFFFFFFF, c.byref(fmt), 0, 0, 0))
        try:
            self.buffer = c.create_string_buffer(data)
            self.header = WaveHeader(c.addressof(self.buffer), len(data))
            checked(
                api.waveOutPrepareHeader(self.handle, c.byref(self.header), c.sizeof(self.header))
            )
            checked(api.waveOutWrite(self.handle, c.byref(self.header), c.sizeof(self.header)))
        except Exception:
            self.stop()
            raise
