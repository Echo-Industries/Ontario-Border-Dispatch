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
    if (!elements.has(id)) elements.set(id, {
      hidden: id === "cadApp", style: {}, textContent: "", innerHTML: "", listeners: {}, disabled: false, children: [],
      addEventListener(type, handler) { this.listeners[type] = handler; }, setAttribute() {},
      append(...items) { this.children.push(...items); },
      replaceChildren(...items) { this.children = items; },
      appendChild(item) { this.children.push(item); return item; },
    });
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
  let mapCreatedVisible = false;
  const map = { setView() {}, fitBounds() {}, on() {}, invalidateSize() {} };
  let mapImage;
  const L = {
    CRS: { Simple: {} },
    map() { mapCreatedVisible = !element("cadApp").hidden; return map; },
    imageOverlay(url, bounds) { mapImage = { url, bounds }; return { addTo() {} }; },
  };
  const response = (status, data) => ({ status, ok: status >= 200 && status < 300, json: async () => data });
  const body = createNode();
  const context = {
    document: { getElementById: element, createElement: createNode, body },
    window: { L, location: { search, assign() {} } },
    L, URLSearchParams, console,
    fetch: async (url, options = {}) => {
      requests.push({ url, options });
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
  return { element, body, timers, intervals, requests, mapCreatedVisible, mapImage };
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
