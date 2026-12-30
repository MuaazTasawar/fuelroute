# Optimizer

Code: [`apps/planner/optimizer.py`](../apps/planner/optimizer.py)

## The problem

Stations lie at known miles along the route, each with a price. The tank lasts 500 miles. Choose where to stop and how much to buy, so that the tank never runs dry and the money spent, plus a fixed cost for each stop, is as low as possible.

Simple rules get this wrong. "Stop at the cheapest station in reach" may stop too early and too often. "Always fill up" buys dear fuel that a cheaper station 100 miles on would have sold.

## Why few cases are enough

Take two stops in a row. Move one gallon from the dearer to the cheaper one, and the plan gets no worse. That works until either the first tank is full, or the truck reaches the second stop empty. So some cheapest plan does one of two things at each stop:

- **fill the tank**, or
- **buy just enough to reach the next stop empty**.

Only these need checking. For each station the optimizer keeps two numbers: the lowest cost to arrive empty, and the lowest cost to leave full. They follow from the stations before it, and the plan is read backwards from the finish.

## Speed

Each station is compared only with those within one tank. The ways to arrive are already sorted by remaining fuel, so a running minimum answers all of them at once in NumPy.

## What a stop costs

A stop has to be worth it: $5, plus the fuel for leaving the route and coming back. This steers the choice only. `total_fuel_cost` is always gallons times price. `FUEL_STOP_COST=0` gives the lowest fuel bill, with more stops.

## How it is checked

- **By hand:** small cases with a known answer, such as a dear station that should sell just enough to reach a cheap one.
- **Against brute force:** a separate solver tries every whole mile of fuel at every station, on random trips. Both must find the same cost.
- **By driving it:** every plan on realistic random trips is replayed. The tank never goes below empty or above full.
- **By logic:** a bigger tank never costs more.

## No plan

If a stretch has no station in reach, the answer is `no_station_in_range` with the miles where it begins and ends.
