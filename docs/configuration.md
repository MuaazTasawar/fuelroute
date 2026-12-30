# Configuration

Nothing needs setting for local use. All values are environment variables. In production a missing or weak required value stops the start.

## Required in production

| Variable | Meaning |
|---|---|
| `DJANGO_SECRET_KEY` | At least 50 random characters |
| `DJANGO_ALLOWED_HOSTS` | Exact host names, separated by commas. `*` is refused |
| `DATABASE_URL` | `postgres://user:password@host:5432/name` |
| `REDIS_URL` | `redis://host:6379/0` |

`deploy/release.sh` creates the secrets on the server, where they stay.

## Optional

| Variable | Default | Meaning |
|---|---|---|
| `ORS_API_KEY` | none | Turns on the second routing service. [Free key](https://openrouteservice.org/dev/#/signup) |
| `ROUTING_OSRM_URL` | public server | Your own OSRM server |
| `ROUTING_OSRM_INTERVAL` | `1.0` | Seconds between calls. The public server allows one a second; use `0` only for your own |
| `ROUTING_ORS_URL` | public server | Your own openrouteservice server |
| `OUTGOING_USER_AGENT` | `fuelroute/1.0` | How this service introduces itself to others |
| `VEHICLE_RANGE_MILES` | `500` | Miles on a full tank |
| `VEHICLE_MILES_PER_GALLON` | `10` | |
| `FUEL_STOP_COST` | `5` | Dollars a stop must save. `0` gives the lowest fuel cost, with more stops |
| `CLIENT_REQUESTS_PER_MINUTE` | `60` | Per client address. `0` means no limit |
| `PROXY_COUNT` | `0`, production `1` | Proxies in front that set `X-Forwarded-For` |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | none | Production only. Full origins such as `https://api.example.com`, needed only for signing in to the admin site through a proxy |
| `DJANGO_DEBUG` | on in development | Development settings only. Production has no debug mode |
| `ADMIN_ENABLED` | off, development on | Django's admin site |
| `SECURE_HSTS_SECONDS` | one year | How long browsers insist on HTTPS. One day for `sslip.io` names |
| `LOG_LEVEL` | `INFO` | |
| `LOG_FORMAT` | `text`, production `json` | |
| `API_PORT` | `8000` | Local port, for `docker compose` only |
