# cinch_win.py

A Cinch Audio Recorder-style tool for Windows. It records whatever your computer is playing, splits it into one MP3 per song, and tags each file with title, artist, album and cover art. The Linux version is `cinch_linux.py`.

## How it works

- **Audio capture:** WASAPI loopback (via PyAudioWPatch) records the output of your speakers or headphones. You don't need "Stereo Mix" or a virtual cable.
- **Song detection:** Windows' System Media Transport Controls (the "now playing" info behind the volume flyout) report the current title, artist, album, art and length. Spotify, most browsers, VLC and similar players use it.
- **Output:** each song is encoded to MP3 with ffmpeg, tagged with mutagen, and saved as `Artist - Title.mp3`.
- **Cleanup:** partial songs (skipped, paused, or already underway when you started), ads and clips under 30 seconds are discarded.

## Requirements

- Windows 10 or 11
- Python 3.9 to 3.12 (recommended; see Troubleshooting for newer versions)
- ffmpeg on your PATH

## Setup

1. **Install Python** from [python.org](https://www.python.org/downloads/). Tick "Add Python to PATH" in the installer.
2. **Install ffmpeg.** In a terminal:
   ```
   winget install Gyan.FFmpeg
   ```
   Then close and reopen the terminal. Check it worked with `ffmpeg -version`.
3. **Install the Python packages:**
   ```
   pip install PyAudioWPatch winsdk mutagen
   ```
4. Put `cinch_win.py` in a folder and open a terminal there.

## Usage

Start the script, then start your playlist from the beginning of a song:

```
python cinch_win.py
```

Press **Ctrl+C** to stop. Files are saved to `C:\Users\<you>\Music\Recordings` by default.

### Options

| Option | What it does |
|---|---|
| `-o, --output FOLDER` | Where to save files |
| `-p, --player NAME` | Only follow one app, e.g. `spotify`, `chrome`, `vlc` |
| `-d, --device NAME` | Record from a specific loopback device (part of its name) |
| `--min-seconds N` | Discard clips shorter than N seconds (default 30) |
| `--keep-partial` | Also keep incomplete songs |
| `--delay SECONDS` | Audio held back to absorb detection lag (default 0.8) |
| `--list-devices` | Show available loopback devices and exit |
| `--list-players` | Show apps reporting media info and exit |

Examples:

```
python cinch_win.py -p spotify -o "D:\Music\Rips"
python cinch_win.py --list-players
python cinch_win.py -d "Headphones"
```

## Tips

- **Use `-p`** when more than one app plays media. Otherwise Windows picks whichever one it considers current, and other apps' track changes can split your recording.
- **Don't change the volume in Windows or play other sounds** (notifications, videos) while recording. Loopback captures everything the output device plays. The player's own volume slider is safe if you leave it fixed.
- **Mute isn't safe.** Windows' master volume or mute affects what loopback captures on some devices, so leave them alone.
- **Start from the beginning of a song.** The song in progress when you launch the script is discarded unless you use `--keep-partial`.
- **Run it in real time.** Recording takes as long as the music does.

## Troubleshooting

**`ffmpeg not found on PATH`**
Reopen the terminal after installing ffmpeg. Check with `ffmpeg -version`.

**`winsdk` won't install (usually on Python 3.13 or newer)**
Either use Python 3.12 or older, or install the maintained replacement, which the script also supports:
```
pip install winrt-runtime winrt-Windows.Media.Control winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Storage.Streams
```

**Nothing happens, or "Waiting for music..." never changes**
Run `python cinch_win.py --list-players` while music is playing. If your app isn't listed, it doesn't report track info to Windows, and the script can't split or tag its songs. Spotify's desktop app does. Some web players only report when their tab is playing in Chrome or Edge.

**Wrong device recorded, or silent files**
Run `--list-devices`, then pass part of the right name with `-d`. The default is your Windows default output.

**Songs start or end slightly clipped**
Increase `--delay` (try 1.2). A longer delay absorbs more lag in track-change detection.

**Wrong or missing tags and no cover art**
Tags come straight from the player. Browser players often report poor metadata, and art sometimes arrives late or not at all. Files without art are still saved and tagged. You can fix tags afterwards with [MusicBrainz Picard](https://picard.musicbrainz.org/).

**Every song is skipped as "incomplete"**
Some players report the wrong length. Try `--keep-partial`, or check that the first song was not skipped or paused.

## Notes

- This port was written without access to a Windows machine, so it's untested there. If something fails, send the error message and the output of `--list-players` and `--list-devices`.
- Record only what you have the right to record. Check the terms of your streaming service.
