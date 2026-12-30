"""Sends many requests at once and reports how long they took. Run it through docker-compose.load.yml.

known   ten trips, over and over: answers come from the cache
new     a different trip every time: one routing call and a full plan each
mixed   nine known trips for each new one
"""

import argparse
import http.client
import json
import random
import statistics
import sys
import threading
import time
from collections import Counter
from urllib.parse import urlsplit


def random_place(rng: random.Random) -> str:
    # A rectangle that lies wholly inside the USA
    return f"{rng.uniform(34, 41):.4f}, {rng.uniform(-114, -84):.4f}"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("scenario", choices=["known", "new", "mixed"])
    parser.add_argument("--url", default="http://api:8000")
    parser.add_argument("--host", help="host name to send, if not the one in the URL")
    parser.add_argument("--users", type=int, default=20)
    parser.add_argument("--seconds", type=float, default=20)
    parser.add_argument("--max-p95-ms", type=float, help="exit with 1 if the 95th percentile is higher")
    parser.add_argument("--allow-503", action="store_true", help="do not count 503 answers as errors")
    options = parser.parse_args()

    fixed = random.Random(1)
    known = [{"start": random_place(fixed), "finish": random_place(fixed)} for _ in range(10)]
    stop_at = time.monotonic() + options.seconds
    results: list[tuple[str, float]] = []

    address = urlsplit(options.url)
    # Inside Docker the server is called "api", a name it does not accept.
    headers = {
        "Content-Type": "application/json",
        "Host": options.host or ("localhost" if address.hostname == "api" else address.netloc),
    }
    connect = http.client.HTTPSConnection if address.scheme == "https" else http.client.HTTPConnection

    def user(number: int) -> None:
        rng = random.Random(f"{time.time()}-{number}")
        connection = connect(address.netloc, timeout=60)
        while time.monotonic() < stop_at:
            new = options.scenario == "new" or (options.scenario == "mixed" and rng.random() < 0.1)
            trip = {"start": random_place(rng), "finish": random_place(rng)} if new else rng.choice(known)
            started = time.perf_counter()
            try:
                connection.request("POST", "/api/v1/routes/", json.dumps(trip), headers)
                response = connection.getresponse()
                body = response.read()
                outcome = str(response.status)
                if response.status != 200:
                    outcome += " " + json.loads(body)["error"]["code"]
            except (OSError, http.client.HTTPException, ValueError, KeyError) as exc:
                outcome = type(exc).__name__
                connection.close()
            results.append((outcome, (time.perf_counter() - started) * 1000))

    threads = [threading.Thread(target=user, args=(number,)) for number in range(options.users)]
    started = time.monotonic()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    elapsed = time.monotonic() - started

    outcomes = Counter(outcome for outcome, _ in results)
    # A random trip through the desert may really have no station in reach.
    fine = {"200", "400 no_station_in_range"}
    times = sorted(ms for outcome, ms in results if outcome in fine)
    cuts = statistics.quantiles(times, n=100) if len(times) > 1 else [0.0] * 99
    print(
        f"{options.scenario:6} {options.users:3} users {len(results) / elapsed:7.1f}/s   "
        f"median {cuts[49]:6.0f} ms   p95 {cuts[94]:6.0f}   p99 {cuts[98]:6.0f}   {dict(outcomes)}"
    )
    if options.allow_503:
        fine |= {outcome for outcome in outcomes if outcome.startswith("503 ")}
    if any(outcome not in fine for outcome in outcomes):
        sys.exit("FAILED: unexpected answers")
    if options.max_p95_ms and cuts[94] > options.max_p95_ms:
        sys.exit(f"FAILED: p95 is above {options.max_p95_ms:.0f} ms")


if __name__ == "__main__":
    main()
