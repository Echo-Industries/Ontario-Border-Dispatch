const test = require("node:test");
const assert = require("node:assert/strict");
const navigation = require("../assets/cad/navigation.js");

function node(id, x, z) {
  return { id, x: 4641.842 - 2 * z, z: 2 * x - 5426.232 };
}
function graph(nodes, lanes) {
  return navigation.createGraph({ map: "summer", roads: { nodes, lanes, links: [] } });
}

test("route follows connected directed streets instead of drawing a straight line", () => {
  const roads = graph([node("a", 0, 0), node("b", 200, 0), node("c", 200, 200)], [
    { id: "one", nodes: ["a", "b", "c"], corners: [1] },
  ]);
  const route = navigation.route(roads, { x: 10, z: 0 }, { x: 200, z: 190 });
  assert.deepEqual(route.points.map((p) => [Math.round(p.x), Math.round(p.z)]), [[10, 0], [200, 0], [200, 190]]);
  assert.throws(() => navigation.route(roads, { x: 200, z: 190 }, { x: 10, z: 0 }), /No connected street route/);
});

test("two-way streets route in both directions, including between points on the same segment", () => {
  const roads = graph([node("a", 0, 0), node("b", 200, 0)], [{ id: "two", nodes: ["a", "b"], twoWay: true }]);
  const route = navigation.route(roads, { x: 180, z: 0 }, { x: 20, z: 0 });
  assert.deepEqual(route.points.map((p) => [Math.round(p.x), Math.round(p.z)]), [[180, 0], [20, 0]]);
});

test("road geometry follows a curved lane's initial direction", () => {
  const roads = graph([node("a", 0, 0), node("b", 200, 200)], [
    { id: "curve", nodes: ["a", "b"], startDir: [0, 1] },
  ]);
  const route = navigation.route(roads, { x: 0, z: 0 }, { x: 200, z: 200 });
  assert.ok(route.points.length > 3);
  assert.ok(route.points.some((point) => point.x - point.z > 20));
});

test("unmapped and disconnected destinations fail explicitly", () => {
  const roads = graph([node("a", 0, 0), node("b", 50, 0), node("c", 300, 0), node("d", 350, 0)], [
    { id: "one", nodes: ["a", "b"] }, { id: "two", nodes: ["c", "d"] },
  ]);
  assert.throws(() => navigation.route(roads, { x: 10, z: 0 }, { x: 300, z: 0 }), /No connected street route/);
  assert.throws(() => navigation.route(roads, { x: 10, z: 0 }, { x: 900, z: 900 }), /too far from a mapped road/);
});

test("bundled road data routes without sending positions to an external service", () => {
  const data = require("../assets/cad/roads-summer.json");
  const roads = navigation.createGraph(data);
  const start = roads.segments[0].points[0];
  const end = roads.segments[1100].points[0];
  const route = navigation.route(roads, start, end);
  assert.ok(route.points.length > 2);
  assert.ok(route.startGap < 0.01 && route.endGap < 0.01);
  assert.equal(data.attribution.by, "ER:LC Tools");
});
