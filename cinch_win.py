#!/usr/bin/env python3
"""
cinch_win.py - record system audio on Windows and auto-split/tag songs
(a Cinch Audio Recorder-style tool). Windows port of cinch_linux.py.

* Audio: WASAPI loopback (records what your speakers/headphones play) via PyAudioWPatch.
* Track info: Windows System Media Transport Controls (SMTC), the same source that feeds the
  volume-flyout "now playing" widget. Spotify, browsers, VLC, etc. report to it.
* Output: MP3 files named "Artist - Title.mp3" with ID3 tags and cover art when available.

See README.md for setup. Usage:
  python cinch_win.py
  python cinch_win.py -o D:\\Music\\Rips -p spotify
  python cinch_win.py --list-devices
  python cinch_win.py --list-players
Press Ctrl+C to stop.
"""
import argparse
import asyncio
import collections
import math
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse  # noqa: F401  (kept for parity with the Linux version)
from pathlib import Path

try:
    from mutagen.id3 import ID3, TIT2, TPE1, TALB, APIC, ID3NoHeaderError
except ImportError:
    sys.exit("Missing package: pip install mutagen")

try:
    import pyaudiowpatch as pyaudio
except ImportError:
    sys.exit("Missing package: pip install PyAudioWPatch")

try:
    from winsdk.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as MediaManager,
    )
    from winsdk.windows.storage.streams import Buffer, DataReader, InputStreamOptions
except ImportError:
    try:
        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as MediaManager,
        )
        from winrt.windows.storage.streams import Buffer, DataReader, InputStreamOptions
    except ImportError:
        sys.exit("Missing package: pip install winsdk   (see README for the winrt alternative)")

AD_TITLES = {"advertisement", "spotify", "ad"}
PLAYING, PAUSED = 4, 5          # SMTC PlaybackStatus values
CHUNK_FRAMES = 1024
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# ----------------------------------------------------------------------------- helpers
def safe(name):
    name = re.sub(r'[\\/:*?"<>|]', "_", name).strip(" .")
    return name or "Unknown"


# ----------------------------------------------------------------------------- audio capture
def pick_loopback(p, wanted=None):
    try:
        wasapi = p.get_host_api_info_by_type(pyaudio.paWASAPI)
    except OSError:
        sys.exit("WASAPI is not available on this system.")
    loopbacks = list(p.get_loopback_device_info_generator())
    if wanted:
        for lb in loopbacks:
            if wanted.lower() in lb["name"].lower():
                return lb
        sys.exit(f'No loopback device matching "{wanted}". Use --list-devices.')
    speakers = p.get_device_info_by_index(wasapi["defaultOutputDevice"])
    if speakers.get("isLoopbackDevice"):
        return speakers
    for lb in loopbacks:
        if speakers["name"] in lb["name"]:
            return lb
    sys.exit("Could not find a loopback device for your default output. Use --list-devices.")


class Recorder:
    """
    Keeps one audio stream open all the time. Audio flows through a short delay line
    (`delay` seconds). The delay absorbs the lag before a track change is detected, so the
    end of one song doesn't leak into the next file and the start of a song isn't clipped.
    """

    def __init__(self, outdir, device, delay, min_seconds, keep_partial):
        self.outdir = Path(outdir)
        self.min_seconds, self.keep_partial = min_seconds, keep_partial
        self.ffmpeg = shutil.which("ffmpeg") or sys.exit("ffmpeg not found on PATH (see README).")

        self.p = pyaudio.PyAudio()
        dev = pick_loopback(self.p, device)
        self.rate = int(dev["defaultSampleRate"])
        self.channels = int(dev["maxInputChannels"])
        print(f"Capturing: {dev['name']} ({self.rate} Hz, {self.channels} ch)")

        self.delay_chunks = max(1, math.ceil(delay * self.rate / CHUNK_FRAMES))
        self.dq = collections.deque()
        self.q = queue.Queue()
        self.lock = threading.Lock()
        self.proc = None
        self.track = None
        self.key = None
        self.tmp = None
        self.started = 0.0
        self.first = True
        self.running = True

        self.stream = self.p.open(
            format=pyaudio.paInt16, channels=self.channels, rate=self.rate,
            frames_per_buffer=CHUNK_FRAMES, input=True, input_device_index=dev["index"],
            stream_callback=self._callback)
        self.thread = threading.Thread(target=self._writer, daemon=True)
        self.thread.start()

    def _callback(self, in_data, frame_count, time_info, status):
        self.q.put(in_data)
        return (None, pyaudio.paContinue)

    def _writer(self):
        while self.running:
            try:
                data = self.q.get(timeout=0.2)
            except queue.Empty:
                continue
            with self.lock:
                self.dq.append(data)
                while len(self.dq) > self.delay_chunks:
                    old = self.dq.popleft()
                    if self.proc:
                        try:
                            self.proc.stdin.write(old)
                        except (BrokenPipeError, OSError, ValueError):
                            pass

    # -- recording control
    def start(self, track):
        fd, tmp = tempfile.mkstemp(suffix=".mp3", prefix="rec_")
        os.close(fd)
        proc = subprocess.Popen(
            [self.ffmpeg, "-y", "-loglevel", "error",
             "-f", "s16le", "-ar", str(self.rate), "-ac", str(self.channels), "-i", "pipe:0",
             "-ac", "2", "-c:a", "libmp3lame", "-q:a", "2", tmp],
            stdin=subprocess.PIPE, creationflags=NO_WINDOW)
        with self.lock:
            for chunk in self.dq:          # the delay line holds this song's first moments
                proc.stdin.write(chunk)
            self.proc, self.tmp = proc, tmp
        self.track, self.key, self.started = track, (track["artist"], track["title"]), time.time()
        print(f"[rec ] {track['artist']} - {track['title']}")

    def stop(self, discard=False, clear=False):
        if not self.proc:
            return
        with self.lock:
            proc, tmp = self.proc, self.tmp
            self.proc = None
            if clear:
                self.dq.clear()
        try:
            proc.stdin.close()
        except Exception:
            pass
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()

        elapsed = time.time() - self.started
        track, first = self.track, self.first
        self.track = self.key = self.tmp = None
        self.first = False

        reason = None
        if discard:
            reason = "interrupted"
        elif elapsed < self.min_seconds:
            reason = "too short"
        elif track["title"].lower() in AD_TITLES:
            reason = "ad"
        elif not self.keep_partial:
            if track["length"]:
                if elapsed < track["length"] * 0.9:
                    reason = "incomplete (skipped, paused or started mid-song)"
            elif first:
                reason = "partial (started mid-song)"
        if reason:
            print(f"[skip] {track['artist']} - {track['title']}: {reason}")
            os.remove(tmp)
            return
        self.finalize(track, tmp)

    def finalize(self, t, tmp):
        try:
            tags = ID3(tmp)
        except ID3NoHeaderError:
            tags = ID3()
        tags.add(TIT2(encoding=3, text=t["title"]))
        tags.add(TPE1(encoding=3, text=t["artist"]))
        if t["album"]:
            tags.add(TALB(encoding=3, text=t["album"]))
        if t["art"]:
            mime = "image/png" if t["art"][:4] == b"\x89PNG" else "image/jpeg"
            tags.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=t["art"]))
        tags.save(tmp, v2_version=3)

        self.outdir.mkdir(parents=True, exist_ok=True)
        base = f"{safe(t['artist'])} - {safe(t['title'])}"
        dest, n = self.outdir / f"{base}.mp3", 1
        while dest.exists():
            n += 1
            dest = self.outdir / f"{base} ({n}).mp3"
        shutil.move(tmp, str(dest))
        print(f"[save] {dest}")

    def close(self):
        self.stop(discard=True)
        self.running = False
        try:
            self.stream.stop_stream()
            self.stream.close()
        except Exception:
            pass
        self.p.terminate()


# ----------------------------------------------------------------------------- SMTC (track info)
def find_session(manager, player):
    if player:
        for s in manager.get_sessions():
            if player.lower() in (s.source_app_user_model_id or "").lower():
                return s
        return None
    return manager.get_current_session()


async def read_state(manager, player):
    session = find_session(manager, player)
    if session is None:
        return None
    try:
        status = int(session.get_playback_info().playback_status)
        props = await session.try_get_media_properties_async()
        length = 0.0
        try:
            tl = session.get_timeline_properties()
            length = (tl.end_time - tl.start_time).total_seconds()
        except Exception:
            pass
        return {"status": status, "artist": props.artist or "", "title": props.title or "",
                "album": props.album_title or "", "length": length,
                "thumb": props.thumbnail}
    except Exception:
        return None


async def read_art(thumb_ref):
    if thumb_ref is None:
        return None
    try:
        stream = await thumb_ref.open_read_async()
        buf = Buffer(5_000_000)
        await stream.read_async(buf, buf.capacity, InputStreamOptions.READ_AHEAD)
        reader = DataReader.from_buffer(buf)
        data = bytes(bytearray(reader.read_buffer(buf.length)))
        return data or None
    except Exception:
        return None


async def list_players():
    manager = await MediaManager.request_async()
    sessions = list(manager.get_sessions())
    if not sessions:
        print("No media sessions found. Start playing something first.")
    for s in sessions:
        print(s.source_app_user_model_id)


# ----------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Cinch-style recorder for Windows")
    ap.add_argument("-o", "--output", default=str(Path.home() / "Music" / "Recordings"))
    ap.add_argument("-p", "--player", help='part of the app name, e.g. "spotify", "chrome", "vlc"')
    ap.add_argument("-d", "--device", help="part of a loopback device name (see --list-devices)")
    ap.add_argument("--min-seconds", type=int, default=30, help="discard clips shorter than this")
    ap.add_argument("--keep-partial", action="store_true", help="also keep incomplete songs")
    ap.add_argument("--delay", type=float, default=0.8,
                    help="seconds of audio held back to absorb track-change detection lag")
    ap.add_argument("--list-devices", action="store_true", help="show loopback devices and exit")
    ap.add_argument("--list-players", action="store_true", help="show media apps and exit")
    args = ap.parse_args()

    if args.list_devices:
        p = pyaudio.PyAudio()
        for lb in p.get_loopback_device_info_generator():
            print(lb["name"])
        p.terminate()
        return
    loop = asyncio.new_event_loop()
    if args.list_players:
        loop.run_until_complete(list_players())
        return

    rec = Recorder(args.output, args.device, args.delay, args.min_seconds, args.keep_partial)
    manager = loop.run_until_complete(MediaManager.request_async())
    print(f"Saving to {args.output}\nWaiting for music... (Ctrl+C to stop)")

    candidate, stable, art_tries = None, 0, 0
    try:
        while True:
            time.sleep(0.25)
            st = loop.run_until_complete(read_state(manager, args.player))

            if not st or st["status"] != PLAYING:
                candidate, stable = None, 0
                if rec.proc:
                    paused_unknown = bool(st) and st["status"] == PAUSED and not rec.track["length"]
                    rec.stop(discard=paused_unknown, clear=True)
                continue

            key = (st["artist"] or "Unknown Artist", st["title"] or "Unknown Title")

            if rec.proc and key == rec.key:
                candidate, stable = None, 0
                if st["length"] > 0:
                    rec.track["length"] = st["length"]
                if not rec.track["art"] and art_tries < 8:   # art often arrives late
                    art_tries += 1
                    rec.track["art"] = loop.run_until_complete(read_art(st["thumb"]))
                continue

            # a different song: wait until the info is stable for a moment
            if key == candidate:
                stable += 1
            else:
                candidate, stable = key, 1
            if stable < 2:
                continue

            if rec.proc:
                rec.stop()
            art_tries = 0
            track = {"artist": key[0], "title": key[1], "album": st["album"],
                     "length": st["length"], "art": loop.run_until_complete(read_art(st["thumb"]))}
            rec.start(track)
            candidate, stable = None, 0
    except KeyboardInterrupt:
        pass
    finally:
        rec.close()
        print("Done.")


if __name__ == "__main__":
    main()
