import assert from "node:assert/strict";
import { test } from "node:test";

import { planStorage } from "../web/storage.js";

function memory() {
  const values = new Map();
  return { getItem: (key) => values.get(key), setItem: (key, value) => values.set(key, value),
    removeItem: (key) => values.delete(key) };
}

test("explicit saves, removal, and signed-in namespaces do not share records", () => {
  const data = memory();
  const guest = planStorage(data, null);
  const a = planStorage(data, "a");
  const b = planStorage(data, "b");
  assert.equal(guest.load(), null);
  assert.equal(a.load(), null);
  const plan = { schedule: { blocks: [] } };
  guest.save({ goals: ["guest"] }, plan);
  a.save({ goals: ["a"] }, plan);
  assert.equal(b.load(), null);
  assert.deepEqual(guest.load().profile.goals, ["guest"]);
  assert.deepEqual(a.load().profile.goals, ["a"]);
  a.clear();
  assert.equal(a.load(), null);
  assert.notEqual(guest.load(), null);
});

test("corrupted local storage is ignored", () => {
  assert.equal(planStorage({ getItem: () => "{" }).load(), null);
});


test("completion is backward compatible and belongs only to scheduled goals", () => {
  const data = memory();
  const plan = { schedule: { blocks: [{ ref: "g1" }, { ref: "c1" }] } };
  data.setItem("cheap-dopamine:v1:guest", JSON.stringify({ profile: {}, plan }));
  const guest = planStorage(data, null);
  assert.deepEqual(guest.load().completed, []);
  guest.save({}, plan, ["g1", "g1", "g2", "c1"]);
  assert.deepEqual(guest.load().completed, ["g1"]);
  assert.equal(planStorage(data, "different-user").load(), null);
});
