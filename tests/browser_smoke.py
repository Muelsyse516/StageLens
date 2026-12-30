"""Optional browser check using Edge, an in-process server and synthetic devices."""

import socket
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

import cv2
import numpy as np
import sounddevice
import uvicorn
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app import app
from backend.routes import session, settings


class Camera:
    def __init__(self, index):
        self.frame = np.zeros((240, 320, 3), np.uint8)

    def read(self):
        return True, self.frame.copy()

    def release(self):
        pass


class Mic:
    def __init__(self, **kwargs):
        self.callback = kwargs["callback"]
        self.closed = False

    def start(self):
        def stream():
            while not self.closed:
                self.callback(np.full(1600, 0.08))
                time.sleep(0.1)

        Thread(target=stream, daemon=True).start()

    def close(self):
        self.closed = True


def exercise(url):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        tab = browser.new_page(viewport={"width": 1366, "height": 850})
        tab.set_default_timeout(18000)
        errors = []
        tab.on("pageerror", lambda e: errors.append(str(e)))
        tab.on(
            "response", lambda r: print(r.status, r.url) if r.status >= 400 else None
        )
        try:
            tab.goto(url)
            tab.screenshot(path=str(ROOT / "outputs/home.png"), full_page=True)
            tab.click(".sample a")
            tab.wait_for_selector("#report-results")
            tab.click('[data-export="md"]', trial=True)
            tab.goto(url)
            tab.click("#custom summary")
            tab.fill("textarea", "第一题\n第二题")
            tab.click("#prepare")
            tab.click("#calibrate")
            tab.wait_for_selector("#feed:visible", timeout=45000)
            tab.click("#start", timeout=60000)
            tab.wait_for_selector("#stage.running")
            tab.wait_for_function(
                "document.querySelector('#clock').textContent === '00:01'"
            )
            tab.click("#next")
            tab.get_by_text("第二题", exact=True).wait_for()
            tab.wait_for_function(
                "document.querySelector('#clock').textContent === '00:02'"
            )
            tab.click("#finish")
            tab.wait_for_url("**/week3?session=*")
            tab.wait_for_selector("#report-results")
            assert tab.locator("video").get_attribute("src").endswith(".mp4")
            tab.wait_for_function("document.querySelector('video').duration > 1")
            assert "未关联" not in tab.locator("#data-origin").inner_text()
            with tab.expect_download() as item:
                tab.click('[data-export="html"]')
            assert item.value.failure() is None
            tab.goto(url)
            tab.click("#recent a")
            tab.wait_for_selector("#report-results")
            assert not errors, errors
            print(
                "Demo, calibration, two questions, replay, HTML export and history OK"
            )
        finally:
            print("JS errors:", errors)
            browser.close()


if __name__ == "__main__":
    (ROOT / "outputs").mkdir(exist_ok=True)
    with (
        TemporaryDirectory() as directory,
        socket.socket() as sock,
        patch.object(session, "DATA", Path(directory)),
        patch.object(settings, "file", Path(directory) / "settings.json"),
        patch.object(cv2, "VideoCapture", Camera),
        patch.object(sounddevice, "InputStream", Mic),
    ):
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}/"
        service = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        thread = Thread(target=service.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if service.started:
                    break
                time.sleep(0.05)
            exercise(url)
        finally:
            service.should_exit = True
            thread.join(5)
            for s in session.sessions.values():
                if s.thread:
                    s.thread.join(60)
