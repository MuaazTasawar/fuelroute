# Design decisions

| Decision | Why | What it costs |
|---|---|---|
| **Station positions are worked out once and committed** | 6,626 address look-ups at run time would be slow, and free services do not allow them | New stations in a price list need a rebuild by a developer |
| **Towns are looked up in memory** | Most trips are between towns. This keeps a new trip at one outside call | About 1 to 2 seconds more at startup |
| **Exact optimizer instead of a simple rule** | A simple rule leaves money on the table, and nobody notices | Harder to read, so it is explained and checked against brute force |
| **A stop costs $5 in the choice** | Without it a plan stops to save a few cents | Fuel cost can be a few dollars above the minimum. `FUEL_STOP_COST=0` turns it off |
| **Full tank at the start** | The brief does not say, and a truck normally leaves its base full | The first 500 miles look free, so a second total includes that fuel |
| **Median of several prices** | The list does not say which is current. The lowest would promise too much | Can differ from the pump |
| **POST, not GET** | Places can be home addresses. They do not belong in web addresses and proxy logs | No caching by browsers |
| **OSRM's public server** | Free, no key, whole route in one call | One request a second, no promises. Hence the memory, the queue and the backup |
| **Threads, not async** | Django's ORM and NumPy are synchronous, and few requests wait at once | Waiting requests hold a thread, so their number is limited |
| **No client limit when Redis is down** | Being up matters more | A flood during an outage is not held back |
| **PostgreSQL for data that is in files** | Imports are complete or not at all, and all servers see the same version | One more service |
| **One server** | Fits the task and costs about $0.69 a day | No failover |
| **Terraform state on the developer's PC** | One developer, nine resources | Losing the folder means deleting the server by hand |
