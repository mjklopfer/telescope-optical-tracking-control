"""Read-only MCP facade over the running optical dashboard HTTP API.

This process never opens the telescope, camera, or Control Bridge sockets.  It
only observes the dashboard's existing API, so an AI client can follow a live
learning run without introducing another motor owner or a synchronous polling
gate into the learner.

Run::

    python -m pip install -e ".[mcp]"
    VISION_DASHBOARD_URL=http://127.0.0.1:8000 python vision_dashboard_mcp.py
"""
import json
import os
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from mcp.server.fastmcp import FastMCP, Image


BASE_URL = os.environ.get(
    'VISION_DASHBOARD_URL', 'http://127.0.0.1:8000').rstrip('/')
mcp = FastMCP(
    'TelescopeOpticalTracking',
    instructions=(
        'Read-only observer for the existing Telescope Visual Tracking '
        'Dashboard. It does not own or command telescope hardware. Use '
        'learning_status and wait_for_learning_update to follow training.'))


def _get(path, timeout=5):
    request = Request(
        f'{BASE_URL}{path}', headers={'Accept': 'application/json'})
    try:
        with urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as error:
        raise RuntimeError(
            f'Dashboard API unavailable at {BASE_URL}{path}: {error}') from error


def _get_bytes(path, timeout=5):
    request = Request(f'{BASE_URL}{path}', headers={'Accept': 'image/jpeg'})
    try:
        with urlopen(request, timeout=timeout) as response:
            return response.read()
    except (HTTPError, URLError, TimeoutError) as error:
        raise RuntimeError(
            f'Dashboard frame unavailable at {BASE_URL}{path}: {error}') from error


def _latest_update(status):
    diagnostics = status.get('training_diagnostics') or {}
    return max((float(item.get('updated_monotonic', 0) or 0)
                for item in diagnostics.values()), default=0.0)


@mcp.tool()
def dashboard_status() -> dict:
    """Read the complete current dashboard state; never sends a command."""
    return _get('/api/status')


@mcp.tool()
def learning_status() -> dict:
    """Read compact live learning, pixel, camera and motor-link evidence."""
    return _get('/api/learning-status')


@mcp.tool()
def capture_frame(annotated: bool = True) -> Image:
    """Fetch one current frame; annotated includes tracking diagnostics."""
    path = ('/api/frame/annotated.jpg' if annotated else
            '/api/frame/raw.jpg')
    return Image(data=_get_bytes(path), format='jpeg')


@mcp.tool()
def wait_for_learning_update(after_monotonic: float = 0,
                             timeout_seconds: float = 10) -> dict:
    """Wait for the next learner diagnostic update without gating the learner.

    Pass the largest ``updated_monotonic`` value returned by the previous call
    as ``after_monotonic``. Timeout is limited to 30 seconds so MCP clients stay
    responsive. A timeout returns the current status with ``changed`` false.
    """
    timeout_seconds = min(30.0, max(0.1, float(timeout_seconds)))
    deadline = time.monotonic() + timeout_seconds
    latest = None
    while time.monotonic() < deadline:
        latest = _get('/api/learning-status')
        update = _latest_update(latest)
        if update > float(after_monotonic):
            return {'changed': True, 'latest_update_monotonic': update,
                    'learning': latest}
        time.sleep(.10)
    latest = latest or _get('/api/learning-status')
    return {'changed': False,
            'latest_update_monotonic': _latest_update(latest),
            'learning': latest}


if __name__ == '__main__':
    mcp.run()
