# API reference

Interactive version: `/api/v1/docs/`. Machine-readable: `/api/v1/schema/`.

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/v1/routes/` | Plan a trip |
| `GET` | `/api/v1/health/live/` | The process is up |
| `GET` | `/api/v1/health/ready/` | Database and cache work. 503 without the database |
| `GET` | `/` | Map page |

## POST /api/v1/routes/

| Field | Required | Meaning |
|---|:-:|---|
| `start` | yes | `"City, ST"`, a street address with city and state, or `"latitude, longitude"`. Up to 200 characters |
| `finish` | yes | The same formats |
| `starting_fuel_gallons` | no | 0 to 50. Default: a full tank |

Unknown fields are refused, because ignoring a misspelt one would give a wrong answer without a word.

### Answer

| Field | Meaning |
|---|---|
| `summary.total_fuel_cost` | US dollars paid at the stops |
| `summary.total_fuel_cost_with_starting_fuel` | The same, plus the starting fuel that was used, at the average price along the route |
| `summary.distance_miles`, `duration_hours` | Driving distance, and time without breaks |
| `summary.gallons_bought`, `gallons_used` | They differ by the starting fuel |
| `fuel_stops[]` | In driving order: `station`, `mile`, `gallons_on_arrival`, `gallons`, `price_per_gallon`, `cost` |
| `fuel_stops[].station.position` | `exit`: placed at its motorway exit. `town`: only its town is known, so it can be a few miles off |
| `geometry` | The route as a GeoJSON line, longitude first |
| `map_url` | Opens the trip on a map. The places come after `#`, which browsers never send to a server |
| `meta.routing_calls` | Calls to the routing service for this answer: 1, 0 if remembered, 2 if the first service failed |
| `meta.address_calls`, `stations_considered`, `took_ms` | Address look-ups, stations near the route, time on the server |

## Errors

All errors look the same. `code` is stable, for programs. `message` is for people.

```json
{
  "error": {
    "code": "state_required",
    "message": "Add the state to \"London\", for example \"London, AR\".",
    "details": { "field": "start", "states": ["AR", "CA", "IN"] },
    "request_id": "3aba710755784a3c86688c81c87264e0"
  }
}
```

| Status | Code | When |
|---|---|---|
| 400 | `invalid_input` | A field is missing, unknown or out of range |
| 400 | `malformed_request` | Not valid JSON |
| 400 | `invalid_place`, `unknown_place` | Not a usable format, or no such place. Suggestions if the name is close to a real one |
| 400 | `state_required` | The town exists in several states. They are listed |
| 400 | `ambiguous_place` | Several towns of that name in one state. Their coordinates are listed |
| 400 | `outside_usa` | Not in the 50 states or Washington DC |
| 400 | `same_place` | Start and finish are the same |
| 400 | `no_route` | No road connects them, for example to Hawaii |
| 400 | `no_station_in_range` | A stretch is longer than the fuel lasts. The miles are given |
| 413 | `request_too_large` | Body above 16 KB. Above 64 KB the proxy refuses it, without a JSON body |
| 415 | `unsupported_media_type` | Not `application/json` |
| 429 | `rate_limited` | More than 60 requests in a clock minute |
| 503 | `routing_unavailable`, `address_service_unavailable` | An outside service failed or its queue is full |
| 503 | `busy` | Too many requests are waiting for outside services |
| 503 | `no_stations`, `unavailable` | No prices imported, or the database cannot be reached |

429 and 503 answers carry `Retry-After`. Every answer has an `X-Request-ID` header that also appears in the server's log.
