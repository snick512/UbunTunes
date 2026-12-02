"use strict";

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

function step(queue, direction = 1, automatic = false) {
  const target = queue.target(direction, automatic);
  if (target) queue.commit(target);
  return target?.id ?? null;
}

const Queue = globalThis.UbunTunesQueue;
const ids = Array.from({length: 230}, (_, index) => index + 1);
let queue = new Queue(ids.slice(0, 100), 1, {shuffle: true});
queue.setIds(ids);
const round = [1];
while (queue.canNext()) round.push(step(queue));
assert(round.length === 230 && new Set(round).size === 230, "Shuffle must cover the entire collection once, beyond visible pages");
assert(step(queue) === null, "Shuffle with repeat off must stop after one full round");

queue.repeat = "all";
for (let cycle = 0; cycle < 3; cycle++) {
  const previous = queue.current;
  const played = ids.map(() => step(queue));
  assert(played[0] !== previous, "A new shuffle round must avoid an immediate repeat");
  assert(new Set(played).size === ids.length, "Each repeated round must contain every song exactly once");
}

for (const random of [() => 0, () => .999999]) {
  const small = new Queue([1, 2, 3], 1, {shuffle: true, repeat: "all", random});
  step(small);
  step(small);
  for (let cycle = 0; cycle < 20; cycle++) {
    const previous = small.current;
    const played = [step(small), step(small), step(small)];
    assert(played[0] !== previous && new Set(played).size === 3, "Shuffle boundaries must remain correct for either random extreme");
  }
}

queue = new Queue([1, 2, 3, 4], 1, {shuffle: true});
const second = step(queue);
const third = step(queue);
assert(step(queue, -1) === second && step(queue, -1) === 1, "Previous must follow actual shuffle history");
assert(step(queue) === second && step(queue) === third, "Next must retrace shuffle history before choosing a fresh song");
assert(![1, second, third].includes(step(queue)), "History navigation must preserve round exclusions");
assert(step(queue) === null, "Retracing history must not open a new round when repeat is off");

queue = new Queue([1, 2, 3, 4], 1);
assert(step(queue) === 2, "Normal Next must follow collection order");
queue.shuffle = true;
const remaining = [step(queue), step(queue)];
assert(remaining.includes(3) && remaining.includes(4), "Enabling shuffle must preserve songs already played normally");
queue.shuffle = false;
queue.shuffle = true;
assert(step(queue) === null, "Toggling shuffle must retain exclusions");

queue = new Queue([1, 2, 3], 3);
assert(!queue.canNext() && step(queue) === null, "Normal playback must stop at the end with repeat off");
queue.repeat = "all";
assert(queue.canNext() && step(queue) === 1, "Repeat All must wrap the collection");
queue.repeat = "one";
const historyLength = queue.history.length;
assert(step(queue, 1, true) === 1, "Repeat One must replay the current song on automatic completion");
assert(queue.history.length === historyLength, "Repeat One must not fill navigation history with duplicates");
assert(step(queue) === 2, "Manual Next must still advance when Repeat One is selected");
queue.shuffle = true;
assert(step(queue, 1, true) === 2, "Repeat One must work when shuffle is enabled");

queue = new Queue([42, 42], 42, {shuffle: true, repeat: "all"});
assert(queue.ids.length === 1 && step(queue) === 42, "Single-song repeated shuffle must remain playable");
queue.repeat = "off";
assert(!queue.canNext() && step(queue) === null, "Single-song shuffle must stop with repeat off");

queue = new Queue([], 1);
assert(!queue.canNext() && step(queue) === null, "Empty collections must not loop");
queue = new Queue([2, 3], 1);
assert(step(queue) === 2, "A stale current identity must not prevent playing the remaining queue");

if (typeof print === "function") print("Remote playback checks passed");
else console.log("Remote playback checks passed");
