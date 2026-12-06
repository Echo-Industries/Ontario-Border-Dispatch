const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");

const html = fs.readFileSync(path.join(__dirname, "../cad.html"), "utf8");
const script = html.match(/<script>\s*([\s\S]*?)<\/script>/)[1];

async function loadPage(live, search = "", backgrounds = [], mocks = {}) {
  const elements = new Map();
  function element(id) {
    if (!elements.has(id)) {
      const classes = new Set();
      elements.set(id, {
      hidden: id === "cadApp", style: {}, textContent: "", innerHTML: "", listeners: {}, disabled: false, children: [], value: "", checked: false,
      classList: { add: (name) => classes.add(name), remove: (name) => classes.delete(name), contains: (name) => classes.has(name) },
      addEventListener(type, handler) { this.listeners[type] = handler; }, setAttribute() {},
      append(...items) { this.children.push(...items); },
      replaceChildren(...items) { this.children = items; },
      appendChild(item) { this.children.push(item); return item; },
      querySelector(selector) { return selector === ".no-calls" && this.innerHTML.includes('class="empty-state no-calls"') ? {} : null; },
      querySelectorAll() { return []; }, reset() {},
      });
    }
    return elements.get(id);
  }
  function createNode() {
    const classes = new Set();
    return {
      className: "", textContent: "", type: "", listeners: {}, children: [], style: { setProperty() {} },
      classList: {
        add: (...names) => names.forEach((name) => classes.add(name)),
        remove: (...names) => names.forEach((name) => classes.delete(name)),
        contains: (name) => classes.has(name),
      },
      setAttribute() {}, append(...items) { this.children.push(...items); },
      addEventListener(type, handler) { this.listeners[type] = handler; }, remove() {},
    };
  }
  const timers = [];
  const intervals = [];
  const requests = [];
  const markers = [];
  const lines = [];
  let now = 0;
  let nextFrame = 1;
  const frames = new Map();
  function advanceFrame(time) {
    now = time;
    const callbacks = [...frames.values()];
    frames.clear();
    callbacks.forEach((callback) => callback(now));
  }
  let mapCreatedVisible = false;
  const map = { handlers: {}, pans: [], setView() {}, fitBounds() {}, on(event, handler) { this.handlers[event] = handler; }, invalidateSize() {}, getZoom() { return 0; }, panTo(position) { this.pans.push(Array.from(position)); }, hasLayer() { return false; }, removeLayer(layer) { layer.removed = true; } };
  let mapImage;
  const L = {
    CRS: { Simple: {} },
    map() { mapCreatedVisible = !element("cadApp").hidden; return map; },
    imageOverlay(url, bounds) { mapImage = { url, bounds }; return { addTo() {} }; },
    divIcon(options) { return options; },
    polyline(points, options) {
      const line = { points, options, removed: false, addTo() { lines.push(this); return this; }, setLatLngs(value) { this.points = value; } };
      return line;
    },
    marker(position, options) {
      const marker = {
        position, options, handlers: {},
        on(event, handler) { this.handlers[event] = handler; },
        setLatLng(value) { this.position = value; },
        getLatLng() { return { lat: this.position[0], lng: this.position[1] }; },
        setIcon(value) { this.options.icon = value; },
        addTo() {}, getElement() { return null; },
      };
      markers.push(marker);
      return marker;
    },
  };
  const response = (status, data) => ({ status, ok: status >= 200 && status < 300, json: async () => data });
  const body = createNode();
  const context = {
    document: { getElementById: element, createElement: createNode, body },
    window: { L, CadNavigation: mocks.navigation, location: { search, assign() {} }, confirm: () => true },
    L, URLSearchParams, console,
    performance: { now: () => now },
    requestAnimationFrame: (callback) => { const id = nextFrame++; frames.set(id, callback); return id; },
    cancelAnimationFrame: (id) => frames.delete(id),
    fetch: async (url, options = {}) => {
      requests.push({ url, options });
      if (mocks.responses?.[url]) {
        const reply = typeof mocks.responses[url] === "function" ? await mocks.responses[url](options) : mocks.responses[url];
        return response(reply.status, reply.data);
      }
      if (url === "/api/cad/live") return response(live.status, live.data);
      if (url === "/api/cad/departments" && mocks.departments) return response(mocks.departments.status, mocks.departments.data);
      if (url === "/api/cad/department" && mocks.selection) return response(mocks.selection.status, mocks.selection.data);
      if (url === "/api/cad/backgrounds") return response(200, { images: backgrounds });
      if (url === "/health") return response(200, { announcer_api: "ok" });
      return response(200, {});
    },
    setTimeout: (callback) => { timers.push(callback); return timers.length; },
    clearTimeout() {},
    setInterval: (callback, delay) => { intervals.push({ callback, delay }); },
  };
  vm.runInNewContext(script, context);
  await new Promise((resolve) => setImmediate(resolve));
  return { element, body, timers, intervals, requests, markers, lines, map, mapCreatedVisible, mapImage, advanceFrame, frames };
}

function toastMessages(page) {
  return page.element("toastStack").children.map((toast) => toast.children[0].textContent);
}

test("OAuth error survives the initial unauthorized feed and healthy status", async () => {
  const page = await loadPage({ status: 401, data: { error: "Sign in with Discord." } }, "?error=Missing+department+role.");
  assert.deepEqual(toastMessages(page), ["Missing department role."]);
  assert.equal(page.element("gate").style.display, "block");
  assert.equal(page.timers.length, 0);
});

test("sign-in screen shows no toast and hides the header", async () => {
  const page = await loadPage({ status: 401, data: { error: "Sign in with Discord to access the CAD." } });
  assert.deepEqual(toastMessages(page), []);
  assert.equal(page.element("topbar").hidden, true);
  assert.equal(page.element("gate").style.display, "block");
  assert.equal(page.body.classList.contains("gate-view"), true);
});

test("authorized feed opens CAD before initializing the map", async () => {
  const page = await loadPage({ status: 200, data: { user: { name: "Dispatcher" }, department_label: "CBSA", units: [], calls: [], updated_at: 1 } });
  assert.equal(page.element("cadApp").hidden, false);
  assert.equal(page.element("gate").style.display, "none");
  assert.equal(page.body.classList.contains("gate-view"), false);
  assert.equal(page.mapCreatedVisible, true);
  assert.equal(page.mapImage.url, "/assets/cad/map.png");
});

test("enroute displays and updates a street route, then announces arrival once", async () => {
  const unit = { username: "Officer", callsign: "A", team: "Police", vehicle: "Car", x: 0, z: 0 };
  const live = { status: 200, data: { user: { name: "Dispatcher" }, own_username: "Officer", department: "cbsa",
    department_label: "CBSA", units: [unit], calls: [], updated_at: 1,
    navigation: { id: "uuid", call_number: "7", destination: { x: 300, z: 300 }, arrival_radius: 100 } } };
  const navigation = { createGraph: () => ({}), route: (_graph, start, end) => ({
    points: [start, { x: start.x, z: end.z }, end], startGap: 0, endGap: 5,
  }) };
  const page = await loadPage(live, "", [], { navigation, responses: {
    "/assets/cad/navigation/roads-summer.json": { status: 200, data: {} },
  } });
  assert.equal(page.lines.length, 1);
  assert.equal(page.lines[0].options.color, "#ffdf00");
  assert.equal(page.lines[0].points.length, 3);
  assert.match(page.element("navigationStatus").textContent, /10 studs/);
  await page.timers.at(-1)();
  assert.equal(page.lines.length, 1);
  live.data.units = [{ ...unit, x: 150, z: 150 }];
  await page.timers.at(-1)();
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(page.lines.length, 2);
  assert.equal(page.lines[0].removed, true);
  live.data.units = [{ ...unit, x: 300, z: 250 }];
  await page.timers.at(-1)();
  assert.equal(page.lines[1].removed, true);
  assert.equal(page.element("map").classList.contains("arrival-pulse"), true);
  assert.deepEqual(toastMessages(page), ["Arrived at call 7."]);
  await page.timers.at(-1)();
  assert.deepEqual(toastMessages(page), ["Arrived at call 7."]);
});

test("navigation failures and access loss remove the route without reporting arrival", async () => {
  const unit = { username: "Officer", callsign: "A", team: "Police", vehicle: "Car", x: 0, z: 0 };
  const live = { status: 200, data: { user: { name: "Dispatcher" }, own_username: "Officer", department: "cbsa",
    department_label: "CBSA", units: [unit], calls: [], updated_at: 1,
    navigation: { id: "uuid", call_number: "7", destination: { x: 300, z: 300 }, arrival_radius: 100 } } };
  const navigation = { createGraph: () => ({}), route: (_graph, start, end) => ({ points: [start, end], startGap: 0, endGap: 0 }) };
  const page = await loadPage(live, "", [], { navigation, responses: {
    "/assets/cad/navigation/roads-summer.json": { status: 200, data: {} },
  } });
  live.data.units = [];
  await page.timers.at(-1)();
  assert.equal(page.lines[0].removed, true);
  assert.match(page.element("navigationStatus").textContent, /position is missing/);
  assert.equal(toastMessages(page).some((message) => message.includes("Arrived")), false);
  live.status = 403;
  live.data = { error: "Access revoked." };
  await page.timers.at(-1)();
  assert.equal(page.element("navigationStatus").hidden, true);
});

test("a missing road graph or unavailable call feed surfaces an error instead of a straight route", async () => {
  const live = { status: 200, data: { user: { name: "Dispatcher" }, own_username: "Officer", department: "cbsa",
    department_label: "CBSA", units: [{ username: "Officer", callsign: "A", team: "Police", vehicle: "Car", x: 0, z: 0 }],
    calls: [], updated_at: 1, navigation: { id: "uuid", call_number: "7", destination: { x: 300, z: 300 }, arrival_radius: 100 } } };
  const navigation = { createGraph: () => ({}), route: () => { throw new Error("No connected street route is available for this call."); } };
  const page = await loadPage(live, "", [], { navigation, responses: {
    "/assets/cad/navigation/roads-summer.json": { status: 404, data: {} },
  } });
  assert.equal(page.lines.length, 0);
  assert.match(page.element("navigationStatus").textContent, /road data could not be loaded/i);
  live.data.navigation_error = "Live call status is unavailable.";
  await page.timers.at(-1)();
  assert.match(page.element("navigationStatus").textContent, /Live call status is unavailable/);
  assert.equal(page.lines.length, 0);
  assert.equal(toastMessages(page).some((message) => message.includes("Arrived")), false);
});

test("a closed call removes its route and a different call can arrive", async () => {
  const live = { status: 200, data: { user: { name: "Dispatcher" }, own_username: "Officer", department: "cbsa",
    department_label: "CBSA", units: [{ username: "Officer", callsign: "A", team: "Police", vehicle: "Car", x: 0, z: 0 }],
    calls: [], updated_at: 1, navigation: { id: "old", call_number: "7", destination: { x: 300, z: 300 }, arrival_radius: 100 } } };
  const navigation = { createGraph: () => ({}), route: (_graph, start, end) => ({ points: [start, end], startGap: 0, endGap: 0 }) };
  const page = await loadPage(live, "", [], { navigation, responses: { "/assets/cad/navigation/roads-summer.json": { status: 200, data: {} } } });
  live.data.navigation = null;
  await page.timers.at(-1)();
  assert.equal(page.lines[0].removed, true);
  assert.equal(page.element("navigationStatus").hidden, true);
  live.data.navigation = { id: "new", call_number: "7", destination: { x: 0, z: 0 }, arrival_radius: 100 };
  await page.timers.at(-1)();
  assert.deepEqual(toastMessages(page), ["Arrived at call 7."]);
});

test("a late road download cannot restore a route after access is revoked", async () => {
  const live = { status: 200, data: { user: { name: "Dispatcher" }, own_username: "Officer", department: "cbsa",
    department_label: "CBSA", units: [{ username: "Officer", callsign: "A", team: "Police", vehicle: "Car", x: 0, z: 0 }],
    calls: [], updated_at: 1, navigation: { id: "uuid", call_number: "7", destination: { x: 300, z: 300 }, arrival_radius: 100 } } };
  let resolveRoads;
  const roads = new Promise((resolve) => { resolveRoads = resolve; });
  const navigation = { createGraph: () => ({}), route: (_graph, start, end) => ({ points: [start, end], startGap: 0, endGap: 0 }) };
  const page = await loadPage(live, "", [], { navigation, responses: { "/assets/cad/navigation/roads-summer.json": () => roads } });
  live.status = 403;
  live.data = { error: "Access revoked." };
  await page.timers.at(-1)();
  resolveRoads({ status: 200, data: {} });
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(page.lines.length, 0);
  assert.equal(page.element("navigationStatus").hidden, true);
});

test("map calibration reprojects the active route", async () => {
  const live = { status: 200, data: { user: { name: "Dispatcher" }, own_username: "Officer", department: "cbsa",
    department_label: "CBSA", units: [{ username: "Officer", callsign: "A", team: "Police", vehicle: "Car", x: 0, z: 0 }],
    calls: [], updated_at: 1, navigation: { id: "uuid", call_number: "7", destination: { x: 300, z: 300 }, arrival_radius: 100 } } };
  const navigation = { createGraph: () => ({}), route: (_graph, start, end) => ({ points: [start, end], startGap: 0, endGap: 0 }) };
  const calibration = { x_scale: 2, x_offset: 10, z_scale: -2, z_offset: 20 };
  const page = await loadPage(live, "", [], { navigation, responses: {
    "/assets/cad/navigation/roads-summer.json": { status: 200, data: {} },
    "/api/cad/map-calibration": (options) => ({ status: 200, data: { calibration: options.method === "POST" ? calibration : null } }),
  } });
  page.element("calibrateButton").listeners.click();
  for (const [id, value] of [["calX1", "-500"], ["calZ1", "-800"], ["calX2", "500"], ["calZ2", "800"]]) page.element(id).value = value;
  page.element("pickPoint1").listeners.click();
  page.map.handlers.click({ latlng: { lng: -990, lat: 1620 } });
  page.element("pickPoint2").listeners.click();
  page.map.handlers.click({ latlng: { lng: 1010, lat: -1580 } });
  await page.element("saveCalibration").listeners.click();
  assert.deepEqual(Array.from(page.lines[0].points[0]), [20, 10]);
  assert.deepEqual(Array.from(page.lines[0].points[1]), [-580, 610]);
});

test("fire and DOT show department logos and their report workflows", async () => {
  for (const [department, reportType, label] of [["fire", "medical", "Medical report"], ["dot", "maintenance", "Maintenance report"]]) {
    const page = await loadPage({ status: 200, data: { user: { name: "Dispatcher" }, department, department_label: department, units: [], calls: [], updated_at: 1 } }, "", [], {
      responses: { "/api/cad/reports": (options) => options.method === "POST"
        ? { status: 201, data: { id: "TEST0000001" } }
        : { status: 200, data: { reports: [{ id: "TEST0000001", type: reportType, officer: { username: "Member" }, created_at: "today", location: "Main", details: "<safe>" }] } } },
    });
    assert.equal(page.element("departmentLogo").src, `/assets/cad/${department}.png`);
    assert.equal(page.element("openNcic").hidden, true);
    assert.equal(page.element("openReports").hidden, false);
    await page.element("openReports").listeners.click();
    assert.match(page.element("reportType").innerHTML, new RegExp(label));
    assert.match(page.element("reportHistory").innerHTML, /&lt;safe&gt;/);
    page.element("reportType").value = reportType;
    page.element("reportLocation").value = "Main";
    page.element("reportDetails").value = "Helped";
    await page.element("reportForm").listeners.submit({ preventDefault() {} });
    const post = page.requests.find((item) => item.url === "/api/cad/reports" && item.options.method === "POST");
    assert.deepEqual(JSON.parse(post.options.body), { type: reportType, location: "Main", details: "Helped" });
    assert.match(page.element("recordsStatus").textContent, /Saved TEST0000001/);
  }
});

test("empty call queue is not rebuilt on each feed refresh", async () => {
  const page = await loadPage({ status: 200, data: { user: { name: "Dispatcher" }, department_label: "CBSA", units: [], calls: [], updated_at: 1 } });
  const list = page.element("incidentList");
  list.innerHTML += "<!-- preserved -->";
  await page.timers[page.timers.length - 1]();
  assert.match(list.innerHTML, /preserved/);
});

test("unit movement and follow camera interpolate, retarget, and stop following", async () => {
  const live = { status: 200, data: { user: { name: "Dispatcher" }, department_label: "CBSA",
    units: [{ username: "Officer", callsign: "A", team: "Police", vehicle: "Car", x: 100, z: 200 }], calls: [], updated_at: 1 } };
  const page = await loadPage(live);
  const marker = page.markers[0];
  marker.handlers.click();
  live.data.units = [{ ...live.data.units[0], x: 200, z: 300 }];
  await page.timers[page.timers.length - 1]();
  assert.deepEqual(Array.from(marker.position), [2477.5, -2577.5]);
  page.advanceFrame(500);
  assert.deepEqual(Array.from(marker.position), [2427.5, -2527.5]);
  assert.deepEqual(page.map.pans.at(-1), [2427.5, -2527.5]);
  await page.timers[page.timers.length - 1]();
  page.advanceFrame(750);
  assert.deepEqual(Array.from(marker.position), [2402.5, -2502.5]);
  live.data.units = [{ ...live.data.units[0], x: 300, z: 400 }];
  await page.timers[page.timers.length - 1]();
  page.advanceFrame(1250);
  assert.deepEqual(Array.from(marker.position), [2340, -2440]);
  page.element("followButton").listeners.click();
  const pans = page.map.pans.length;
  page.advanceFrame(1750);
  assert.deepEqual(Array.from(marker.position), [2277.5, -2377.5]);
  assert.equal(page.map.pans.length, pans);
});

test("removing a unit cancels its pending animation", async () => {
  const live = { status: 200, data: { user: { name: "Dispatcher" }, department_label: "CBSA",
    units: [{ username: "Officer", callsign: "A", team: "Police", vehicle: "Car", x: 100, z: 200 }], calls: [], updated_at: 1 } };
  const page = await loadPage(live);
  live.data.units = [{ ...live.data.units[0], x: 200 }];
  await page.timers[page.timers.length - 1]();
  assert.equal(page.frames.size, 1);
  live.data.units = [];
  await page.timers[page.timers.length - 1]();
  assert.equal(page.frames.size, 0);
});

test("changing calibration cancels motion and immediately reprojects the latest position", async () => {
  const live = { status: 200, data: { user: { name: "Dispatcher" }, department_label: "CBSA",
    units: [{ username: "Officer", callsign: "A", team: "Police", vehicle: "Car", x: 25, z: 50 }], calls: [], updated_at: 1 } };
  const calibration = { x_scale: 2, x_offset: 10, z_scale: -2, z_offset: 20 };
  const page = await loadPage(live, "", [], {
    responses: { "/api/cad/map-calibration": (options) => ({ status: 200, data: { calibration: options.method === "POST" ? calibration : null } }) },
  });
  live.data.units = [{ ...live.data.units[0], x: 100, z: 200 }];
  await page.timers[page.timers.length - 1]();
  page.advanceFrame(500);
  page.element("calibrateButton").listeners.click();
  for (const [id, value] of [["calX1", "-500"], ["calZ1", "-800"], ["calX2", "500"], ["calZ2", "800"]]) page.element(id).value = value;
  page.element("pickPoint1").listeners.click();
  page.map.handlers.click({ latlng: { lng: -990, lat: 1620 } });
  page.element("pickPoint2").listeners.click();
  page.map.handlers.click({ latlng: { lng: 1010, lat: -1580 } });
  await page.element("saveCalibration").listeners.click();
  assert.equal(page.frames.size, 0);
  assert.deepEqual(Array.from(page.markers[0].position), [-380, 210]);
  page.advanceFrame(1000);
  assert.deepEqual(Array.from(page.markers[0].position), [-380, 210]);
});

test("home opens the chooser and does not resume live polling", async () => {
  const page = await loadPage(
    { status: 200, data: { user: { name: "Dispatcher" }, department_label: "CBSA", units: [], calls: [], updated_at: 1 } },
    "", "", { departments: { status: 200, data: { departments: ["cbsa"] } } },
  );
  await page.element("homeNav").listeners.click();
  assert.equal(page.element("cadApp").hidden, true);
  assert.equal(page.element("departmentPicker").hidden, false);
  await page.timers[page.timers.length - 1]();
  assert.equal(page.element("cadApp").hidden, true);
});

test("unit markers select current data and refresh their callsign", async () => {
  const live = { status: 200, data: { user: { name: "Dispatcher" }, department_label: "CBSA",
    units: [{ username: "Officer", callsign: "OLD", team: "Police", vehicle: "Old car", x: 1, z: 2 }], calls: [], updated_at: 1 } };
  const page = await loadPage(live);
  live.data.units = [{ username: "Officer", callsign: "NEW", team: "Police", vehicle: "New car", x: 3, z: 4 }];
  await page.timers[page.timers.length - 1]();
  page.advanceFrame(1000);
  page.markers[0].handlers.click();
  assert.match(page.markers[0].options.icon.html, /NEW/);
  assert.match(page.element("detailContent").innerHTML, /New car/);
  assert.deepEqual(Array.from(page.markers[0].position), [2673.5, -2674.5]);
});

test("unit written logs show full record and report details and surface errors", async () => {
  const live = { status: 200, data: { user: { name: "Dispatcher" }, department: "fire", department_label: "Fire",
    units: [{ username: "Officer", callsign: "A", team: "Fire", vehicle: "Truck", x: 1, z: 2 }], calls: [], updated_at: 1 } };
  const suspect = { id: "2", username: "Suspect", team: "Civilian", vehicles: [] };
  const record = { id: "WRNT0000001", type: "warrant", suspect, officer: { username: "Officer", callsign: "A" }, department: "cbsa", created_at: "today", reason: "<wanted>", active: true };
  let result = { status: 200, data: { unit: "Officer", records: [record, { id: "FIRE0000001", type: "fire", officer: { username: "Officer" }, location: "Main", details: "<fire>", created_at: "today" }] } };
  const page = await loadPage(live, "", [], { responses: { "/api/cad/unit-logs?username=Officer": () => result } });
  page.markers[0].handlers.click();
  assert.match(page.element("detailContent").innerHTML, /View written logs/);
  await page.element("unitLogsButton").listeners.click();
  assert.equal(page.element("unitLogsView").hidden, false);
  assert.match(page.element("unitLogsHistory").innerHTML, /WRNT0000001/);
  assert.match(page.element("unitLogsHistory").innerHTML, /&lt;wanted&gt;/);
  assert.match(page.element("unitLogsHistory").innerHTML, /&lt;fire&gt;/);
  assert.doesNotMatch(page.element("unitLogsHistory").innerHTML, /close-record/);
  result = { status: 503, data: { error: "Record storage is unavailable." } };
  await page.element("unitLogsButton").listeners.click();
  assert.equal(page.element("recordsStatus").textContent, "Record storage is unavailable.");
});

test("automatic map alignment plots the screenshot position and reverses map coordinates", async () => {
  const live = { status: 200, data: { user: { name: "Dispatcher" }, department_label: "CBSA",
    units: [{ username: "Officer", callsign: "A", team: "Police", vehicle: "Car", x: 2875, z: 3532 }],
    calls: [{ call_number: 1, x: 0, z: 0 }], updated_at: 1 } };
  const page = await loadPage(live);
  assert.deepEqual(Array.from(page.markers[0].position), [-854.5, 197.5]);
  assert.deepEqual(Array.from(page.markers[1].position), [2677.5, -2677.5]);
  page.map.handlers.mousemove({ latlng: { lng: 197.5, lat: -854.5 } });
  assert.equal(page.element("mapCoordinates").textContent, "X 2875 · Z 3532");
});

test("NCIC lookup displays status and switches record categories", async () => {
  const suspect = { id: "2", username: "Suspect", team: "Civilian", wanted_stars: 0, vehicles: [], postal: "123", street: "Main", building: "" };
  const record = { id: "CITN0000001", type: "citation", suspect, officer: { username: "Officer", callsign: "" }, department: "cbsa", created_at: "2026-01-01", reason: "Speeding", vehicle: "Car", plate: "ABC", location: "Main" };
  const page = await loadPage({ status: 200, data: { user: { name: "Dispatcher" }, department_label: "CBSA", units: [], calls: [], updated_at: 1 } }, "", [], {
    responses: { "/api/cad/roster": { status: 200, data: { own_id: "1", players: [suspect] } }, "/api/cad/ncic/2": { status: 200, data: { suspect, status: "clear", records: [record] } } },
  });
  await page.element("openNcic").listeners.click();
  page.element("lookupSuspect").value = "2";
  await page.element("lookupButton").listeners.click();
  assert.match(page.element("lookupResult").innerHTML, /CLEAR/);
  assert.match(page.element("recordHistory").innerHTML, /No records/);
  page.element("recordTabs").listeners.click({ target: { dataset: { category: "citation" } } });
  assert.match(page.element("recordHistory").innerHTML, /CITN0000001/);
  assert.match(page.element("recordHistory").innerHTML, /Speeding/);
});

test("record form pulls vehicle and plate, requires confirmation, and preserves risk override", async () => {
  const suspect = { id: "2", username: "Suspect", team: "Civilian", vehicles: [{ name: "Car", plate: "ABC" }] };
  const page = await loadPage({ status: 200, data: { user: { name: "Dispatcher" }, department_label: "CBSA", units: [], calls: [], updated_at: 1 } }, "", [], {
    responses: { "/api/cad/roster": { status: 200, data: { own_id: "1", players: [suspect] } }, "/api/cad/records": { status: 201, data: { id: "BOLO0000001" } } },
  });
  await page.element("openRecord").listeners.click();
  page.element("recordType").value = "bolo";
  page.element("recordType").listeners.change();
  page.element("recordSuspect").value = "2";
  page.element("recordSuspect").listeners.change();
  assert.equal(page.element("recordVehicle").value, "Car");
  assert.equal(page.element("recordPlate").value, "ABC");
  assert.equal(page.element("vehicleConfirmed").checked, false);
  page.element("recordReason").value = "armed robbery";
  page.element("recordReason").listeners.input();
  assert.equal(page.element("recordRisk").value, "high");
  page.element("recordRisk").value = "low";
  page.element("recordRisk").listeners.change();
  page.element("recordReason").listeners.input();
  assert.equal(page.element("recordRisk").value, "low");
  page.element("vehicleConfirmed").checked = true;
  await page.element("recordForm").listeners.submit({ preventDefault() {} });
  const post = page.requests.find((item) => item.url === "/api/cad/records");
  const body = JSON.parse(post.options.body);
  assert.equal(body.vehicle, "Car");
  assert.equal(body.plate, "ABC");
  assert.equal(body.vehicle_confirmed, true);
  assert.equal(body.risk, "low");
  assert.match(page.element("recordsStatus").textContent, /BOLO0000001/);
});

test("map calibration saves two references and moves markers with the resulting transform", async () => {
  const live = { status: 200, data: { user: { name: "Dispatcher" }, department_label: "CBSA",
    units: [{ username: "Officer", callsign: "A", team: "Police", vehicle: "Car", x: 25, z: 50 }], calls: [], updated_at: 1 } };
  const calibration = { x_scale: 2, x_offset: 10, z_scale: -2, z_offset: 20 };
  const page = await loadPage(live, "", [], {
    responses: { "/api/cad/map-calibration": (options) => ({ status: 200, data: { calibration: options.method === "POST" ? calibration : null } }) },
  });
  page.element("calibrateButton").listeners.click();
  for (const [id, value] of [["calX1", "-500"], ["calZ1", "-800"], ["calX2", "500"], ["calZ2", "800"]]) page.element(id).value = value;
  page.element("pickPoint1").listeners.click();
  page.map.handlers.click({ latlng: { lng: -990, lat: 1620 } });
  page.element("pickPoint2").listeners.click();
  page.map.handlers.click({ latlng: { lng: 1010, lat: -1580 } });
  await page.element("saveCalibration").listeners.click();
  const post = page.requests.find((item) => item.url === "/api/cad/map-calibration" && item.options.method === "POST");
  assert.deepEqual(JSON.parse(post.options.body).points, [
    { x: -500, z: -800, map_x: -990, map_y: 1620 }, { x: 500, z: 800, map_x: 1010, map_y: -1580 },
  ]);
  assert.deepEqual(Array.from(page.markers[0].position), [-80, 60]);
  assert.match(page.element("calibrationWarning").textContent, /calibrated/);
  await page.element("resetCalibration").listeners.click();
  assert.equal(page.requests.find((item) => item.url === "/api/cad/map-calibration" && item.options.method === "DELETE").options.method, "DELETE");
  assert.deepEqual(Array.from(page.markers[0].position), [2627.5, -2652.5]);
  assert.match(page.element("calibrationWarning").textContent, /Automatic/);
});

test("temporary feed errors remain visible and are retried", async () => {
  const page = await loadPage({ status: 503, data: { error: "CAD service credentials were rejected." } });
  assert.deepEqual(toastMessages(page), ["CAD service credentials were rejected."]);
  assert.equal(page.element("gate").style.display, "block");
  assert.equal(page.timers.length, 1);
});

test("background photos slide left every 5 seconds and loop back to the first photo", async () => {
  const images = ["/assets/cad/backgrounds/a.jpg", "/assets/cad/backgrounds/b.jpg"];
  const page = await loadPage({ status: 401, data: { error: "Sign in with Discord." } }, "", images);
  const track = page.element("heroTrack");
  assert.deepEqual(track.children.map((slide) => slide.style.backgroundImage), [
    `url("${images[0]}")`, `url("${images[1]}")`, `url("${images[0]}")`,
  ]);
  assert.equal(track.style.transform, "translateX(0%)");
  const rotation = page.intervals.find((interval) => interval.delay === 5000);
  rotation.callback();
  assert.equal(track.style.transform, "translateX(-100%)");
  assert.equal(track.style.transition, "");
  rotation.callback();
  assert.equal(track.style.transform, "translateX(-200%)");
  track.listeners.transitionend({ target: track });
  assert.equal(track.style.transform, "translateX(0%)");
  assert.equal(track.style.transition, "none");
});

test("a single background photo is shown without starting a rotation", async () => {
  const page = await loadPage({ status: 401, data: { error: "Sign in with Discord." } }, "", ["/assets/cad/backgrounds/a.jpg"]);
  assert.equal(page.element("heroTrack").children.length, 1);
  assert.equal(page.intervals.some((interval) => interval.delay === 5000), false);
});

test("a department conflict opens the chooser with only authorized departments", async () => {
  const page = await loadPage(
    { status: 409, data: { error: "Choose a department to view.", choose_department: true } },
    "",
    [],
    { departments: { status: 200, data: { departments: ["fire", "dot"] } } },
  );
  assert.equal(page.element("cadApp").hidden, true);
  assert.equal(page.element("gate").style.display, "block");
  assert.equal(page.element("signInPanel").hidden, true);
  assert.equal(page.element("departmentPicker").hidden, false);
  assert.equal(page.element("choose-fire").hidden, false);
  assert.equal(page.element("choose-dot").hidden, false);
  assert.equal(page.element("choose-cbsa").hidden, true);
  assert.equal(page.element("choose-opp").hidden, true);
  assert.equal(page.element("pickerEmpty").hidden, true);
  assert.equal(page.timers.length, 0);
});

test("chooser reports missing role configuration alongside authorized departments", async () => {
  const page = await loadPage(
    { status: 409, data: { error: "Choose a department to view." } }, "", [],
    { departments: { status: 200, data: { departments: ["dot"], unconfigured: ["fire"] } } },
  );
  assert.equal(page.element("choose-dot").hidden, false);
  assert.equal(page.element("choose-fire").hidden, true);
  assert.equal(page.element("pickerConfigWarning").hidden, false);
  assert.match(page.element("pickerConfigWarning").textContent, /FIRE/);
});

test("choosing an authorized department posts the selection and opens the live view", async () => {
  const live = { status: 409, data: { error: "Choose a department to view.", choose_department: true } };
  const page = await loadPage(live, "", [], {
    departments: { status: 200, data: { departments: ["cbsa"] } },
    selection: { status: 200, data: { department: "cbsa", label: "CBSA" } },
  });
  live.status = 200;
  live.data = { user: { name: "Dispatcher" }, department_label: "CBSA", units: [], calls: [], updated_at: 1 };
  await page.element("choose-cbsa").listeners.click();
  const post = page.requests.find((request) => request.url === "/api/cad/department");
  assert.equal(post.options.method, "POST");
  assert.deepEqual(JSON.parse(post.options.body), { department: "cbsa" });
  assert.equal(page.element("cadApp").hidden, false);
  assert.equal(page.element("gate").style.display, "none");
});

test("a denied department selection stays on the chooser with the server message", async () => {
  const page = await loadPage(
    { status: 409, data: { error: "Choose a department to view.", choose_department: true } },
    "",
    [],
    {
      departments: { status: 200, data: { departments: ["cbsa"] } },
      selection: { status: 403, data: { error: "Missing department role." } },
    },
  );
  await page.element("choose-cbsa").listeners.click();
  assert.deepEqual(toastMessages(page), ["Missing department role."]);
  assert.equal(page.element("cadApp").hidden, true);
  assert.equal(page.element("departmentPicker").hidden, false);
});
