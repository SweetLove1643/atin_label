"""Open the main pages in headless Chrome and report console errors, failed requests and screenshots.

    CVAT_USERNAME=... CVAT_PASSWORD=... python dev/smoke/smoke.py OUT_DIR [--url http://127.0.0.1:8088]
Needs `pip install playwright` and an installed Chrome.
"""

import argparse
import os
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

parser = argparse.ArgumentParser()
parser.add_argument("out", type=Path)
parser.add_argument("--url", default="http://127.0.0.1:8088")
parser.add_argument("--theme", choices=["light", "dark"], default="light")
opts = parser.parse_args()
opts.out.mkdir(parents=True, exist_ok=True)
sys.stdout.reconfigure(encoding="utf-8")

problems = []
with sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome", headless=True)
    page = browser.new_page(viewport={"width": 1366, "height": 768}, color_scheme=opts.theme)
    page.set_default_timeout(20000)
    page.on("console", lambda m: m.type == "error" and problems.append(f"console: {m.text[:300]}"))
    page.on("pageerror", lambda e: problems.append(f"exception: {str(e)[:300]}"))
    page.on("response", lambda r: r.status >= 400 and problems.append(f"HTTP {r.status} {r.request.method} {r.url[:160]}"))

    page.on("request", lambda r: r.url.startswith("http") and not r.url.startswith(opts.url)
            and problems.append(f"outside request: {r.url[:160]}"))

    def visit(name, path, selector):
        problems.clear()
        start = time.perf_counter()
        try:
            page.goto(opts.url + path)
            page.wait_for_selector(selector)
            state = "ok  "
        except Exception as exc:
            state = "FAIL"
            problems.append(str(exc).splitlines()[0])
        took = time.perf_counter() - start
        page.wait_for_timeout(1500)
        extra = page.evaluate("document.documentElement.scrollWidth - innerWidth")
        if extra > 0:
            problems.append(f"page is {extra}px wider than the window")
        page.screenshot(path=opts.out / f"{name}.png")
        print(f"{state} {name} {took:.1f}s {page.url}")
        for line in dict.fromkeys(problems):
            print("      ", line)

    visit("login", "/auth/login", "input#credential, input[id*=credential]")
    page.fill("input[id*=credential]", os.environ["CVAT_USERNAME"])
    page.fill("input[type=password]", os.environ["CVAT_PASSWORD"])
    page.click("button[type=submit]")
    page.wait_for_selector(".cvat-right-header")
    jobs = page.request.get(opts.url + "/api/jobs?page_size=50").json()["results"]
    by_task = {}
    for job in jobs:
        by_task.setdefault(job["task_id"], job["id"])
    visit("home", "/", ".cvat-my-work-page")
    visit("tasks", "/tasks", ".cvat-tasks-list-item, .cvat-empty-tasks-list")
    visit("projects", "/projects", ".cvat-projects-page")
    visit("jobs", "/jobs", ".cvat-jobs-page")
    visit("models", "/models", ".cvat-models-page")
    visit("requests", "/requests", ".cvat-requests-page")
    visit("profile", "/profile", "[class*=cvat-profile]")
    for task, job in sorted(by_task.items()):
        visit(f"task-{task}", f"/tasks/{task}", ".cvat-task-details, .cvat-task-page")
        visit(f"editor-{task}", f"/tasks/{task}/jobs/{job}", "#cvat_canvas_background")
    cookies = sorted(c["name"] for c in page.context.cookies())
    print("cookies:", ", ".join(cookies))
    print("versions:", re.sub(r"\s+", " ", browser.version))
    browser.close()
