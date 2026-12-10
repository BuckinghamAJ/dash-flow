"""Shared pytest fixtures for Playwright and dash[testing] (dash_duo) suites."""

from __future__ import annotations

import logging
import socket
import threading
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, sync_playwright
from selenium.webdriver.chrome.options import Options
from werkzeug.serving import make_server

from benchmarks.app.app import app

CHROMIUM_PATH = Path("/usr/bin/chromium")


def pytest_setup_options() -> Options:
    """Configure headless Chromium for Dash's dash_duo Selenium fixture."""
    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    if CHROMIUM_PATH.exists():
        options.binary_location = str(CHROMIUM_PATH)
    return options


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_ready(url: str) -> None:
    for _ in range(100):
        try:
            with urllib.request.urlopen(f"{url}/_dash-layout", timeout=0.5) as resp:
                if resp.status == 200:
                    return
        except OSError:
            pass
    raise TimeoutError(f"Dash server did not become ready at {url}")


@pytest.fixture(scope="session")
def dash_server_url() -> Iterator[str]:
    """Run the OpsPulse Dash app once per Playwright session on a local port."""
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    port = _free_port()
    server = make_server("127.0.0.1", port, app.server, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}"
    _wait_ready(url)
    try:
        yield url
    finally:
        server.shutdown()
        thread.join(timeout=2)


@pytest.fixture(scope="session")
def pw_browser() -> Iterator[Browser]:
    """Session-scoped headless Chromium browser for Playwright tests."""
    with sync_playwright() as pw:
        kwargs: dict[str, object] = {"headless": True}
        if CHROMIUM_PATH.exists():
            kwargs["executable_path"] = str(CHROMIUM_PATH)
        browser = pw.chromium.launch(**kwargs)  # type: ignore[arg-type]
        try:
            yield browser
        finally:
            browser.close()


@pytest.fixture
def pw_page(pw_browser: Browser) -> Iterator[Page]:
    """Fresh isolated browser context and page per Playwright test."""
    context = pw_browser.new_context()
    page = context.new_page()
    try:
        yield page
    finally:
        context.close()
