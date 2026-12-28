import { describe, expect, it } from "vitest";

import {
  EMPTY_QUEUE,
  advance,
  createQueue,
  cycleRepeat,
  getCurrentItem,
  getUpcoming,
  retreat,
  toggleShuffle,
} from "./queue";

const tracks = ["t1", "t2", "t3", "t4", "t5"];

function trackIds() {
  return createQueue(tracks);
}

describe("queue creation", () => {
  it("creates a natural-order queue", () => {
    const state = trackIds();

    expect(state.items.map((item) => item.trackId)).toEqual(tracks);
    expect(state.order).toEqual([0, 1, 2, 3, 4]);
    expect(getCurrentItem(state)?.trackId).toBe("t1");
    expect(state.shuffle).toBe(false);
    expect(state.repeat).toBe("off");
  });

  it("returns null for the current item of an empty queue", () => {
    expect(getCurrentItem(EMPTY_QUEUE)).toBeNull();
    expect(getCurrentItem(createQueue([]))).toBeNull();
  });
});

describe("advancing and retreating", () => {
  it("moves forward and backward without mutating the original state", () => {
    const state = trackIds();
    const next = advance(state);

    expect(state.position).toBe(0);
    expect(next.position).toBe(1);
    expect(getCurrentItem(next)?.trackId).toBe("t2");
    expect(retreat(next).position).toBe(0);
  });

  it("stops at the end when repeat is off", () => {
    let state = trackIds();
    for (let index = 0; index < 4; index += 1) {
      state = advance(state);
    }

    expect(getCurrentItem(state)?.trackId).toBe("t5");
    expect(advance(state)).toBe(state);
  });

  it("wraps around when repeat is all", () => {
    let state = cycleRepeat(trackIds());
    for (let index = 0; index < 4; index += 1) {
      state = advance(state);
    }

    const wrapped = advance(state);
    expect(wrapped.position).toBe(0);
    expect(retreat(wrapped).position).toBe(4);
  });

  it("replays the current track on natural end when repeat is one", () => {
    let state = cycleRepeat(cycleRepeat(trackIds()));
    state = advance(state, { auto: true });

    expect(state.repeat).toBe("one");
    expect(getCurrentItem(state)?.trackId).toBe("t1");
  });

  it("still allows manual skips when repeat is one", () => {
    const state = cycleRepeat(cycleRepeat(trackIds()));

    expect(getCurrentItem(advance(state))?.trackId).toBe("t2");
  });

  it("cycles repeat modes off → all → one → off", () => {
    const state = trackIds();

    expect(cycleRepeat(state).repeat).toBe("all");
    expect(cycleRepeat(cycleRepeat(state)).repeat).toBe("one");
    expect(cycleRepeat(cycleRepeat(cycleRepeat(state))).repeat).toBe("off");
  });
});

describe("shuffle", () => {
  it("keeps the current track first and visits every item exactly once", () => {
    const state = advance(advance(trackIds()));
    const shuffledState = toggleShuffle(state, () => 0);

    expect(shuffledState.shuffle).toBe(true);
    expect(shuffledState.position).toBe(0);
    expect(getCurrentItem(shuffledState)?.trackId).toBe("t3");
    expect([...shuffledState.order].sort((a, b) => a - b)).toEqual([0, 1, 2, 3, 4]);
    expect(shuffledState.order).toHaveLength(state.items.length);
  });

  it("actually changes play order for a deterministic non-trivial random source", () => {
    const randomValues = [0.1, 0.7, 0.3, 0.9];
    let call = 0;
    const random = () => randomValues[call++ % randomValues.length] ?? 0;

    const shuffledState = toggleShuffle(trackIds(), random);

    expect(shuffledState.order).not.toEqual([0, 1, 2, 3, 4]);
    expect(shuffledState.order[0]).toBe(0);
  });

  it("restores natural order and the current position when shuffle is switched off", () => {
    let state = toggleShuffle(trackIds(), () => 0.25);
    state = advance(state);
    const currentTrack = getCurrentItem(state)?.trackId;
    const restored = toggleShuffle(state);

    expect(restored.shuffle).toBe(false);
    expect(restored.order).toEqual([0, 1, 2, 3, 4]);
    expect(getCurrentItem(restored)?.trackId).toBe(currentTrack);
  });
});

describe("getUpcoming", () => {
  it("returns items after the cursor", () => {
    const state = advance(trackIds());

    expect(getUpcoming(state, 2).map((item) => item.trackId)).toEqual(["t3", "t4"]);
  });

  it("wraps around only when repeat is all", () => {
    let state = trackIds();
    for (let index = 0; index < 4; index += 1) {
      state = advance(state);
    }

    expect(getUpcoming(state)).toEqual([]);
    expect(getUpcoming(cycleRepeat(state), 3).map((item) => item.trackId)).toEqual(["t1", "t2", "t3"]);
  });

  it("never returns more than the queue contains", () => {
    const state = cycleRepeat(advance(advance(trackIds())));

    expect(getUpcoming(state, 50)).toHaveLength(4);
  });

  it("returns an empty list for empty input or non-positive limits", () => {
    expect(getUpcoming(EMPTY_QUEUE)).toEqual([]);
    expect(getUpcoming(trackIds(), 0)).toEqual([]);
  });
});
