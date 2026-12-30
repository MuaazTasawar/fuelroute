# Testing

## Run them

```bash
docker compose --profile test run --rm --build test    # with PostgreSQL and Redis
```

```powershell
.\scripts\check.ps1    # formatting, lint, types, security lint, migrations, production settings, tests, audit
```

Without PostgreSQL and Redis two tests are skipped. In Docker and CI a missing service is a failure instead. Tests never use the network: outside services are replaced by recorded answers.

## What is covered

| Area | Tests | Examples |
|---|--:|---|
| Places | 72 | Spelling mistakes, towns with the same name, the border |
| Station positions | 51 | Address formats, exits that repeat, towns in the water |
| API | 43 | Every error code, unknown fields, what is remembered |
| Price import | 41 | Damaged files change nothing, importing twice changes nothing |
| Failures | 40 | Services that are slow, broken or answer nonsense |
| Limits | 35 | Size, nesting, client limit, waiting requests |
| Health | 29 | What fails and what only degrades |
| Routing | 27 | Shared calls, spacing between calls |
| Optimizer | 46 | By hand, against brute force, with random trips |
| Geometry, settings, map page | 38 | |

The code is 99% covered, and CI fails below 90%. Warnings count as errors.

## Load test

Never against the public routing server. A [stand-in](../scripts/load/fake_osrm.py) answers like OSRM, and can be made slow or broken while it runs.

```bash
export COMPOSE_FILE=docker-compose.yml:docker-compose.load.yml
docker compose up -d --build --wait
docker compose run --rm load mixed --users 50      # or: known, new
```

In PowerShell: `$env:COMPOSE_FILE = "docker-compose.yml;docker-compose.load.yml"`.

## Failure tests on AWS

December 2026, on the live `t3.small`, over HTTPS, while 10 users sent known trips.

| What was done | Result |
|---|---|
| Routing takes 6 seconds, 60 users ask for new trips | They get a 503. Known trips are answered, typically in 0.24 s |
| Routing fails | 503 for new trips, known trips answered |
| Redis stopped and started | All answered, some up to 3.5 s |
| PostgreSQL stopped | All answered |
| API container replaced, three runs | None lost. The slowest 1% waited up to 15 s |
| API process killed, two runs | 3 answers cut off halfway in one run, none in the other |
| Broken version released | Previous version back after about a minute |
| Database volume deleted | Rebuilt from the repository, 6,626 stations |
| Server rebooted | Answering after 73 s |

## In CI

Each push runs four jobs: all checks with real services, the local stack with a short load test, the production stack with HTTPS and a rollback, and a vulnerability audit. The audit also runs weekly, because a new finding can appear without a code change.
