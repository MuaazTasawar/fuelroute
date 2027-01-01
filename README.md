<div align="center">

# ⛽ Fuelroute

**A Django API that finds the cheapest places to refuel on a drive across the USA.**

Send a start and a finish. Fuelroute returns the route as a map, the best fuel stops for a truck with a 500-mile range, and what the fuel will cost at 10 miles per gallon.

![Python](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)
![Django](https://img.shields.io/badge/Django-6.1-092E20?logo=django&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-18-336791?logo=postgresql&logoColor=white)
![Redis](https://img.shields.io/badge/Redis-8-DC382D?logo=redis&logoColor=white)
![Terraform](https://img.shields.io/badge/AWS-Terraform-7B42BC?logo=terraform&logoColor=white)
[![CI](https://github.com/MuaazTasawar/fuelroute/actions/workflows/ci.yml/badge.svg)](https://github.com/MuaazTasawar/fuelroute/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**[Live map](https://51-21-102-51.sslip.io)** · **[Live API documentation](https://51-21-102-51.sslip.io/api/v1/docs/)** · **[Postman collection](postman/fuelroute.postman_collection.json)** · **[Walkthrough video](https://cdn.jsdelivr.net/gh/MuaazTasawar/fuelroute@f8af5124607c551b452e55fe949eba95be88455c/docs/walkthrough.mp4)**

[![Walkthrough: planning New York to Los Angeles on the live server](docs/walkthrough.gif)](https://cdn.jsdelivr.net/gh/MuaazTasawar/fuelroute@f8af5124607c551b452e55fe949eba95be88455c/docs/walkthrough.mp4)

*Click to watch the full walkthrough (1:53, captions, no sound)*

</div>

---

## Table of Contents

1. [Overview](#overview)
2. [Screenshots](#screenshots)
3. [Try It](#try-it)
4. [What the Brief Asked For](#what-the-brief-asked-for)
5. [Architecture at a Glance](#architecture-at-a-glance)
6. [How Fuelroute Decides](#how-fuelroute-decides)
7. [Performance](#performance)
8. [What Was Tested](#what-was-tested)
9. [Getting Started](#getting-started)
10. [Deployment](#deployment)
11. [Documentation](#documentation)
12. [Bugs Found and Fixed](#bugs-found-and-fixed)
13. [Known Limitations](#known-limitations)
14. [Tech Stack Summary](#tech-stack-summary)

---

## Overview

Fuel prices can differ by more than a dollar a gallon along a single route, and a truck with a 500-mile range has to stop several times on a long one. Where it stops, and how much it buys each time, decides the bill.

New York to Los Angeles, answered by the live server:

| | |
|---|---|
| Distance | 2,805 miles |
| Fuel stops | 7, chosen from 339 stations along the route |
| Bought on the way | 230.5 gallons for **$707.28**, or $3.07 a gallon |
| Average price along the same route | $3.50 a gallon |
| Calls to the routing service | 1 the first time, 0 after that |

---

## Screenshots

| Coast to coast | One fuel stop |
|:-:|:-:|
| <img src="docs/screenshots/coast-to-coast.jpg" width="430" alt="Map of New York to Los Angeles with seven numbered fuel stops"> | <img src="docs/screenshots/fuel-stop.jpg" width="430" alt="A fuel stop near Omaha with its address, gallons and price"> |
| **Typing errors get a suggestion** | **The API, called from its own documentation** |
| <img src="docs/screenshots/typing-error.jpg" width="430" alt="Chcago is not found and Chicago is offered as a button"> | <img src="docs/screenshots/api-docs.jpg" width="430" alt="JSON answer for Boston to San Diego in the API documentation"> |

<div align="center"><img src="docs/screenshots/phone.jpg" width="230" alt="The same page on a phone, Chicago to Houston"><br><i>On a phone</i></div>

---

## Try It

```bash
curl -X POST https://51-21-102-51.sslip.io/api/v1/routes/ \
  -H "Content-Type: application/json" \
  -d '{"start": "Chicago, IL", "finish": "Houston, TX"}'
```

<details open>
<summary><b>Answer</b> (shortened: one of two stops, and the start of the map line)</summary>

```json
{
  "start": { "label": "Chicago, IL", "latitude": 41.837, "longitude": -87.6849 },
  "finish": { "label": "Houston, TX", "latitude": 29.7857, "longitude": -95.3888 },
  "summary": {
    "distance_miles": 1083.2,
    "duration_hours": 19.8,
    "fuel_stops": 2,
    "total_fuel_cost": 170.04,
    "total_fuel_cost_with_starting_fuel": 334.4,
    "gallons_bought": 58.317,
    "gallons_used": 108.317
  },
  "fuel_stops": [
    {
      "order": 1,
      "station": {
        "id": 66643,
        "name": "DEERFIELD TRAVEL CENTER",
        "address": "I-55, EXIT 8",
        "city": "Steele",
        "state": "MO",
        "latitude": 36.08808,
        "longitude": -89.79772,
        "position": "exit"
      },
      "mile": 446.8,
      "gallons_on_arrival": 5.319,
      "gallons": 28.821,
      "price_per_gallon": 2.9757,
      "cost": 85.76
    }
  ],
  "map_url": "https://51-21-102-51.sslip.io/#start=Chicago%2C+IL&finish=Houston%2C+TX",
  "meta": { "routing_calls": 1, "address_calls": 0, "routing_service": "osrm", "stations_considered": 145, "took_ms": 187 },
  "geometry": { "type": "LineString", "coordinates": [[-87.68487, 41.837], [-87.68116, 41.6918]] }
}
```
</details>

`start` and `finish` accept `"City, ST"`, a street address, or `"latitude, longitude"`. `map_url` opens the same trip on a map. Every field and error is described in the [API reference](docs/api.md).

**In Postman:** import [`postman/fuelroute.postman_collection.json`](postman/fuelroute.postman_collection.json) and set the collection variable `base_url` to `https://51-21-102-51.sslip.io` or to your own server. It holds 15 requests with 35 checks: trips, mistakes and health.

---

## What the Brief Asked For

| Requirement | How it is met |
|---|---|
| Start and finish within the USA | Checked against the Census outline of the 50 states and Washington DC. Anything outside gets a clear error. |
| A map of the route | `geometry` is GeoJSON that any map library can draw, and `map_url` opens a ready map. |
| Most cost-effective fuel stops, by price | An [exact optimizer](docs/optimizer.md) picks where to stop **and how many gallons to buy**. |
| 500-mile range, so several stops | The plan never needs more than one 50-gallon tank between stops. |
| Total money spent, at 10 miles per gallon | `total_fuel_cost`, with gallons and dollars for each stop. |
| The supplied price list | 8,151 rows become 6,626 US stations, each [placed on the map](data/README.md). |
| A free map and routing API | OSRM's public server. No key and no account. |
| Latest stable Django | Django 6.1. |
| Fast, few calls to the routing API | **One call for a new trip, none for a known one.** See [Performance](#performance). |

---

## Architecture at a Glance

![Architecture: a request passes Caddy, limits, places, routing, corridor and optimizer](docs/architecture.svg)

1. **Limits.** A client may send 60 requests a minute, each up to 16 KB.
2. **Places.** 167,800 US towns are held in memory, so a town name needs no outside service. Only a street address does.
3. **Routing.** The one outside call. Identical requests that arrive together share it.
4. **Corridor.** All 6,626 stations are compared with the route at once, and those close to it are kept, in driving order.
5. **Optimizer.** The cheapest plan for those stations.
6. **Answer.** Remembered for a day, so the same question is answered in a few milliseconds.

What happens when a part fails, and where the code lives, is in [Architecture](docs/architecture.md).

---

## How Fuelroute Decides

| Question | Method |
|---|---|
| **Where is each station?** | The price list has addresses such as `I-55, EXIT 178` and no coordinates. 3,450 stations are placed at that motorway exit, from OpenStreetMap. The other 3,176 are placed at their town. |
| **Which stations are on the way?** | Within 2 miles of the route if the exit is known, within 5 if only the town is. These limits come from [measured errors](data/README.md#how-stations-are-located), checked against 255 stations. |
| **Where to stop, and how much to buy?** | Dynamic programming over the stations. It fills up where fuel is cheap, and buys just enough to reach the next cheap station where it is not. |
| **Is a tiny saving worth a stop?** | A stop has to save at least $5, plus the fuel for leaving the route. This only steers the choice and is never part of the reported cost. |

The optimizer gives the lowest possible cost for its inputs, not an estimate. The tests compare it with a separate brute-force solver on random trips. The reasoning is in [Optimizer](docs/optimizer.md).

**Two assumptions, because the brief leaves them open**

- **The truck starts with a full tank.** `total_fuel_cost` is what is paid on the way. `total_fuel_cost_with_starting_fuel` adds the starting fuel at the average price along the route. Send `starting_fuel_gallons` to start with less.
- **Several prices for one station:** the list does not say which is current, so the median is used.

---

## Performance

Measured on the live `t3.small` server (2 virtual CPUs, 2 GB), over HTTPS, with 10 to 100 users who never pause. Load tests use a [stand-in routing server](scripts/load/fake_osrm.py) that takes 0.4 s to answer, never the free public one.

| Test | Requests a second | Typical | 95% within |
|---|--:|--:|--:|
| Known trips, 10 users | 261 | 32 ms | 63 ms |
| Known trips, 50 users | 252 | 178 ms | 408 ms |
| Known trips, 100 users | 239 | 441 ms | 792 ms |
| New trips, 5 users | 11 | 445 ms | 519 ms |

These are the figures while the server has processor credits. Under load that lasts for minutes a `t3.small` falls back to its base speed, about 25 requests a second. That is a cost limit set on purpose.

What makes it fast:

- **Plans, routes and addresses are remembered** in Redis. "No station in range" is remembered too, because it takes just as long to find out.
- **Towns and stations are loaded before the first request**, and the worker processes share that memory.
- **NumPy does the heavy work.** A coast-to-coast line has about 35,000 points. They are compared with the stations in blocks, and thinned out for the map without a visible difference.

---

## What Was Tested

| What | How | Result |
|---|---|:-:|
| Behaviour and calculations | 422 tests, 99% of the code covered, strict type checks | ✅ |
| Lowest cost | Compared with a brute-force solver; every plan replayed mile by mile | ✅ |
| The API from outside | Postman collection against the live server: 35 of 35 checks | ✅ |
| Redis, PostgreSQL or routing stops under load | On AWS: known trips were still answered | ✅ |
| New version released under load | On AWS, three runs: no request lost | ✅ |
| Broken version released | On AWS and in CI: the previous version returns by itself | ✅ |
| Database deleted | On AWS: rebuilt with all 6,626 stations | ✅ |
| Server rebooted | On AWS: answering again after 73 seconds | ✅ |
| Hostile input | Huge bodies, deep nesting and a forged client address: refused | ✅ |
| Real calls to openrouteservice, the backup | Tested with recorded answers only | ❌ |

Every push repeats the tests with real PostgreSQL and Redis, starts both Docker stacks, runs a short load test and a rollback, and checks for known vulnerabilities. Details are in [Testing](docs/testing.md).

---

## Getting Started

You need **Docker** with Compose, and nothing else. No account, key or configuration.

```bash
git clone https://github.com/MuaazTasawar/fuelroute.git
cd fuelroute
docker compose up -d --build --wait
```

Then open:

- **http://localhost:8000**: the map
- **http://localhost:8000/api/v1/docs/**: the API documentation, where requests can be sent from the page
- **http://localhost:8000/api/v1/health/ready/**: `{"status": "ok", ...}` when all is well

Run the tests, with PostgreSQL and Redis:

```bash
docker compose --profile test run --rm --build test
```

<details>
<summary><b>Working on the code without Docker</b> (Windows PowerShell)</summary>

Needs Python 3.13. SQLite and an in-memory cache take the place of PostgreSQL and Redis.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --require-hashes -r requirements\dev.lock
python manage.py migrate
python manage.py import_stations
python manage.py runserver

.\scripts\check.ps1     # everything CI checks before a merge
```

On Linux and macOS, activate with `source .venv/bin/activate`. The check script needs PowerShell 7 there.
</details>

---

## Deployment

One command creates the server on AWS, installs Docker, builds the image, gets a certificate and checks that the site answers:

```powershell
.\deploy\deploy.ps1 -AwsProfile myprofile
```

The same command releases a new version. If that version does not become healthy, the previous one returns. The server costs about **$0.69 a day** in Stockholm before tax (list prices, December 2026), and `-Destroy` removes everything. See [Deployment](deploy/README.md).

---

## Documentation

| Page | What it covers |
|---|---|
| [API reference](docs/api.md) | Request, answer, every error code, limits |
| [Architecture](docs/architecture.md) | A request step by step, what happens when a part fails, source layout |
| [Optimizer](docs/optimizer.md) | How the cheapest plan is found, and why it is exact |
| [Data](data/README.md) | How 6,626 stations got coordinates, how accurate they are, licences |
| [Configuration](docs/configuration.md) | Every environment variable |
| [Testing](docs/testing.md) | What is tested, load tests, failure tests |
| [Design decisions](docs/decisions.md) | Why the main choices were made, and what they cost |
| [Deployment](deploy/README.md) | The AWS server, releases, rollback, removal |

---

## Bugs Found and Fixed

**1. San Francisco was 30 miles out at sea.** The Census lists the middle of a city's area, water included. Cities with much water now use the centre that USGS lists.

**2. A new release lost 11 requests under load.** A stopping container drops requests it has received but not read. The proxy now sends those again, which is safe because the API only calculates. Three repeat runs lost none.

**3. Two kinds of bad request caused a server error.** Thousands of nested brackets, and a body of several megabytes. Both now get a clear 4xx answer.

**4. "No station in range" was never remembered,** so the most expensive questions were calculated again each time.

**5. A busy moment flooded the log.** 962 requests that were turned away on purpose were each logged as an error, hiding the lines that matter.

---

## Known Limitations

1. **Prices are as old as the supplied list.** It has no dates, and nothing refreshes it.
2. **3,176 stations are placed at their town**, because their address names no usable exit. In the check, 95% of such positions were within 6.7 miles. The answer marks them with `"position": "town"`.
3. **The free routing server allows one request a second** and promises no uptime. New trips queue for up to 3 seconds, then get a 503 that says when to try again. Heavy use needs an own OSRM server, which is one setting.
4. **It plans for a car's roads.** The public OSRM server knows nothing of truck heights, weights or closed roads, and driving times leave out breaks and traffic.
5. **The optimizer is exact for its inputs.** Prices, positions and the $5 per stop are where it can differ from reality.
6. **One server, no failover.** A reboot means about a minute offline. No data can be lost, because everything is rebuilt from this repository.
7. **The live address is made from the server's IP,** through the free sslip.io service. A real product would have its own domain.

---

## Tech Stack Summary

| Layer | Choice | Why |
|---|---|---|
| API | **Django 6.1**, Django REST Framework, drf-spectacular | Validation, and documentation generated from the code |
| Calculation | **NumPy** | Compares every station with every part of a route in milliseconds |
| Database | **PostgreSQL 18** | Imports in one transaction: a price list applies completely or not at all |
| Cache and limits | **Redis 8** | Shared by all workers. The API keeps working without it |
| Routing | **OSRM** public server, openrouteservice as optional backup | Free, no key, the whole route in one call |
| Addresses | **US Census geocoder** | Free, no key, made for US addresses |
| Map | **Leaflet** with OpenStreetMap | Served from here, no build step |
| Server | **gunicorn** threads behind **Caddy** | Most waiting is for the network; certificates renew themselves |
| Infrastructure | **Terraform**, Docker Compose, one EC2 server | Repeatable, cheap, removed with one command |
| Checks | ruff, mypy strict, bandit, pytest, Hypothesis, pip-audit | The same script on a PC and in CI |

---

<div align="center">

Route and map data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) · Licensed under the [MIT License](LICENSE)

</div>
