"use strict";

// A client of the public API. Everything the API returns is added as text, never as HTML.
(() => {
  const form = document.getElementById("trip");
  const button = form.querySelector("button");
  const message = document.getElementById("message");
  const result = document.getElementById("result");
  const calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const map = L.map("map", { zoomAnimation: !calm, fadeAnimation: !calm }).setView([39.5, -98.4], 4);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  }).addTo(map);
  map.attributionControl.setPrefix('<a href="https://leafletjs.com">Leaflet</a>');
  const drawn = L.featureGroup().addTo(map);

  let latest = 0; // an older answer that arrives late must not replace a newer one

  const dollars = (value, digits = 2) =>
    value.toLocaleString("en-US", { style: "currency", currency: "USD", minimumFractionDigits: digits, maximumFractionDigits: digits });
  const number = (value, digits = 0) =>
    value.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });

  function element(tag, className, ...children) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    node.append(...children);
    return node;
  }

  function say(text, isError = false) {
    message.className = isError ? "error" : "";
    message.replaceChildren(...(text ? [text] : []));
  }

  function hoursAndMinutes(hours) {
    const minutes = Math.round(hours * 60);
    return `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
  }

  // ---- errors --------------------------------------------------------------------------------

  function choicesFor(details) {
    if (details.suggestions) return details.suggestions;
    if (details.options) return details.options.map((place) => `${place.latitude}, ${place.longitude}`);
    if (details.states && details.states.length <= 12) {
      const typed = form.elements[details.field].value.trim();
      return details.states.map((state) => `${typed}, ${state}`);
    }
    return [];
  }

  function showError(error) {
    say(error.message, true);
    const details = error.details || {};
    const input = details.field && form.elements[details.field];
    if (!input) return;
    input.setAttribute("aria-invalid", "true");
    const choices = choicesFor(details);
    if (!choices.length) {
      input.focus();
      return;
    }
    const list = element("div", "choices");
    for (const choice of choices) {
      const option = element("button", "", choice);
      option.type = "button";
      option.addEventListener("click", () => {
        input.value = choice;
        plan();
      });
      list.append(option);
    }
    message.append(list);
  }

  // ---- the plan ------------------------------------------------------------------------------

  function popup(stop) {
    const { station } = stop;
    const box = element("div", "");
    box.append(
      element("div", "name", station.name),
      element("div", "", `${station.address}, ${station.city}, ${station.state}`),
      element("div", "", `Buy ${number(stop.gallons, 1)} gal at ${dollars(stop.price_per_gallon, 3)}: ${dollars(stop.cost)}`),
    );
    if (station.position === "town") box.append(element("div", "small", "Shown at its town. The station can be a few miles away."));
    return box;
  }

  function endItem(label, detail) {
    return element("li", "end", element("div", "name", label), element("div", "small", detail));
  }

  function stopItem(stop, marker) {
    const { station } = stop;
    const open = element(
      "button", "",
      element("span", "number", String(stop.order)),
      element("div", "row", element("span", "name", station.name), element("span", "name", dollars(stop.cost))),
      element("div", "small", `${station.city}, ${station.state}, ${station.address}`),
      element("div", "row small",
        element("span", "", `Mile ${number(stop.mile)}`),
        element("span", "", `${number(stop.gallons, 1)} gal at ${dollars(stop.price_per_gallon, 3)}`)),
    );
    open.type = "button";
    open.addEventListener("click", () => {
      map.setView(marker.getLatLng(), Math.max(map.getZoom(), 9));
      marker.openPopup();
    });
    return element("li", "", open);
  }

  function show(trip) {
    const { summary } = trip;
    drawn.clearLayers();
    const line = trip.geometry.coordinates.map(([longitude, latitude]) => [latitude, longitude]);
    L.polyline(line, { color: "#ffffff", weight: 8, interactive: false }).addTo(drawn);
    L.polyline(line, { color: "#0a6143", weight: 5, interactive: false }).addTo(drawn);
    for (const place of [trip.start, trip.finish]) {
      const icon = L.divIcon({ className: "endpoint", iconSize: [18, 18] });
      L.marker([place.latitude, place.longitude], { icon, alt: place.label }).bindPopup(element("div", "name", place.label)).addTo(drawn);
    }

    const items = [endItem(trip.start.label, `Leaves with ${number(trip.vehicle.starting_fuel_gallons, 1)} gallons`)];
    for (const stop of trip.fuel_stops) {
      const icon = L.divIcon({ className: "number", html: String(stop.order), iconSize: [28, 28] });
      const marker = L.marker([stop.station.latitude, stop.station.longitude], { icon, alt: `Fuel stop ${stop.order}`, zIndexOffset: 1000 })
        .bindPopup(popup(stop))
        .addTo(drawn);
      items.push(stopItem(stop, marker));
    }
    items.push(endItem(trip.finish.label, `Mile ${number(summary.distance_miles)}`));

    document.getElementById("cost").textContent = dollars(summary.total_fuel_cost);
    document.getElementById("distance").textContent = `${number(summary.distance_miles)} mi`;
    document.getElementById("duration").textContent = hoursAndMinutes(summary.duration_hours);
    document.getElementById("gallons").textContent = number(summary.gallons_bought, 1);
    document.getElementById("itinerary").replaceChildren(...items);
    document.getElementById("note").textContent =
      (summary.fuel_stops ? "" : "The starting fuel is enough for this trip. ") +
      `Including the fuel already in the tank, the trip costs ${dollars(summary.total_fuel_cost_with_starting_fuel)}.`;
    result.hidden = false;
    map.fitBounds(drawn.getBounds(), { padding: [30, 30] });
  }

  async function plan() {
    const trip = { start: form.elements.start.value.trim(), finish: form.elements.finish.value.trim() };
    const fuel = form.dataset.startingFuel;
    if (fuel) trip.starting_fuel_gallons = Number(fuel);
    // The part after # is never sent to a server.
    history.replaceState(null, "", `#${new URLSearchParams(trip)}`);

    const mine = ++latest;
    button.disabled = true;
    result.hidden = true;
    for (const input of form.querySelectorAll("input")) input.removeAttribute("aria-invalid");
    say("Finding the route and the cheapest stops…");
    try {
      const response = await fetch(document.body.dataset.api, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(trip),
      });
      const body = await response.json();
      if (mine !== latest) return;
      if (response.ok) {
        say("");
        show(body);
      } else {
        drawn.clearLayers();
        showError(body.error);
      }
    } catch {
      if (mine === latest) say("The server could not be reached. Check your connection and try again.", true);
    } finally {
      if (mine === latest) button.disabled = false;
    }
  }

  function planFromAddress() {
    const wanted = new URLSearchParams(location.hash.slice(1));
    form.elements.start.value = wanted.get("start") || "";
    form.elements.finish.value = wanted.get("finish") || "";
    form.dataset.startingFuel = wanted.get("starting_fuel_gallons") || "";
    if (form.elements.start.value && form.elements.finish.value) plan();
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    plan();
  });
  window.addEventListener("hashchange", planFromAddress);
  planFromAddress();
})();
