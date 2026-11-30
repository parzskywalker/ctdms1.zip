"""Adds a Hindi voice to the 4 silent Guma manager videos and joins them into one full video.

  python guma_voice.py <g1|g2|g3|g4|join> [voice]   (video venv; voice hi-IN-MadhurNeural or hi-IN-SwaraNeural)
  The 4 parts can run at the same time (one process each); "join" then makes the full video.

Voice: Microsoft's free online neural voice (edge-tts) - each step's line (Devanagari, scratchpad voice\\dev_gN.json)
is spoken at the step's start time from the .srt; a line longer than its step is spoken a little faster to fit."""
from __future__ import annotations

import asyncio
import json
import re
import subprocess
import sys
import wave
from pathlib import Path

import edge_tts
import imageio_ffmpeg

FF = imageio_ffmpeg.get_ffmpeg_exe()
WHAT = sys.argv[1]
VOICE = sys.argv[2] if len(sys.argv) > 2 else "hi-IN-MadhurNeural"
SRC = Path(r"D:\claude code\pilot_docs\videos\manual_v1.9")
OUT = SRC / "voiced"
WORK = Path(r"C:\Users\Admin\AppData\Local\Temp\claude\b209c825a13a9dad\130a96c5-5f7f-49ca-af04-e5fdcfcc1dbd\scratchpad\voice")
RATE = 24000
PARTS = [("g1", "05_Guma_Manager_Part1_Normal_Day", "Part 1 of 4 - The normal day"),
         ("g2", "05_Guma_Manager_Part2_Changes_Additions", "Part 2 of 4 - Changes and additions"),
         ("g3", "05_Guma_Manager_Part3_Loading_Problems", "Part 3 of 4 - Problems while loading"),
         ("g4", "05_Guma_Manager_Part4_Errors_Checks", "Part 4 of 4 - Errors, checks and control")]
TITLE = "CTDMS 1.9 Guma Depot Manager"


def ff(*args):
    r = subprocess.run([FF, "-loglevel", "error", "-y", *map(str, args)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-800:]


def duration(path: Path) -> float:
    err = subprocess.run([FF, "-i", str(path)], capture_output=True, text=True).stderr
    h, m, s = re.search(r"Duration: (\d+):(\d+):([\d.]+)", err).groups()
    return int(h) * 3600 + int(m) * 60 + float(s)


def srt_starts(path: Path) -> list[float]:
    out = []
    for h, m, s, ms in re.findall(r"(\d+):(\d+):(\d+),(\d+) -->", path.read_text(encoding="utf-8")):
        out.append(int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000)
    return out


async def speak(text: str, rate: int, mp3: Path):
    await edge_tts.Communicate(text, VOICE, rate=f"{rate:+d}%").save(str(mp3))


def clip(text: str, slot: float, base: Path) -> Path:
    """Spoken line as a 24 kHz mono wav that fits in `slot` seconds (faster speech, then a small speed-up)."""
    wav = base.with_suffix(".wav")
    for rate in (0, 12, 25):
        asyncio.run(speak(text, rate, base.with_suffix(".mp3")))
        ff("-i", base.with_suffix(".mp3"), "-ac", 1, "-ar", RATE, wav)
        d = duration(wav)
        if d <= slot - 0.3:
            return wav
    f = min(1.35, d / max(slot - 0.3, 0.5))  # shortcut: beyond 1.35x it gets hard to follow; the line runs over a little
    ff("-i", base.with_suffix(".mp3"), "-filter:a", f"atempo={f:.3f}", "-ac", 1, "-ar", RATE, wav)
    return wav


def voice_part(key: str, name: str) -> Path:
    mp4, srt = SRC / f"{name}.mp4", SRC / f"{name}.srt"
    lines = json.loads((WORK / f"dev_{key}.json").read_text(encoding="utf-8"))
    starts, total = srt_starts(srt), duration(mp4)
    assert len(starts) == len(lines), (key, len(starts), len(lines))
    pcm = bytearray(int(total * RATE) * 2)
    over = 0
    for i, (t, ln) in enumerate(zip(starts, lines)):
        slot = (starts[i + 1] if i + 1 < len(starts) else total) - t
        w = clip(ln["dev"], slot, WORK / key / f"{i:03d}")
        with wave.open(str(w)) as r:
            data = r.readframes(r.getnframes())
        over += len(data) / 2 / RATE > slot
        at = int((t + 0.25) * RATE) * 2
        data = data[: max(0, len(pcm) - at)]
        pcm[at:at + len(data)] = data
    track = WORK / f"{key}_voice.wav"
    with wave.open(str(track), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE), w.writeframes(bytes(pcm))
    print(key, len(lines), "lines,", over, "run over their step")
    return track


def part_out(label: str) -> Path:
    return OUT / f"{TITLE} - {label} (Hindi voice).mp4"


def main():
    OUT.mkdir(exist_ok=True)
    if WHAT != "join":
        key, name, label = next(p for p in PARTS if p[0] == WHAT)
        (WORK / key).mkdir(parents=True, exist_ok=True)
        track = voice_part(key, name)
        ff("-i", SRC / f"{name}.mp4", "-i", track, "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
           "-metadata", f"title={TITLE} - {label}", part_out(label))
        print(f"{duration(part_out(label)):7.1f}s  {part_out(label).name}")
        return
    # one full video: the 4 parts back to back, with a chapter per part
    done = [(part_out(label), label) for _, _, label in PARTS]
    lst, meta, t = WORK / "concat.txt", WORK / "chapters.txt", 0.0
    lst.write_text("".join(f"file '{p.as_posix()}'\n" for p, _ in done), encoding="utf-8")
    chap = [";FFMETADATA1", f"title={TITLE} - Full manual (Parts 1-4)"]
    for p, label in done:
        d = duration(p)
        chap += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={int(t * 1000)}", f"END={int((t + d) * 1000)}", f"title={label}"]
        t += d
    meta.write_text("\n".join(chap) + "\n", encoding="utf-8")
    full = OUT / f"{TITLE} - Full manual, Parts 1-4 (Hindi voice).mp4"
    ff("-f", "concat", "-safe", 0, "-i", lst, "-i", meta, "-map_metadata", 1, "-map_chapters", 1, "-c", "copy", full)
    print(f"{duration(full):7.1f}s  {full.name}")


if __name__ == "__main__":
    main()
