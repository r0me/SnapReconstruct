# 📼 snapreconstruct
(ai slop but it works)
**Reassemble the long videos that Snapchat's data export chops into pieces.**

[![Python](https://img.shields.io/badge/python-3.8%2B-blue?logo=python&logoColor=white)](https://www.python.org/)
[![FFmpeg](https://img.shields.io/badge/requires-ffmpeg-007808?logo=ffmpeg&logoColor=white)](https://ffmpeg.org/)
[![tests](https://github.com/r0me/SnapReconstruct/actions/workflows/tests.yml/badge.svg)](https://github.com/r0me/SnapReconstruct/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-yellow.svg)](LICENSE)
[![No cloud](https://img.shields.io/badge/runs-100%25%20local-success)]()

When you download your data from Snapchat ([accounts.snapchat.com](https://accounts.snapchat.com) → *My Data*), every video longer than ~10 seconds arrives in `chat_media/` shredded into anonymous 10-second segment files — with **no metadata telling you which segments belong together or in what order**. A 50-second video becomes five files with unrelated random names, mixed in with hundreds of others.

`snapreconstruct` puts them back together, losslessly, with one command.

## ⬇️ Download (no Python needed)

Grab the zip for your computer from the [latest release](https://github.com/r0me/SnapReconstruct/releases/latest), unzip it, and double-click `snapreconstruct.exe` (Windows) or `Start SnapReconstruct.command` (Mac). ffmpeg is already included. `QUICKSTART.txt` in the zip walks through the first run, including the one-time "unverified developer" prompt on Windows and macOS.

| Your computer | Download |
|---|---|
| Windows 10/11 | `snapreconstruct-windows-x64.zip` |
| Mac with Apple chip (M1 or later) | `snapreconstruct-macos-arm64.zip` |
| Mac with Intel chip | `snapreconstruct-macos-x64.zip` |
| Linux (x86-64) | `snapreconstruct-linux-x64.zip` |

Prefer running from source? See [Requirements](#-requirements) and [Usage](#-usage) below.

```console
$ python3 snapreconstruct.py mydata~1786999390670

▶ Probing mydata~1786999390670/chat_media
  reading metadata ██████████████████████████ 332/332 100%
  done in 11.2s
  332 videos, 86 same-time clusters to examine

▶ Detecting segments (boundary-frame matching)
  comparing frames ██████████████████████████ 293/293 100%
  done in 58.4s
  291 segments form 85 split videos; 2 same-burst files are distinct videos

▶ Stitching 85 videos
  stitching ██████████████████████████ 85/85 100%
  done in 33.0s

▶ Renaming + copying 41 single-segment videos
  renaming + copying ██████████████████████████ 41/41 100%
  done in 0.1s

────────────────────────────────────────────────────────
✔ 85 videos reconstructed from 291 segments (42.9 min of footage)
✔ 41 single videos renamed + copied
✔ senders: bestfriend, myusername
• 2 burst files kept separate (same send time, different videos)
→ merged_videos
```

Live progress bars show the current file and an ETA; output degrades gracefully to plain log lines when piped or redirected.

---

## ✨ Features

- 🧩 **Automatic segment detection** — no manual sorting through hundreds of files
- 🖼️ **Correct ordering via computer vision** — segments are chained by matching the last frame of one against the first frame of the next
- 🔒 **Lossless by default** — merges use ffmpeg stream copy: zero re-encoding, zero quality loss
- 🎞️ **Handles Snapchat's quirks** — normalizes shuffled audio/video track order, and re-encodes only the rare video whose segments mix h264 + HEVC
- 🏷️ **Readable filenames with sender attribution** — `2025-11-16_20-42-53_username_4parts.mp4`, matched against your `snap_history.json` / `chat_history.json`
- 📚 **Complete output** — videos that were never split are copied in too (named `..._1part.mp4`), so the output folder holds every video with one consistent naming scheme (`--merged-only` to skip)
- 🧾 **Audit trail** — a `merge_report.json` maps every output back to its source segments
- ✅ **Self-verifying** — every merge is checked against the expected total duration
- 🕵️ **100% local & private** — your media never leaves your machine; originals are never modified

## 📦 Requirements

- Python 3.8+ (standard library only — `requirements.txt` exists for tooling but is intentionally empty)
- [ffmpeg / ffprobe](https://ffmpeg.org/download.html) on your `PATH` (or next to `snapreconstruct.py`)

## 🚀 Usage

```bash
python3 snapreconstruct.py [export_dir] [-o OUTPUT_DIR]
```

**No arguments needed** — run it bare and your system's folder picker opens to choose the export folder, then the output folder (Cancel on the output picker uses the default). Dialogs are tried in order: tkinter, zenity/kdialog (Linux), `choose folder` (macOS), FolderBrowserDialog (Windows), then a terminal prompt.

`export_dir` is your unzipped Snapchat export — the folder that contains `chat_media/` (and ideally `json/snap_history.json` + `json/chat_history.json`, used only to label who sent each video). Pointing at `chat_media` itself, or at a folder containing exactly one export, also works.

| Option | Default | Meaning |
|---|---|---|
| `export_dir` | folder picker | The unzipped export to process |
| `-o`, `--output` | folder picker, Cancel = `<export_dir>/../merged_videos` | Where merged videos and the report are written |
| `--merged-only` | off | Only write stitched videos; don't copy the single-segment ones into the output |

Merged files keep the original recording timestamp both in their mp4 metadata (`creation_time`) and file modification time, so they sort correctly in any gallery app.

### 🖱️ Prefer a window? Use the GUI

```bash
python3 snapreconstruct_gui.py
```

A simple window for people who'd rather not use the terminal. Pick **Everything** for the full archive or **Only the full-length videos**, choose your export, check where it will be saved, and press **Start**. It shows each step with a progress bar, a plain-English result, and a button to open what was made. "Show details" reveals the full log. It runs the same command-line tools underneath, so results are identical.

**More options** has the settings for a full archive: which kinds of files, dates, timezone, folders per month, smaller videos and a trial run. **Something with an archive you already made** rebuilds its pages, makes PDFs, spreadsheets or separate pages, merges it with another archive, checks its files, or lets you watch it on your phone. Only the `docker` command and `verify --accept` need the terminal.

Needs tkinter (bundled with the python.org installers for Windows and macOS; on Debian/Ubuntu run `sudo apt install python3-tk`).

## 🗂️ Full archive: chats, memories, stats and map

`snaparchiverecon.py` turns the whole export into an archive you open in your browser. Every split video is put back together first, so chats and galleries show it once, at full length.

```bash
python3 snaparchiverecon.py organize mydata.zip -o my-archive
```

Then open `my-archive/index.html`. It works offline, on a computer or a phone. Like the rest of this project it needs only Python 3.8+ and ffmpeg, nothing to `pip install`.

- 💬 **Chats** in time order, with photos, full-length videos and voice messages where they were sent. Search every message, or jump to a date
- 🖼️ **Media** gallery with filters by type, year, person, memories or chats, and a button that shows the file in its chat
- ✍️ **Text and stickers** (overlays) drawn back onto memories, each on its own part of a long video
- 📊 **Stats** with charts, plus everything else in the export as tables
- 🗺️ **Map** of your memories and location history, playable day by day. Street map tiles come from OpenStreetMap, only after you press the button
- 📍 Dates and places written into photos, readable file names, exact duplicates kept once

| Command | What it does |
|---|---|
| `organize EXPORT... -o ARCHIVE` | Make an archive. Takes ZIPs, an unzipped export, or a folder with several. If the archive exists, only what is new is added, so use it for newer exports and to continue after an interruption |
| `info EXPORT` | Show what an export contains |
| `pdf ARCHIVE` | PDFs of the statistics, photos and chats. Uses the Chrome, Edge, Chromium or Brave you already have |
| `spreadsheet ARCHIVE` | Statistics as Excel with charts, `--format ods` or `csv` |
| `pages ARCHIVE` | A separate page per topic and per chat |
| `merge ARCHIVE ARCHIVE -o NEW` | Merge archives |
| `verify ARCHIVE [--full]` | Find missing or changed files |
| `serve ARCHIVE` | Watch it on your phone over your home network, with a password |
| `docker ARCHIVE` | The same as a docker compose file, for a home server |
| `rebuild ARCHIVE` | Write the pages again, or change `--timezone` |
| `doctor` | Check that everything needed is installed |

Run it without a command to be asked what to do. Useful `organize` options: `--dry-run`, `--media memories,chat`, `--types photos,videos,voice`, `--since` / `--until`, `--timezone`, `--layout month`, `--no-overlays`, `--no-stitch`, and `--h265` for smaller files (slow and slightly lossy; by default videos are not re-encoded unless something is drawn on them or their parts use different codecs).

**How files find their chat.** Snapchat's message list names the files that belong to it, and that is used first. If the names don't match, a video goes to the message sent within two minutes of its recording time, and a photo to the only chat that is missing media that day. Both are labelled "Matched by time" or "Matched by day". What still fits nowhere is listed under "Not matched to a chat".

## 🔬 How it works

```mermaid
flowchart LR
    A["📁 chat_media/*.mp4<br>hundreds of segments"] --> B["⏱️ Cluster<br>by embedded creation_time<br>(segments of one video are<br>written seconds apart)"]
    B --> C["🖼️ Chain<br>compare last frame ↔ first frame<br>of every candidate pair"]
    C --> D["🔗 Order<br>greedy best-match chaining,<br>cycle-safe"]
    D --> E["🎬 Merge<br>ffmpeg concat, stream copy<br>(re-encode only if codecs mixed)"]
    E --> F["✅ Verify + name<br>duration check,<br>sender from history JSON"]
```

1. **Cluster** — `ffprobe` reads each mp4's embedded `creation_time`. Segments of one video are encoded back-to-back when it's sent, so they land within a few seconds of each other. Files created within 5 s on the same day form a candidate cluster.
2. **Chain** — creation time alone can't order segments (they're written near-simultaneously), and clusters can also contain *several* videos sent in one burst. So the tool extracts a 64×64 grayscale thumbnail of the **first and last frame** of every file and compares them pairwise. A true continuation matches the previous segment's final frame almost pixel-perfectly (mean difference typically < 5 on a 0–255 scale, up to ~25 with fast motion), while unrelated videos score 36+. That gap makes chaining unambiguous: pairs under the threshold of 30 are linked greedily, cycle-safe, each file getting at most one predecessor and one successor.
3. **Merge** — each chain is concatenated with ffmpeg's concat demuxer using `-c copy` (bit-for-bit lossless). Two Snapchat gotchas are handled:
   - some segments are muxed audio-track-first, others video-track-first — track order is normalized before concat, otherwise the output is silently corrupted;
   - occasionally one video's segments mix h264 and HEVC, which can't share an mp4 track — only these chains are re-encoded (x264 CRF 18).
4. **Verify & name** — every output's duration must match the sum of its parts within 0.5 s. Files are named `<timestamp>_<sender>_<Nparts>.mp4`; the sender is the author of the closest video/media event (within 120 s) in your export's history JSON.

## 📊 Output

```
merged_videos/
├── 2025-11-16_20-38-28_bestfriend_3parts.mp4
├── 2025-11-16_20-42-53_bestfriend_4parts.mp4
├── 2026-02-28_04-11-53_myusername_2parts.mp4
├── 2026-03-02_19-15-40_bestfriend_1part.mp4
└── merge_report.json
```

`_Nparts` files are stitched; `_1part` files are byte-identical copies of videos that were never split, renamed so the whole folder shares one scheme.

`merge_report.json`:

```json
{
 "merged": [
  {
   "output": "2025-11-16_20-42-53_bestfriend_4parts.mp4",
   "sender": "bestfriend",
   "duration": 39.31,
   "parts": ["2025-11-16_b~EiAS...mp4", "..."]
  }
 ],
 "singles": [
  {
   "output": "2026-03-02_19-15-40_bestfriend_1part.mp4",
   "sender": "bestfriend",
   "duration": 7.9,
   "parts": ["2026-03-02_b~EiAS...mp4"]
  }
 ],
 "errors": [],
 "standalone_in_bursts": ["files that shared a send-time but are separate videos"]
}
```

- **`singles`** — the never-split videos copied into the output (omitted with `--merged-only`).
- **`standalone_in_bursts`** — files that sat in the same time cluster but whose frames don't connect: several distinct videos sent in one message. They're still included in the output as `_1part` copies.
- The tool only creates new files and never modifies your export.

## ⚠️ Limitations

- Ordering relies on visual continuity at segment boundaries. A hard scene cut *exactly* on a 10-second boundary of a single recording could break a chain (in practice Snapchat segments are cut mid-recording, so boundaries always connect).
- Sender attribution needs the export's `json/` folder; without it, files are named with `unknown`.
- `snapreconstruct.py` only considers `.mp4` files in `chat_media/`; images and overlay files are ignored. `snaparchiverecon.py` handles those, and memories.

## 🧪 Tests

The test suite needs only Python and ffmpeg (with libx264 and libx265). It generates a small synthetic export on the fly, so no real Snapchat data is involved:

```bash
python -m unittest discover -s tests -t . -v
```

It covers clustering by creation time, ordering segments by frame continuity (with file names deliberately out of order), keeping unrelated clips from the same burst separate, merging a video whose parts mix h264 and HEVC, and a full CLI run. CI runs the same command on every push and pull request.

## 🛠️ Making a release

Push a version tag and GitHub Actions builds all four zips (PyInstaller + bundled static ffmpeg) and publishes them as a GitHub Release:

```bash
git tag v1.0.0 && git push origin v1.0.0
```

Running the *Build standalone release* workflow by hand from the Actions tab builds the zips as downloadable artifacts without publishing. The packaging bits live in `packaging/` and `.github/workflows/release.yml`.

## 📄 License

[MIT](LICENSE)

The map uses [Leaflet](https://leafletjs.com) (BSD-2-Clause, in `snaparchive/leaflet/`).

---

*Built because 10 seconds was never enough.*
