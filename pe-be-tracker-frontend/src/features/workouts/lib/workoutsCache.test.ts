import { describe, expect, it } from "vitest";
import { updateWorkoutInCache, type WorkoutsCache } from "./workoutsCache";

describe("updateWorkoutInCache", () => {
  it.each([undefined, {}, { data: [{ id: 1 }] }, { pages: null }])(
    "returns a non-paginated entry untouched: %j",
    (entry) => {
      const cache = entry as unknown as WorkoutsCache | undefined;

      expect(updateWorkoutInCache(cache, 1, (workout) => workout)).toBe(cache);
    },
  );
});
