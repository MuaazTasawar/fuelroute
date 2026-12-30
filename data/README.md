# Data

| File | What it is | Source |
|---|---|---|
| `fuel_prices.csv` | Fuel prices by truck stop, byte for byte as received | Provided with the brief |
| `station_locations.csv` | Position of each US station | Built by `build_locations` |
| `places.csv` | US towns, for the start and finish of a trip | Built by `build_locations` |
| `usa_outline.json` | Border of the 50 states and Washington DC | Built by `build_locations` |
| `town_fixes.csv` | 32 towns placed by hand, each with the reason | Written by hand |

The API needs only these files. It never contacts the sources these were built from.

## Rebuilding

Needed only when the price list gains stations. Downloads about 115 MB into `.downloads/`, then reuses it.

```
python manage.py build_locations
python manage.py import_stations
```

## How stations are located

The price list has addresses such as `I-55, EXIT 178` but no coordinates.

1. The town is looked up in the Census list, then in the USGS list.
   Census gives the middle of a city's area, water included, which for San Francisco is 30 miles out at sea. A city
   with much water therefore gets the centre that USGS lists.
2. If the address names an exit, the exit with that number **on that highway** within 15 miles of the town is used.

| `precision` | Stations | Meaning |
|---|---|---|
| `exit` | 3,450 | At its motorway exit |
| `town` | 3,176 | At its town's centre, because the address has no exit or the exit does not exist there |
| `ambiguous`, `missing` | 0 | Kept so that future price lists cannot hide a problem |

Checked against 255 stations that OpenStreetMap maps separately with their store number (December 2026):

| `precision` | Checked | Median error | 95% within | Largest |
|---|---|---|---|---|
| `exit` | 114 | 0.4 miles | 1.7 miles | 3.4 miles |
| `town` | 141 | 1.8 miles | 6.7 miles | 11.4 miles |

Most of those 255 are chain stations, so independent stations may differ.

## Prices

- Rows of the same station are merged. 8,151 rows become 6,626 US stations; Canadian stations are left out.
- Some stations have several prices, and the list does not say which is current. The median is used.

## Licences

- Exit positions in `station_locations.csv` come from OpenStreetMap: © OpenStreetMap contributors, available under the
  [Open Database License](https://opendatacommons.org/licenses/odbl/1-0/).
- Town positions come from the US Census Bureau's Gazetteer files and the USGS Geographic Names Information System,
  both in the public domain.

## The border

`usa_outline.json` is the Census Bureau's 1:5,000,000 outline of the 50 states and Washington DC, in the public domain.
It decides whether coordinates are in the USA. Points within a few hundred metres of a border or a coast can be wrong.
