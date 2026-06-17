"""
capture_faces.py - Seek through a movie playing in VLC, detect close-up faces
with OpenCV, and save smart-cropped portrait images.

Prerequisites:
    - VLC must be running with its HTTP interface enabled, with the target
      movie already loaded and playing/paused.
    - Python packages: pillow, opencv-python

Usage:
    py capture_faces.py --output OUTPUT_DIR [options]

Example:
    py capture_faces.py --output "D:\\Movies\\MyFilm\\Captures" --target 100 --candidates 400

The script will:
    1. Query VLC for the movie's total duration.
    2. Randomly sample timestamps (using a seed printed at the start, so runs
       can be reproduced by passing --seed).
    3. For each timestamp: seek VLC, take a snapshot, run face detection.
    4. Keep frames where the largest detected face occupies at least
       --min-face-ratio of the frame area.
    5. Crop each kept frame to the target aspect ratio, positioning the
       detected eyes at roughly 28% from the top.
    6. Save results to OUTPUT_DIR/Cropped/run_<seed>/
"""

import os
import sys
import json
import time
import random
import argparse
import base64
import shutil
import urllib.request
import urllib.parse
import cv2
from PIL import Image


def parse_args():
    p = argparse.ArgumentParser(description="Capture close-up face frames from a movie playing in VLC.")
    p.add_argument("--output", required=True,
                   help="Base output directory. Snapshots, temp files, and "
                        "cropped results are stored here.")
    p.add_argument("--vlc-url", default="http://127.0.0.1:8080",
                   help="VLC HTTP interface URL (default: http://127.0.0.1:8080)")
    p.add_argument("--vlc-password", default="vlc",
                   help="VLC HTTP interface password (default: vlc)")
    p.add_argument("--candidates", type=int, default=60,
                   help="Number of random frames to sample (default: 60)")
    p.add_argument("--target", type=int, default=10,
                   help="Number of good face frames to keep (default: 10)")
    p.add_argument("--min-face-ratio", type=float, default=0.045,
                   help="Minimum (largest face area / frame area) to accept "
                        "a frame (default: 0.045)")
    p.add_argument("--start-buffer", type=int, default=120,
                   help="Seconds to skip at the start of the film, e.g. "
                        "titles/credits (default: 120)")
    p.add_argument("--end-buffer", type=int, default=120,
                   help="Seconds to skip at the end of the film, e.g. "
                        "credits (default: 120)")
    p.add_argument("--width", type=int, default=480,
                   help="Output crop width in pixels (default: 480)")
    p.add_argument("--height", type=int, default=832,
                   help="Output crop height in pixels (default: 832)")
    p.add_argument("--seed", type=int, default=None,
                   help="Random seed for sampling. If omitted, a random seed "
                        "is generated and printed so the run can be reproduced.")
    return p.parse_args()


def vlc_request(vlc_url, vlc_password, path, params=None):
    url = f"{vlc_url}{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url)
    credentials = base64.b64encode(f":{vlc_password}".encode()).decode()
    req.add_header("Authorization", f"Basic {credentials}")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.read().decode("utf-8")
    except Exception as e:
        print(f"   WARNING: VLC request failed: {e}")
        return None


def vlc_get_duration(vlc_url, vlc_password):
    """Query VLC for the current item's duration, in seconds."""
    text = vlc_request(vlc_url, vlc_password, "/requests/status.json")
    if not text:
        return None
    try:
        data = json.loads(text)
        length = data.get("length")
        if length:
            return int(length)
    except Exception:
        pass
    return None


def vlc_seek(vlc_url, vlc_password, seconds):
    vlc_request(vlc_url, vlc_password, "/requests/status.json",
                 {"command": "seek", "val": str(int(seconds))})
    time.sleep(1.5)


def vlc_snapshot(vlc_url, vlc_password, snapshot_dir):
    before = set(os.listdir(snapshot_dir))
    vlc_request(vlc_url, vlc_password, "/requests/status.json", {"command": "snapshot"})
    for _ in range(20):
        time.sleep(0.5)
        after = set(os.listdir(snapshot_dir))
        new_files = [f for f in (after - before)
                     if f.lower().endswith((".png", ".jpg", ".jpeg"))]
        if new_files:
            return os.path.join(snapshot_dir, new_files[0])
    return None


FACE_CASCADE = cv2.CascadeClassifier(
    cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
)


def detect_largest_face(image_path):
    """Detect faces with OpenCV. Returns (found, area_ratio, eye_cx, eye_cy)
    where eye_cx/eye_cy are normalized 0-1 positions of the estimated eye
    line of the largest detected face."""
    img = cv2.imread(image_path)
    if img is None:
        return False, 0.0, 0.5, 0.35

    h, w = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    gray = cv2.equalizeHist(gray)

    faces = FACE_CASCADE.detectMultiScale(
        gray,
        scaleFactor=1.1,
        minNeighbors=5,
        minSize=(int(w * 0.05), int(h * 0.05))
    )

    if len(faces) == 0:
        return False, 0.0, 0.5, 0.35

    fx, fy, fw, fh = max(faces, key=lambda f: f[2] * f[3])
    area_ratio = (fw * fh) / (w * h)

    eye_x = fx + fw / 2
    eye_y = fy + fh * 0.38

    return True, area_ratio, eye_x / w, eye_y / h


def smart_crop(image_path, output_path, eye_cx, eye_cy, target_w, target_h):
    """Crop image so the detected eye position lands ~28% from top of the crop."""
    target_ratio = target_w / target_h

    with Image.open(image_path) as im:
        img = im.copy()
    img_w, img_h = img.size

    if img_w / img_h > target_ratio:
        crop_h = img_h
        crop_w = int(crop_h * target_ratio)
    else:
        crop_w = img_w
        crop_h = int(crop_w / target_ratio)

    eye_px_x = int(eye_cx * img_w)
    eye_px_y = int(eye_cy * img_h)

    top  = eye_px_y - int(crop_h * 0.28)
    left = eye_px_x - crop_w // 2

    left = max(0, min(left, img_w - crop_w))
    top  = max(0, min(top,  img_h - crop_h))

    box = (left, top, left + crop_w, top + crop_h)
    cropped = img.crop(box).resize((target_w, target_h), Image.LANCZOS)
    cropped.save(output_path)


def main():
    args = parse_args()

    snapshot_dir = args.output
    temp_dir = os.path.join(args.output, "Temp")
    output_base = os.path.join(args.output, "Cropped")

    os.makedirs(snapshot_dir, exist_ok=True)
    os.makedirs(temp_dir, exist_ok=True)

    # Seed handling
    seed = args.seed if args.seed is not None else random.randint(0, 999999)
    print(f"Using random seed: {seed}  (pass --seed {seed} to reproduce this run)")
    rng = random.Random(seed)

    output_dir = os.path.join(output_base, f"run_{seed}")
    os.makedirs(output_dir, exist_ok=True)

    # Determine the safe sampling window from VLC's reported duration
    duration = vlc_get_duration(args.vlc_url, args.vlc_password)
    if not duration:
        print("ERROR: Could not get movie duration from VLC.")
        print("Make sure VLC is running with the HTTP interface enabled and "
              "the movie is loaded.")
        sys.exit(1)

    film_start = args.start_buffer
    film_end = max(film_start + 1, duration - args.end_buffer)

    print(f"Movie duration: {duration}s -- sampling window: {film_start}s to {film_end}s")
    print(f"Face Capture Pipeline")
    print(f"   Sampling {args.candidates} random frames, keeping best {args.target} faces")
    print(f"   Minimum face area ratio: {args.min_face_ratio}")
    print(f"   Output: {output_dir}\n")

    candidate_count = min(args.candidates, max(1, film_end - film_start))
    timestamps = sorted(rng.sample(range(film_start, film_end), candidate_count))

    good_frames = []  # (area_ratio, eye_cx, eye_cy, temp_path)

    for i, ts in enumerate(timestamps, 1):
        mins, secs = divmod(ts, 60)
        print(f"[{i}/{candidate_count}] t={mins}m{secs:02d}s", end=" ")

        vlc_seek(args.vlc_url, args.vlc_password, ts)
        snap_path = vlc_snapshot(args.vlc_url, args.vlc_password, snapshot_dir)
        if not snap_path:
            print("- snapshot failed")
            continue

        temp_path = os.path.join(temp_dir, f"frame_{ts:05d}.png")
        shutil.move(snap_path, temp_path)

        found, area_ratio, eye_cx, eye_cy = detect_largest_face(temp_path)

        if not found:
            print("- no face detected")
            os.remove(temp_path)
            continue

        print(f"- face area={area_ratio*100:.1f}% eyes=({eye_cx:.2f},{eye_cy:.2f})", end=" ")

        if area_ratio < args.min_face_ratio:
            print("- face too small")
            os.remove(temp_path)
            continue

        print(f"-> kept ({len(good_frames)+1}/{args.target})")
        good_frames.append((area_ratio, eye_cx, eye_cy, temp_path))

        if len(good_frames) >= args.target:
            print(f"\nFound {args.target} good face frames - stopping early!")
            break

    print(f"\nCropping {len(good_frames)} frames to {args.width}x{args.height}...")

    good_frames.sort(key=lambda x: x[0], reverse=True)
    for idx, (area_ratio, eye_cx, eye_cy, temp_path) in enumerate(good_frames, 1):
        pct = int(area_ratio * 100)
        out_name = f"face_{idx:02d}_area{pct}.png"
        out_path = os.path.join(output_dir, out_name)
        smart_crop(temp_path, out_path, eye_cx, eye_cy, args.width, args.height)
        print(f"   [{idx}] {out_name}")
        os.remove(temp_path)

    print(f"\nDone! {len(good_frames)} face captures saved to {output_dir}")

    if not os.listdir(temp_dir):
        os.rmdir(temp_dir)


if __name__ == "__main__":
    main()
