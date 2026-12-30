"""Stands in for the routing service in load tests, because the public one must never be load-tested.

Answers like OSRM with a winding line between the two points, about as detailed as a real route. Its behaviour can be
changed while it runs:  GET /_set?delay=5&fail=1
"""

import json
import math
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

POINTS_PER_MILE = 12
state = {"delay": 0.4, "fail": 0.0, "calls": 0.0}


def encode(points: list[tuple[float, float]]) -> str:
    text, last = [], (0, 0)
    for point in points:
        now = (round(point[0] * 1e5), round(point[1] * 1e5))
        for old, new in zip(last, now, strict=True):
            value = (new - old) << 1
            value = ~value if new < old else value
            while value >= 32:
                text.append(chr((32 | (value & 31)) + 63))
                value >>= 5
            text.append(chr(value + 63))
        last = now
    return "".join(text)


def answer(path: str) -> dict[str, object]:
    (lon1, lat1), (lon2, lat2) = (map(float, p.split(",")) for p in path.rsplit("/", 1)[1].split(";"))
    miles = 1.15 * 69 * math.hypot(lat2 - lat1, (lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2)))
    count = max(2, int(miles * POINTS_PER_MILE))
    line = []
    for n in range(count + 1):
        share = n / count
        bend = 0.15 * math.sin(share * miles / 9) * math.sin(share * math.pi)
        line.append((lat1 + share * (lat2 - lat1) + bend, lon1 + share * (lon2 - lon1)))
    return {
        "code": "Ok",
        "routes": [{"distance": miles * 1609.344, "duration": miles * 65, "geometry": encode(line)}],
        "waypoints": [{"distance": 5}, {"distance": 5}],
    }


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:
        address = urlsplit(self.path)
        status, body = 200, {}
        if address.path == "/_set":
            state.update({name: float(values[0]) for name, values in parse_qs(address.query).items()})
            body = dict(state)
        else:
            state["calls"] += 1
            time.sleep(state["delay"])
            if state["fail"]:
                status, body = 500, {"code": "Error"}
            else:
                body = answer(address.path)
        content = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, *args: object) -> None:
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 9000), Handler).serve_forever()  # noqa: S104  (inside a container)
