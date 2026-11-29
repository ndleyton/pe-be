import type { InfiniteData } from "@tanstack/react-query";
import type { PaginatedWorkouts, Workout } from "../types";

export type WorkoutsCache = InfiniteData<PaginatedWorkouts, number | undefined>;

export const updateWorkoutInCache = (
  cache: WorkoutsCache | undefined,
  workoutId: Workout["id"],
  update: (workout: Workout) => Workout,
): WorkoutsCache | undefined =>
  Array.isArray(cache?.pages)
    ? {
        ...cache,
        pages: cache.pages.map((page) =>
          Array.isArray(page?.data)
            ? {
                ...page,
                data: page.data.map((workout) =>
                  String(workout.id) === String(workoutId)
                    ? update(workout)
                    : workout,
                ),
              }
            : page,
        ),
      }
    : cache;
