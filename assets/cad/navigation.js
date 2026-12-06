(function (root) {
  "use strict";

  const distance = (a, b) => Math.hypot(a.x - b.x, a.z - b.z);
  const worldPoint = (node) => ({ x: (node.z + 5426.232) / 2, z: (4641.842 - node.x) / 2 });
  const MAX_SNAP = 100;

  function arc(start, end, heading) {
    const dx = end.x - start.x, dz = end.z - start.z;
    const length = Math.hypot(dx, dz);
    if (!heading || length < 0.001) return { points: [start, end], heading: length ? [dx / length, dz / length] : heading };
    const nx = -heading[1], nz = heading[0];
    const cross = dx * nx + dz * nz;
    if (Math.abs(cross) < 0.001 || dx * heading[0] + dz * heading[1] <= 0) {
      return { points: [start, end], heading: [dx / length, dz / length] };
    }
    const radius = length * length / (2 * cross);
    const center = { x: start.x + nx * radius, z: start.z + nz * radius };
    const a = Math.atan2(start.z - center.z, start.x - center.x);
    const b = Math.atan2(end.z - center.z, end.x - center.x);
    let angle = b - a;
    if (radius > 0 && angle < 0) angle += 2 * Math.PI;
    if (radius < 0 && angle > 0) angle -= 2 * Math.PI;
    if (Math.abs(angle) > Math.PI) return { points: [start, end], heading: [dx / length, dz / length] };
    const count = Math.max(1, Math.ceil(Math.abs(radius * angle) / 10));
    const points = [start];
    for (let i = 1; i < count; i++) {
      const step = a + angle * i / count;
      points.push({ x: center.x + Math.abs(radius) * Math.cos(step), z: center.z + Math.abs(radius) * Math.sin(step) });
    }
    points.push(end);
    return { points, heading: [Math.cos(angle) * heading[0] - Math.sin(angle) * heading[1], Math.sin(angle) * heading[0] + Math.cos(angle) * heading[1]] };
  }

  function createGraph(data) {
    if (!data || data.map !== "summer" || !Array.isArray(data.roads?.nodes) || !Array.isArray(data.roads?.lanes)) {
      throw new Error("The summer road network is invalid.");
    }
    const nodes = new Map(), adjacency = new Map(), segments = [], lanes = new Map();
    for (const node of data.roads.nodes) {
      if (typeof node.id !== "string" || !Number.isFinite(node.x) || !Number.isFinite(node.z) || nodes.has(node.id)) throw new Error("The summer road network has invalid nodes.");
      nodes.set(node.id, worldPoint(node));
      adjacency.set(node.id, []);
    }
    function addEdge(from, to, points, snappable) {
      let length = 0;
      const distances = [0];
      for (let i = 1; i < points.length; i++) {
        length += distance(points[i - 1], points[i]);
        distances.push(length);
      }
      if (!length) return;
      const edge = { from, to, points, distances, length };
      adjacency.get(from).push(edge);
      if (snappable) segments.push(edge);
    }
    for (const lane of data.roads.lanes) {
      if (!Array.isArray(lane.nodes) || lane.nodes.some((id) => !nodes.has(id))) throw new Error("The summer road network has invalid lanes.");
      lanes.set(lane.id, lane);
      let heading = Array.isArray(lane.startDir) && lane.startDir.length === 2
        ? [lane.startDir[1], -lane.startDir[0]] : null;
      if (heading) {
        const magnitude = Math.hypot(...heading);
        heading = magnitude ? heading.map((value) => value / magnitude) : null;
      }
      for (let i = 1; i < lane.nodes.length; i++) {
        const a = lane.nodes[i - 1], b = lane.nodes[i];
        if (lane.corners?.includes(i - 1) || lane.straight || lane.smooth) heading = null;
        const geometry = arc(nodes.get(a), nodes.get(b), heading);
        heading = geometry.heading;
        addEdge(a, b, geometry.points, true);
        if (lane.twoWay) addEdge(b, a, [...geometry.points].reverse(), true);
      }
    }
    for (const link of data.roads.links || []) {
      const a = lanes.get(link.a), b = lanes.get(link.b);
      if (!a || !b) throw new Error("The summer road network has invalid lane links.");
      let closest = null;
      for (const from of a.nodes) for (const to of b.nodes) {
        const gap = distance(nodes.get(from), nodes.get(to));
        if (!closest || gap < closest.gap) closest = { from, to, gap };
      }
      if (closest && closest.gap <= 30) {
        const { from, to } = closest;
        addEdge(from, to, [nodes.get(from), nodes.get(to)], false);
        if (!link.oneWay) addEdge(to, from, [nodes.get(to), nodes.get(from)], false);
      }
    }
    if (!segments.length) throw new Error("The summer road network has no usable roads.");
    return { adjacency, segments };
  }

  function snap(graph, point) {
    let bestGap = Infinity;
    const candidates = [];
    for (const edge of graph.segments) for (let i = 1; i < edge.points.length; i++) {
      const a = edge.points[i - 1], b = edge.points[i];
      const dx = b.x - a.x, dz = b.z - a.z, squared = dx * dx + dz * dz;
      const t = squared ? Math.max(0, Math.min(1, ((point.x - a.x) * dx + (point.z - a.z) * dz) / squared)) : 0;
      const projected = { x: a.x + t * dx, z: a.z + t * dz };
      const gap = distance(point, projected);
      if (gap < bestGap) bestGap = gap;
      if (gap <= MAX_SNAP) candidates.push({ edge, point: projected, index: i, gap, along: edge.distances[i - 1] + t * Math.sqrt(squared) });
    }
    return candidates.filter((candidate) => candidate.gap <= bestGap + 0.1);
  }

  function route(graph, start, destination) {
    if (![start?.x, start?.z, destination?.x, destination?.z].every(Number.isFinite)) throw new Error("Unit or call position is unavailable.");
    const starts = snap(graph, start), destinations = snap(graph, destination);
    if (!starts.length || !destinations.length) throw new Error("Unit or call is too far from a mapped road for GPS.");
    const heap = [], best = new Map(), previous = new Map(), origins = new Map();
    function push(id, cost) {
      let i = heap.length;
      heap.push({ id, cost });
      while (i > 0) {
        const parent = Math.floor((i - 1) / 2);
        if (heap[parent].cost <= cost) break;
        heap[i] = heap[parent]; i = parent;
      }
      heap[i] = { id, cost };
    }
    function pop() {
      const first = heap[0], last = heap.pop();
      if (heap.length) {
        let i = 0;
        while (2 * i + 1 < heap.length) {
          let child = 2 * i + 1;
          if (child + 1 < heap.length && heap[child + 1].cost < heap[child].cost) child++;
          if (heap[child].cost >= last.cost) break;
          heap[i] = heap[child]; i = child;
        }
        heap[i] = last;
      }
      return first;
    }
    for (const from of starts) {
      const cost = from.edge.length - from.along + from.gap;
      if (cost < (best.get(from.edge.to) ?? Infinity)) {
        best.set(from.edge.to, cost);
        origins.set(from.edge.to, from);
        push(from.edge.to, cost);
      }
    }
    while (heap.length) {
      const { id, cost } = pop();
      if (cost !== best.get(id)) continue;
      for (const edge of graph.adjacency.get(id)) {
        const next = cost + edge.length;
        if (next < (best.get(edge.to) ?? Infinity)) {
          best.set(edge.to, next);
          previous.set(edge.to, edge);
          origins.set(edge.to, origins.get(id));
          push(edge.to, next);
        }
      }
    }
    let choice = null;
    for (const to of destinations) {
      const viaCost = (best.get(to.edge.from) ?? Infinity) + to.along + to.gap;
      if (Number.isFinite(viaCost) && (!choice || viaCost < choice.cost)) {
        choice = { from: origins.get(to.edge.from), to, cost: viaCost, direct: false };
      }
      for (const from of starts) {
        const cost = to.along - from.along + from.gap + to.gap;
        if (from.edge === to.edge && from.along <= to.along && (!choice || cost < choice.cost)) {
          choice = { from, to, cost, direct: true };
        }
      }
    }
    if (!choice) throw new Error("No connected street route is available for this call.");
    const { from, to } = choice;
    if (choice.direct) return { points: [from.point, ...from.edge.points.slice(from.index, to.index), to.point], startGap: from.gap, endGap: to.gap };
    const edges = [];
    for (let id = to.edge.from; id !== from.edge.to;) {
      const edge = previous.get(id);
      if (!edge) throw new Error("No connected street route is available for this call.");
      edges.push(edge); id = edge.from;
    }
    edges.reverse();
    return {
      points: [from.point, ...from.edge.points.slice(from.index), ...edges.flatMap((edge) => edge.points.slice(1)),
        ...to.edge.points.slice(1, to.index), to.point],
      startGap: from.gap, endGap: to.gap,
    };
  }

  const api = { createGraph, route };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.CadNavigation = api;
})(typeof window !== "undefined" ? window : globalThis);
