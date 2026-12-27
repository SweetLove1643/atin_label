"""Measure frame navigation in headless Chrome: step through frames, then jump at random.

    CVAT_USERNAME=... CVAT_PASSWORD=... python dev/smoke/frames.py TASK_ID [--frames 200] [--jumps 50] [--url ...]
A frame counts as wrong when the canvas differs from the image the server returns for that frame.
Needs `pip install playwright pillow` and an installed Chrome.
"""

import argparse
import io
import os
import random
import statistics
import sys
import time

from PIL import Image
from playwright.sync_api import TimeoutError, sync_playwright

parser = argparse.ArgumentParser()
parser.add_argument("task", type=int)
parser.add_argument("--frames", type=int, default=200)
parser.add_argument("--jumps", type=int, default=50)
parser.add_argument("--url", default="http://127.0.0.1:8088")
opts = parser.parse_args()
sys.stdout.reconfigure(encoding="utf-8")

# The canvas removes data-frame-number while an image loads and sets it when the image is drawn.
CANVAS = "document.querySelector('#cvat_canvas_wrapper')"
WATCH = """() => {
    const node = %s;
    const w = { waits: 0, waited: 0, since: null };
    const update = () => {
        const loading = !node.hasAttribute('data-frame-number');
        if (loading && w.since === null) { w.waits++; w.since = performance.now(); }
        if (!loading && w.since !== null) { w.waited += performance.now() - w.since; w.since = null; }
    };
    new MutationObserver(update).observe(node, { attributes: true, attributeFilter: ['data-frame-number'] });
    window.frameWatch = w;
}""" % CANVAS
THUMB = """() => {
    const c = document.createElement('canvas'); c.width = 320; c.height = 180;
    const g = c.getContext('2d'); g.drawImage(document.getElementById('cvat_canvas_background'), 0, 0, 320, 180);
    return Array.from(g.getImageData(0, 0, 320, 180).data).filter((_, i) => i % 4 !== 3);
}"""
FRAME = ".cvat-player-frame-selector input"

with sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome", headless=True)
    page = browser.new_page(viewport={"width": 1366, "height": 768})
    page.set_default_timeout(60000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)[:200]))
    page.goto(opts.url + "/auth/login")
    page.fill("input[id*=credential]", os.environ["CVAT_USERNAME"])
    page.fill("input[type=password]", os.environ["CVAT_PASSWORD"])
    page.click("button[type=submit]")
    page.wait_for_selector(".cvat-right-header")
    jobs = page.request.get(f"{opts.url}/api/jobs?task_id={opts.task}&page_size=100").json()["results"]
    job = min(jobs, key=lambda j: j["start_frame"])
    start = time.perf_counter()
    page.goto(f"{opts.url}/tasks/{opts.task}/jobs/{job['id']}")
    page.wait_for_function(f"() => {CANVAS}?.hasAttribute('data-frame-number')")
    print(f"editor opened in {time.perf_counter() - start:.1f} s, job {job['id']}, frames {job['start_frame']}-{job['stop_frame']}")
    page.wait_for_timeout(3000)

    def current():
        value = page.evaluate(f"() => {CANVAS}.getAttribute('data-frame-number')")
        return None if value is None else int(value)

    def settle(frame):
        try:
            page.wait_for_function(f"(n) => {CANVAS}.getAttribute('data-frame-number') === String(n)", arg=frame)
            return True
        except TimeoutError:
            return False

    def error(frame):
        png = page.request.get(f"{opts.url}/api/jobs/{job['id']}/data?type=frame&number={frame}&quality=compressed").body()
        want = list(Image.open(io.BytesIO(png)).convert("RGB").resize((320, 180), Image.BILINEAR).tobytes())
        return statistics.mean(abs(a - b) for a, b in zip(page.evaluate(THUMB), want))

    page.evaluate(WATCH)
    last = min(job["stop_frame"], job["start_frame"] + opts.frames)
    page.mouse.move(600, 400)
    steps, start = [], time.perf_counter()
    for frame in range(job["start_frame"] + 1, last + 1):
        began = time.perf_counter()
        page.keyboard.press("f")
        if not settle(frame):
            sys.exit(f"stuck at frame {current()}, wanted {frame}")
        steps.append((time.perf_counter() - began) * 1000)
    total = time.perf_counter() - start
    w = page.evaluate("() => window.frameWatch")
    steps.sort()
    print(f"step through {len(steps)} frames: {total:.1f} s, median {statistics.median(steps):.0f} ms, "
          f"p95 {steps[int(len(steps) * .95)]:.0f} ms, max {steps[-1]:.0f} ms, waits {w['waits']} ({w['waited']:.0f} ms)")

    rng, times, wrong, scores = random.Random(7), [], [], []
    for _ in range(opts.jumps):
        frame = rng.randint(job["start_frame"], job["stop_frame"])
        began = time.perf_counter()
        page.fill(FRAME, str(frame))
        page.press(FRAME, "Enter")
        if not settle(frame):
            sys.exit(f"stuck after a jump to {frame}")
        times.append((time.perf_counter() - began) * 1000)
        page.wait_for_timeout(60)
        other = frame + 1 if frame < job["stop_frame"] else frame - 1
        scores.append((error(frame), frame))
        if error(other) <= scores[-1][0]:  # closer to the neighbouring frame than to the wanted one
            wrong.append(frame)
    times.sort()
    print(f"{opts.jumps} random jumps: median {statistics.median(times):.0f} ms, max {times[-1]:.0f} ms, "
          f"wrong frames {len(wrong)} {wrong[:5]}, largest difference {max(scores)[0]:.1f}/255")
    # Fast jumps without waiting: only the last one matters.
    for _ in range(15):
        frame = rng.randint(job["start_frame"], job["stop_frame"])
        page.fill(FRAME, str(frame))
        page.press(FRAME, "Enter")
        page.wait_for_timeout(40)
    page.wait_for_timeout(4000)
    shown = current()
    print(f"after 15 fast jumps: wanted {frame}, shown {shown}" + ("" if shown is None else f", difference {error(shown):.1f}"))
    print("exceptions:", errors or "none")
    browser.close()
