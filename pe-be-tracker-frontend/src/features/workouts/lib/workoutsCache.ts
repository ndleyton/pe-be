import type { InfiniteData } from "@tanstack/react-query";
import type { PaginatedWorkouts, Workout } from "../types";

export type WorkoutsCache = InfiniteData<PaginatedWorkouts, number | undefined>;

export const updateWorkoutInCache = (
  cache: WorkoutsCache | undefined,
  workoutId: Workout["id"],
  update: (workout: Workout) => Workout,
): WorkoutsCache | undefined =>
  cache && {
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
  };

export const getCachedWorkouts = (
  cache: InfiniteData<PaginatedWorkouts> | undefined,
): Workout[] =>
  cache?.pages?.flatMap((page) =>
    Array.isArray(page?.data) ? page.data : [],
  ) ?? [];

export const getActiveWorkout = (workouts: Workout[]): Workout | null =>
  workouts.reduce<Workout | null>((activeWorkout, workout) => {
    if (workout.end_time) {
      return activeWorkout;
    }

    if (!activeWorkout) {
      return workout;
    }

    return new Date(workout.start_time).getTime()
      > new Date(activeWorkout.start_time).getTime()
      ? workout
      : activeWorkout;
  }, null);
