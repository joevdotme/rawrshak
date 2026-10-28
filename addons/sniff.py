"""mitmproxy addon: log every request the app makes (host, method, URL, content type, size).

Run via `make sniff-http`. Writes captures/http-<ts>.log next to the mitmweb UI.
The article's original add-on swapped every .gif response; set SWAP_GIF=path/to.gif to do the same.
"""

import os
from datetime import datetime
from pathlib import Path

from mitmproxy import http

OUT = Path(os.environ.get("SNIFF_DIR", "captures"))
OUT.mkdir(parents=True, exist_ok=True)
LOG = OUT / f"http-{datetime.now():%Y%m%d-%H%M%S}.log"
SWAP_GIF = os.environ.get("SWAP_GIF")


def response(flow: http.HTTPFlow) -> None:
    ctype = flow.response.headers.get("content-type", "")
    line = (
        f"{datetime.now():%H:%M:%S} {flow.request.method} {flow.response.status_code} "
        f"{flow.request.pretty_url} [{ctype}] {len(flow.response.raw_content or b'')}B"
    )
    with LOG.open("a") as f:
        f.write(line + "\n")

    if SWAP_GIF and (flow.request.path.split("?")[0].endswith(".gif") or ctype.startswith("image/gif")):
        # steele.blue's trick: brute force replace every GIF the app downloads.
        flow.response.content = Path(SWAP_GIF).read_bytes()
        flow.response.headers["content-type"] = "image/gif"
