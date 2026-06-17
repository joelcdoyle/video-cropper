"""
generate_videos.py - Batch-run a ComfyUI image-to-video workflow over a folder
of images, with crash-resilient progress tracking and pause/resume support.

Prerequisites:
    - ComfyUI must be running with its API reachable (default
      http://127.0.0.1:8188).
    - A workflow exported in API format (Save (API Format) in ComfyUI's
      dev mode) that contains:
        - a LoadImage node
        - a video output node (e.g. VHS_VideoCombine)
        - a KSampler node (for per-image seed randomization)
        - a positive-prompt CLIPTextEncode node

Usage:
    py generate_videos.py <input_dir> [output_dir] [options]

If output_dir is omitted, a "Videos" subfolder is created inside input_dir.

Resuming:
    Run the same command again. A progress.json file in the output directory
    tracks which images are done/failed/pending. Completed images are
    skipped automatically. If the script was killed mid-generation, it will
    first check whether ComfyUI already finished that job before re-queuing.

Pausing:
    Press Ctrl+C at any time. The current item may finish first (we don't
    interrupt ComfyUI), but no new items will start, and progress is saved.
"""

import os
import sys
import json
import time
import random
import uuid
import argparse
import urllib.request
import urllib.error
import urllib.parse


def parse_args():
    p = argparse.ArgumentParser(description="Batch-run a ComfyUI image-to-video workflow.")
    p.add_argument("input_dir", help="Folder containing input images")
    p.add_argument("output_dir", nargs="?", default=None,
                   help="Folder to save generated videos (default: <input_dir>/Videos)")
    p.add_argument("--comfy-url", default="http://127.0.0.1:8188",
                   help="ComfyUI API URL (default: http://127.0.0.1:8188)")
    p.add_argument("--workflow", default=None,
                   help="Path to the API-format workflow JSON "
                        "(default: workflow.json next to this script)")
    p.add_argument("--load-image-node", default="53",
                   help="Node ID of the LoadImage node (default: 53)")
    p.add_argument("--video-node", default="79",
                   help="Node ID of the video output node, e.g. VHS_VideoCombine (default: 79)")
    p.add_argument("--seed-node", default="3",
                   help="Node ID of the KSampler node, for seed randomization (default: 3)")
    p.add_argument("--prompt-node", default="6",
                   help="Node ID of the positive prompt CLIPTextEncode node (default: 6)")
    p.add_argument("--prompt", default=(
                       "person breathing softly, slight head movement, subtle "
                       "natural motion, cinematic lighting, photorealistic"
                   ),
                   help="Positive prompt text to use for all generations")
    p.add_argument("--poll-interval", type=int, default=5,
                   help="Seconds between status checks (default: 5)")
    p.add_argument("--max-wait", type=int, default=1800,
                   help="Max seconds to wait for a single image before giving "
                        "up (default: 1800)")
    return p.parse_args()


def http_json(comfy_url, method, path, payload=None, timeout=30):
    url = f"{comfy_url}{path}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8")
        return json.loads(body) if body else {}


def upload_image(comfy_url, filepath):
    """Upload an image to ComfyUI's input folder via /upload/image."""
    boundary = uuid.uuid4().hex
    filename = os.path.basename(filepath)

    with open(filepath, "rb") as f:
        file_data = f.read()

    body = bytearray()
    body += f"--{boundary}\r\n".encode()
    body += f'Content-Disposition: form-data; name="image"; filename="{filename}"\r\n'.encode()
    body += b"Content-Type: image/png\r\n\r\n"
    body += file_data
    body += f"\r\n--{boundary}\r\n".encode()
    body += b'Content-Disposition: form-data; name="overwrite"\r\n\r\n'
    body += b"true"
    body += f"\r\n--{boundary}--\r\n".encode()

    req = urllib.request.Request(
        f"{comfy_url}/upload/image",
        data=bytes(body),
        method="POST"
    )
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")

    with urllib.request.urlopen(req, timeout=60) as resp:
        result = json.loads(resp.read().decode("utf-8"))
        return result["name"]


def build_prompt(workflow, args, image_filename, prefix, seed):
    """Return a deep-copied workflow patched for this run."""
    wf = json.loads(json.dumps(workflow))  # deep copy

    wf[args.load_image_node]["inputs"]["image"] = image_filename
    wf[args.video_node]["inputs"]["filename_prefix"] = prefix
    wf[args.seed_node]["inputs"]["seed"] = seed
    wf[args.prompt_node]["inputs"]["text"] = args.prompt

    return wf


def queue_prompt(comfy_url, workflow):
    client_id = str(uuid.uuid4())
    result = http_json(comfy_url, "POST", "/prompt", {"prompt": workflow, "client_id": client_id})
    return result["prompt_id"]


def get_history(comfy_url, prompt_id):
    try:
        result = http_json(comfy_url, "GET", f"/history/{prompt_id}", timeout=15)
        return result.get(prompt_id)
    except urllib.error.HTTPError:
        return None
    except Exception:
        return None


def extract_video_output(history_entry, video_node):
    """Given a /history entry, find the video file produced by video_node."""
    outputs = history_entry.get("outputs", {})
    node_out = outputs.get(video_node)
    if not node_out:
        return None

    for key in ("gifs", "videos"):
        items = node_out.get(key)
        if items:
            item = items[0]
            return {
                "filename": item["filename"],
                "subfolder": item.get("subfolder", ""),
                "type": item.get("type", "output"),
            }
    return None


def download_file(comfy_url, filename, subfolder, ftype, dest_path):
    params = urllib.parse.urlencode({
        "filename": filename,
        "subfolder": subfolder,
        "type": ftype,
    })
    url = f"{comfy_url}/view?{params}"
    with urllib.request.urlopen(url, timeout=120) as resp:
        with open(dest_path, "wb") as f:
            f.write(resp.read())


def wait_for_comfy(comfy_url, max_attempts=60):
    """Wait for ComfyUI to become reachable. Returns True if reachable."""
    for i in range(max_attempts):
        try:
            http_json(comfy_url, "GET", "/system_stats", timeout=5)
            return True
        except Exception:
            if i == 0:
                print("   ComfyUI not reachable yet, waiting...")
            time.sleep(5)
    return False


def load_progress(progress_path):
    if os.path.exists(progress_path):
        with open(progress_path) as f:
            return json.load(f)
    return {}


def save_progress(progress_path, progress):
    tmp_path = progress_path + ".tmp"
    with open(tmp_path, "w") as f:
        json.dump(progress, f, indent=2)
    os.replace(tmp_path, progress_path)


def main():
    args = parse_args()

    input_dir = args.input_dir
    output_dir = args.output_dir or os.path.join(input_dir, "Videos")

    workflow_path = args.workflow or os.path.join(os.path.dirname(os.path.abspath(__file__)), "workflow.json")

    os.makedirs(output_dir, exist_ok=True)
    progress_path = os.path.join(output_dir, "progress.json")

    if not os.path.exists(workflow_path):
        print(f"ERROR: workflow file not found at {workflow_path}")
        print("Export your ComfyUI workflow in API format and place it there, "
              "or pass --workflow <path>.")
        sys.exit(1)

    with open(workflow_path) as f:
        base_workflow = json.load(f)

    images = sorted([
        f for f in os.listdir(input_dir)
        if f.lower().endswith((".png", ".jpg", ".jpeg"))
    ])

    if not images:
        print(f"No images found in {input_dir}")
        sys.exit(1)

    progress = load_progress(progress_path)

    for img in images:
        if img not in progress:
            progress[img] = {"status": "pending"}
    save_progress(progress_path, progress)

    total = len(images)
    done_count = sum(1 for v in progress.values() if v.get("status") == "done")
    print(f"Batch video generation")
    print(f"   Input:  {input_dir}")
    print(f"   Output: {output_dir}")
    print(f"   Workflow: {workflow_path}")
    print(f"   Total images: {total}  |  Already done: {done_count}\n")

    if not wait_for_comfy(args.comfy_url):
        print(f"ERROR: Could not reach ComfyUI at {args.comfy_url}")
        print("Make sure ComfyUI is running, then re-run this script.")
        sys.exit(1)

    for idx, img in enumerate(images, 1):
        entry = progress[img]
        status = entry.get("status")

        if status == "done":
            continue

        base_name = os.path.splitext(img)[0]
        print(f"[{idx}/{total}] {img}")

        if status == "processing" and entry.get("prompt_id"):
            print("   Previously interrupted mid-job, checking ComfyUI history...")
            hist = get_history(args.comfy_url, entry["prompt_id"])
            if hist:
                video_info = extract_video_output(hist, args.video_node)
                if video_info:
                    dest = os.path.join(output_dir, base_name + ".mp4")
                    try:
                        download_file(args.comfy_url, video_info["filename"],
                                       video_info["subfolder"], video_info["type"], dest)
                        entry["status"] = "done"
                        entry["output_file"] = dest
                        save_progress(progress_path, progress)
                        print(f"   Found completed job from before, saved -> {dest}")
                        continue
                    except Exception as e:
                        print(f"   Could not download previous result: {e}")
            print("   No completed result found, will re-queue.")

        try:
            uploaded_name = upload_image(args.comfy_url, os.path.join(input_dir, img))

            seed = random.randint(0, 2**32 - 1)
            prefix = f"vid_{base_name}"

            wf = build_prompt(base_workflow, args, uploaded_name, prefix, seed)
            prompt_id = queue_prompt(args.comfy_url, wf)

            entry.update({
                "status": "processing",
                "prompt_id": prompt_id,
                "seed": seed,
                "uploaded_name": uploaded_name,
            })
            save_progress(progress_path, progress)

            print(f"   Queued (prompt_id={prompt_id}, seed={seed}), waiting for result...")

            start_time = time.time()
            result = None
            while time.time() - start_time < args.max_wait:
                hist = get_history(args.comfy_url, prompt_id)
                if hist:
                    result = extract_video_output(hist, args.video_node)
                    if result:
                        break
                time.sleep(args.poll_interval)

            if result is None:
                print("   Timed out or failed waiting for output.")
                entry["status"] = "failed"
                entry["error"] = "timeout_or_no_output"
                save_progress(progress_path, progress)
                continue

            dest = os.path.join(output_dir, base_name + ".mp4")
            download_file(args.comfy_url, result["filename"], result["subfolder"], result["type"], dest)

            entry["status"] = "done"
            entry["output_file"] = dest
            save_progress(progress_path, progress)
            print(f"   Done -> {dest}")

        except KeyboardInterrupt:
            print("\n\nPaused by user. Progress saved. Run the script again to resume.")
            save_progress(progress_path, progress)
            sys.exit(0)

        except Exception as e:
            print(f"   ERROR: {e}")
            entry["status"] = "failed"
            entry["error"] = str(e)
            save_progress(progress_path, progress)
            continue

    done = sum(1 for v in progress.values() if v.get("status") == "done")
    failed = sum(1 for v in progress.values() if v.get("status") == "failed")
    print(f"\nFinished. {done}/{total} done, {failed} failed.")
    if failed:
        print("Failed images:")
        for img, e in progress.items():
            if e.get("status") == "failed":
                print(f"   - {img}: {e.get('error', 'unknown error')}")
        print("\nRe-run the script to retry failed items (they'll be re-queued).")


if __name__ == "__main__":
    main()
