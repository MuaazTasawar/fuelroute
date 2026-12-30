# Architecture

![Architecture](architecture.svg)

## A new trip, step by step

```mermaid
sequenceDiagram
    participant C as Client
    participant P as Caddy
    participant A as Django
    participant R as Redis
    participant O as OSRM

    C->>P: POST /api/v1/routes/
    P->>A: request, with the client's real address
    A->>R: count this client's requests
    A->>A: validate, find both places in memory
    A->>R: is this plan known?
    alt known
        R-->>A: finished answer
    else new
        A->>R: is the route known? If not, book the next free moment
        A->>O: one call for the whole route
        O-->>A: distance, time, line
        A->>A: stations near the route, cheapest plan
        A->>R: remember route (7 days) and answer (1 day)
    end
    A-->>P: JSON
    P-->>C: compressed JSON
```

A remembered plan belongs to one version of the prices. A new import makes all earlier plans unreachable, so an old price is never served from memory. Running servers notice an import within a minute.

## When a part fails

| What fails | What happens |
|---|---|
| **OSRM** | One more call, to openrouteservice if a key is set. After 3 failures in a row a service is left alone for 20 seconds, so requests fail at once instead of waiting. Known trips are not affected |
| **OSRM is slow** | At most 12 requests per worker process wait for outside services. Others get `busy`, so known trips and health checks still get through |
| **Census geocoder** | Only street addresses fail. Towns and coordinates still work |
| **Redis** | The API works, slower: no memory of earlier answers, no client limit, and each process spaces its own calls to OSRM. Redis is tried again every 5 seconds |
| **PostgreSQL** | Stations are in memory, so planning continues. `ready` answers 503 |
| **The API process** | Docker restarts it. Caddy holds requests for up to 30 seconds meanwhile |
| **A new release** | If it does not become healthy, the previous version returns |

## Source layout

```
apps/
  api/        the route endpoint, its input and output
  planner/    geometry, corridor, optimizer, plan, thinning the map line
  routing/    OSRM, openrouteservice, call spacing, route memory
  places/     towns, addresses, the US border
  stations/   price list import, station positions, in-memory index
  common/     errors, limits, health, logs, request ids, safe cache access
  web/        map page
config/       settings for dev, test and production
data/         prices, positions, towns and border, with their sources
deploy/       Terraform, Caddy, production stack, release scripts
scripts/      checks, locked requirements, load test
tests/        422 tests
```

## Security

- Only ports 80 and 443 are open to all, and SSH to one address. PostgreSQL and Redis sit in a Docker network without access to or from outside.
- Containers have a read-only file system and no Linux capabilities they do not need. The API runs without root.
- Production settings refuse to start with a missing or weak secret, or with a wildcard host name.
- The admin site is off unless `ADMIN_ENABLED` is set.
- The map page allows scripts from its own server only, and shows API text as text, never as HTML.
- Places are not written to the log by the API.
