import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const source = readFileSync(new URL("../src/market_pulse/web/static/watchlist.js", import.meta.url), "utf8");
const context = { document: { getElementById: () => null }, window: {} };
vm.createContext(context);
const order = vm.runInContext(source + "\npulseWatchlistOrder;", context);
const plain = value => JSON.parse(JSON.stringify(value));

test("saved order controls personalised list; ALL keeps roster order", () => {
  const items = ["A", "B", "C", "D"].map(symbol => ({symbol}));
  assert.deepEqual(plain(order.members(items, {symbols:["D","B","MISSING","A","B"]})).map(i=>i.symbol), ["D","B","A"]);
  assert.equal(order.members(items, null), items);
});
test("move across multiple rows in both directions", () => {
  const original = ["A","B","C","D"];
  assert.deepEqual(plain(order.move(original,"D","A")), ["D","A","B","C"]);
  assert.deepEqual(plain(order.move(original,"A","D",true)), ["B","C","D","A"]);
  assert.deepEqual(plain(order.move(original,"B","C",true)), ["A","C","B","D"]);
  assert.deepEqual(original, ["A","B","C","D"]);
});
test("self and unknown moves are harmless", () => {
  const original = ["A","B"];
  assert.equal(order.move(original,"A","A"), original);
  assert.equal(order.move(original,"C","A"), original);
  assert.equal(order.move(original,"A","C"), original);
});
test("bulk pin appends in selection order without duplicates or disturbing existing order", () => {
  const original = ["C","A"];
  assert.deepEqual(plain(order.add(original,["B","C","D","B"])), ["C","A","B","D"]);
  assert.deepEqual(original, ["C","A"]);
});
