export type RepeatMode = "off" | "all" | "one";

export interface QueueItem {
  readonly queueId: string;
  readonly trackId: string;
}

/**
 * Immutable queue state shared by every client.
 *
 * `items` keeps insertion order. `order` maps play positions to item indices,
 * which lets shuffle be switched off without losing the natural queue order.
 */
export interface QueueState {
  readonly items: readonly QueueItem[];
  readonly order: readonly number[];
  readonly position: number;
  readonly shuffle: boolean;
  readonly repeat: RepeatMode;
}

export interface AdvanceOptions {
  /**
   * True when the current track ended naturally. With repeat "one", the
   * cursor stays on the current track so the player replays it.
   */
  readonly auto?: boolean;
}

export const EMPTY_QUEUE: QueueState = Object.freeze({
  items: [],
  order: [],
  position: 0,
  shuffle: false,
  repeat: "off",
});

export function createQueue(trackIds: readonly string[]): QueueState {
  const items = trackIds.map((trackId, index) => ({
    queueId: `queue-${index}-${trackId}`,
    trackId,
  }));

  return {
    items,
    order: items.map((_, index) => index),
    position: 0,
    shuffle: false,
    repeat: "off",
  };
}

export function getCurrentItem(state: QueueState): QueueItem | null {
  const itemIndex = state.order[state.position];
  if (itemIndex === undefined) {
    return null;
  }

  return state.items[itemIndex] ?? null;
}

function shuffled(indices: readonly number[], random: () => number): number[] {
  const result = [...indices];

  for (let index = result.length - 1; index > 0; index -= 1) {
    const candidate = Math.floor(random() * (index + 1));
    const swapIndex = Math.min(Math.max(candidate, 0), index);
    const current = result[index];
    const swap = result[swapIndex];

    if (current !== undefined && swap !== undefined && index !== swapIndex) {
      result[index] = swap;
      result[swapIndex] = current;
    }
  }

  return result;
}

export function toggleShuffle(state: QueueState, random: () => number = Math.random): QueueState {
  if (state.items.length === 0) {
    return { ...state, shuffle: !state.shuffle };
  }

  const currentItemIndex = state.order[state.position];
  if (currentItemIndex === undefined) {
    return state;
  }

  if (!state.shuffle) {
    const remaining = state.order.filter((itemIndex) => itemIndex !== currentItemIndex);
    return {
      ...state,
      shuffle: true,
      order: [currentItemIndex, ...shuffled(remaining, random)],
      position: 0,
    };
  }

  const naturalOrder = state.items.map((_, index) => index);
  const naturalPosition = naturalOrder.indexOf(currentItemIndex);
  return {
    ...state,
    shuffle: false,
    order: naturalOrder,
    position: naturalPosition >= 0 ? naturalPosition : 0,
  };
}

export function cycleRepeat(state: QueueState): QueueState {
  const nextMode: Record<RepeatMode, RepeatMode> = {
    off: "all",
    all: "one",
    one: "off",
  };

  return { ...state, repeat: nextMode[state.repeat] };
}

/**
 * Move the queue cursor forward.
 *
 * Manual skips ignore repeat "one"; only natural track endings repeat the
 * current track. When the cursor cannot move (end of queue, repeat "off"),
 * the original state is returned so the player can stop.
 */
export function advance(state: QueueState, options: AdvanceOptions = {}): QueueState {
  if (state.order.length === 0) {
    return state;
  }

  if (options.auto === true && state.repeat === "one") {
    return state;
  }

  if (state.position < state.order.length - 1) {
    return { ...state, position: state.position + 1 };
  }

  if (state.repeat === "all") {
    return { ...state, position: 0 };
  }

  return state;
}

/**
 * Move the queue cursor backward. Restarting the current track at position
 * zero is left to the player, which keeps this function purely cursor-based.
 */
export function retreat(state: QueueState): QueueState {
  if (state.order.length === 0) {
    return state;
  }

  if (state.position > 0) {
    return { ...state, position: state.position - 1 };
  }

  if (state.repeat === "all") {
    return { ...state, position: state.order.length - 1 };
  }

  return state;
}

export function getUpcoming(state: QueueState, limit = 10): QueueItem[] {
  if (limit <= 0 || state.order.length === 0) {
    return [];
  }

  const upcoming: QueueItem[] = [];
  let cursor = state.position;

  while (upcoming.length < limit) {
    cursor += 1;

    if (cursor >= state.order.length) {
      if (state.repeat !== "all" || state.order.length <= 1) {
        break;
      }
      cursor = 0;
    }

    if (cursor === state.position) {
      break;
    }

    const itemIndex = state.order[cursor];
    const item = itemIndex === undefined ? undefined : state.items[itemIndex];

    if (item === undefined) {
      break;
    }

    upcoming.push(item);
  }

  return upcoming;
}
