# Movie Portrait Pipeline

Capture close-up face frames from a movie playing in VLC, smart-crop them to a
portrait aspect ratio, and animate them into short videos using ComfyUI
(designed around a Wan 2.1 image-to-video workflow).

## Pipeline overview

1. **`capture_faces.py`** — Drives VLC via its HTTP interface to seek to
   random timestamps, takes snapshots, and uses OpenCV face detection to find
   frames containing a clear, reasonably large face. Keeps the best N frames,
   smart-cropped to your target portrait resolution (default 480x832) with
   the face's eyes positioned near the top third.

2. **`generate_videos.py`** — Uploads each cropped image to a running ComfyUI
   instance, patches a workflow (API format JSON) to use that image, queues
   the job, waits for completion, and downloads the resulting video. Tracks
   progress in `progress.json` so it can be safely paused (Ctrl+C) and
   resumed later, and recovers gracefully from crashes.

## Requirements

- **VLC** with the HTTP interface enabled (Tools → Preferences → All →
  Interface → Main interfaces → check "Web"). Default port 8080.
- **Python 3.10+** (the batch files assume it's available via the `py`
  launcher on Windows).
- **ComfyUI** running with its API reachable (default
  `http://127.0.0.1:8188`), with a workflow that includes:
  - a `LoadImage` node
  - a video output node (e.g. `VHS_VideoCombine`)
  - a `KSampler` node (for per-image seed randomization)
  - a positive-prompt `CLIPTextEncode` node

  Export your workflow in **API format**: enable Dev Mode in ComfyUI's
  settings, then use "Save (API Format)" from the workflow menu. Save it as
  `workflow.json` in this folder, or pass `--workflow <path>`.

## Setup

1. Start VLC with its HTTP interface enabled and the movie loaded. The
   easiest way is to launch VLC from the command line with the right flags
   already set, so you don't have to dig through Preferences each time.

   First, make sure the snapshot output folder already exists (VLC won't
   create it for you):

   ```
   mkdir "C:\path\to\Captures"
   ```

   Then launch VLC (adjust the VLC path, movie path, and `--snapshot-path` to
   match your setup):

   ```
   "C:\Program Files\VideoLAN\VLC\vlc.exe" "C:\path\to\movie.mkv" --extraintf=http --http-host=127.0.0.1 --http-port=8080 --http-password=vlc --snapshot-path="C:\path\to\Captures" --snapshot-format=png --play-and-pause
   ```

   - `--extraintf=http` enables the web/HTTP interface alongside the normal player
   - `--http-port=8080` and `--http-password=vlc` must match `--vlc-url` /
     `--vlc-password` passed to `capture_faces.py` (these are the defaults)
   - `--snapshot-path` must match the `--output` folder passed to
     `capture_faces.py`
   - `--play-and-pause` starts playback then immediately pauses, so VLC
     reports a valid duration without the movie actually running

   Leave this VLC window open while running `capture_faces.bat`.

2. Start ComfyUI and confirm its port (visible in its startup log / console
   window, or via `netstat -ano | findstr LISTENING`).

## Usage

### Step 1: Capture face frames

```
capture_faces.bat --output "C:\path\to\Captures" --target 100 --candidates 400
```

This creates `Captures\Cropped\run_<seed>\` containing the cropped portrait
images, named `face_01_areaNN.png` etc. (NN = percentage of frame the
detected face occupied).

Each run uses a random seed (printed at the start) and writes to its own
`run_<seed>` folder, so multiple runs won't overwrite each other. Pass
`--seed <number>` to reproduce a specific run.

Useful options:

| Option | Default | Description |
|---|---|---|
| `--candidates` | 60 | Number of random frames to sample |
| `--target` | 10 | Number of good face frames to keep |
| `--min-face-ratio` | 0.045 | Minimum face-area / frame-area to accept a frame |
| `--start-buffer` / `--end-buffer` | 120 | Seconds to skip at the start/end of the film |
| `--width` / `--height` | 480 / 832 | Output crop resolution |
| `--vlc-url` | http://127.0.0.1:8080 | VLC HTTP interface URL |
| `--vlc-password` | vlc | VLC HTTP interface password |

Run `py capture_faces.py --help` for the full list.

### Step 2: Generate videos

```
generate_videos.bat "C:\path\to\Captures\Cropped\run_482931"
```

This uploads each image to ComfyUI, runs your workflow on it, and saves the
resulting `.mp4` files to a `Videos` subfolder alongside the images.

Useful options:

| Option | Default | Description |
|---|---|---|
| `--comfy-url` | http://127.0.0.1:8188 | ComfyUI API URL |
| `--workflow` | `workflow.json` next to the script | Path to API-format workflow JSON |
| `--load-image-node` | 53 | Node ID of the LoadImage node |
| `--video-node` | 79 | Node ID of the video output node |
| `--seed-node` | 3 | Node ID of the KSampler node |
| `--prompt-node` | 6 | Node ID of the positive prompt node |
| `--prompt` | "person breathing softly..." | Positive prompt text for all generations |
| `--max-wait` | 1800 | Max seconds to wait per image |

Run `py generate_videos.py --help` for the full list.

### Pausing and resuming

Press **Ctrl+C** at any time. Progress is saved continuously to
`progress.json` in the output folder. Run the same command again to resume —
completed images are skipped, and any job interrupted mid-generation is
checked against ComfyUI's history before being re-queued.

## Notes

- VLC's snapshot directory must match the `--output` folder passed to
  `capture_faces.py` (set this in VLC: Tools → Preferences → Video → Video
  Snapshots → directory). Make sure the folder exists before running.
- If face detection misses faces or accepts too-small ones, tune
  `--min-face-ratio`, `--candidates`, and `--target`.
- Generation time per image depends heavily on your GPU; adjust `--max-wait`
  accordingly.
