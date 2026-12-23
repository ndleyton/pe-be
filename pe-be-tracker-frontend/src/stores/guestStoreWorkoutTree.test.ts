import { describe, expect, it } from "vitest";
import {
  removeExerciseById,
  updateExerciseById,
} from "./guestStoreWorkoutTree";
import {
  makeGuestExercise,
  makeGuestWorkout,
} from "@/test/fixtures";

describe("guestStoreWorkoutTree", () => {
  it("updates an exercise while preserving untouched references", () => {
    const touchedExercise = makeGuestExercise({
      id: "exercise-1",
      notes: "before",
    });
    const untouchedExercise = makeGuestExercise({
      id: "exercise-2",
      notes: "untouched",
    });
    const firstWorkout = makeGuestWorkout({
      id: "workout-1",
      exercises: [touchedExercise, untouchedExercise],
    });
    const secondWorkout = makeGuestWorkout({
      id: "workout-2",
      exercises: [makeGuestExercise({ id: "exercise-3" })],
    });
    const workouts = [firstWorkout, secondWorkout];

    const next = updateExerciseById(workouts, "exercise-1", (exercise) => ({
      ...exercise,
      notes: "after",
    }));

    expect(next).not.toBe(workouts);
    expect(next[0]).not.toBe(firstWorkout);
    expect(next[1]).toBe(secondWorkout);
    expect(next[0].exercises[0]).not.toBe(touchedExercise);
    expect(next[0].exercises[1]).toBe(untouchedExercise);
    expect(next[0].exercises[0].notes).toBe("after");
  });

  it("removes an exercise without rewriting unrelated branches", () => {
    const sibling = makeGuestExercise({ id: "exercise-2" });
    const workout = makeGuestWorkout({
      id: "workout-1",
      exercises: [makeGuestExercise({ id: "exercise-1" }), sibling],
    });
    const otherWorkout = makeGuestWorkout({ id: "workout-2" });

    const next = removeExerciseById([workout, otherWorkout], "exercise-1");

    expect(next[0].exercises).toEqual([sibling]);
    expect(next[0].exercises[0]).toBe(sibling);
    expect(next[1]).toBe(otherWorkout);
  });
});
