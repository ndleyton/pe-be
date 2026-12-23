import { describe, it, expect, beforeEach, vi } from "vitest";
import { renderHook, act } from "@/test/testUtils";
import {
  addGuestExercise,
  addGuestSet,
  addGuestWorkout,
  makeRoutine,
  makeSyncResult,
} from "@/test/fixtures";
import { useGuestStore, flushGuestPersist } from "./useGuestStore";
import {
  showSyncDeletedWorkoutsToast,
  syncGuestDataToServer,
} from "@/utils/syncGuestData";
import type { SyncResult } from "@/utils/syncGuestData";

const mocks = vi.hoisted(() => ({
  authState: {
    user: null as null | { id: number; email: string },
  },
  setItem: vi.fn().mockResolvedValue(undefined),
  getItem: vi.fn().mockResolvedValue(null),
}));

// Mock IndexedDB storage
vi.mock("./indexedDBStorage", () => ({
  createIndexedDBStorage: () => ({
    getItem: (name: string) => mocks.getItem(name),
    setItem: (name: string, value: string) => mocks.setItem(name, value),
    removeItem: vi.fn().mockResolvedValue(undefined),
  }),
}));

// Mock sync utilities
// Keep the real cleanup helpers; stub only the network call and toasts.
vi.mock("@/utils/syncGuestData", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/utils/syncGuestData")>()),
  syncGuestDataToServer: vi.fn(),
  showSyncSuccessToast: vi.fn(),
  showSyncErrorToast: vi.fn(),
  showSyncDeletedWorkoutsToast: vi.fn(),
}));

// Mock auth store
vi.mock("./useAuthStore", () => ({
  useAuthStore: {
    getState: () => mocks.authState,
  },
}));

describe("useGuestStore", () => {
  const mockSyncGuestDataToServer = vi.mocked(syncGuestDataToServer);

  beforeEach(async () => {
    vi.clearAllMocks();
    mocks.getItem.mockResolvedValue(null);
    mocks.authState.user = null;
    // Reset store state between tests
    if (useGuestStore.persist && useGuestStore.persist.clearStorage) {
      await useGuestStore.persist.clearStorage();
    }
    // Also manually reset the store to initial state
    useGuestStore.getState().clear();
  });

  it("flushGuestPersist waits until the latest guest write reaches storage", async () => {
    let finishWrite: () => void = () => {};
    mocks.setItem.mockImplementationOnce(
      () => new Promise<void>((resolve) => { finishWrite = resolve; }),
    );
    const flushed = vi.fn();

    const { result } = renderHook(() => useGuestStore());
    act(() => {
      addGuestWorkout(result.current);
    });
    flushGuestPersist().then(flushed);

    await Promise.resolve();
    expect(flushed).not.toHaveBeenCalled();

    finishWrite();
    await flushGuestPersist();
    expect(flushed).toHaveBeenCalledTimes(1);
  });

  it("initializes with default data", () => {
    const { result } = renderHook(() => useGuestStore());
    const state = result.current;

    expect(state.workouts).toEqual([]);
    expect(state.exerciseTypes).toHaveLength(22); // Updated default exercise types
    expect(state.workoutTypes).toHaveLength(4); // Default workout types
    expect(state.hasAttemptedSync).toBe(false);
  });

  it("migrates v3 persisted snapshots to include routines", () => {
    const persistOptions = useGuestStore.persist.getOptions();
    const migrate = persistOptions.migrate;

    expect(persistOptions.version).toBe(6);
    expect(migrate).toBeDefined();

    const migrated = migrate!(
      {
        workouts: [],
        exerciseTypes: [],
        workoutTypes: [],
        hasAttemptedSync: true,
      },
      3,
    ) as ReturnType<typeof useGuestStore.getState>;

    expect(migrated.routines).toEqual([]);
    expect(migrated.syncClaimedWorkoutIds).toEqual([]);
    expect(migrated.hasAttemptedSync).toBe(true);
  });

  it("preserves v5 workouts and drops deletion markers without an account", async () => {
    const workoutId = addGuestWorkout(useGuestStore.getState(), {});
    const { workouts, exerciseTypes, workoutTypes, routines } = useGuestStore.getState();
    useGuestStore.getState().clear();
    mocks.getItem.mockResolvedValue(JSON.stringify({
      version: 5,
      state: { workouts, exerciseTypes, workoutTypes, routines, syncBlockedWorkoutIds: [workoutId] },
    }));

    await useGuestStore.persist.rehydrate();

    expect(useGuestStore.getState().workouts).toEqual(workouts);
    expect(useGuestStore.getState().syncClaimedWorkoutIds).toEqual([]);
  });

  it("adds a workout", () => {
    const { result } = renderHook(() => useGuestStore());

    act(() => {
      const workoutId = addGuestWorkout(result.current, {
        name: "Test Workout",
        notes: "Test notes",
      });

      expect(workoutId).toBeDefined();
      expect(typeof workoutId).toBe("string");
    });

    const state = result.current;
    expect(state.workouts).toHaveLength(1);
    expect(state.workouts[0].name).toBe("Test Workout");
    expect(state.workouts[0].notes).toBe("Test notes");
    expect(state.workouts[0].exercises).toEqual([]);
  });

  it("updates a workout", () => {
    const { result } = renderHook(() => useGuestStore());
    let workoutId!: string;

    act(() => {
      workoutId = addGuestWorkout(result.current, {
        name: "Original Name",
        notes: "Original notes",
      });
    });

    act(() => {
      result.current.updateWorkout(workoutId, {
        name: "Updated Name",
        end_time: "2024-01-01T11:00:00Z",
      });
    });

    const state = result.current;
    const workout = state.workouts.find((w) => w.id === workoutId);
    expect(workout).toBeDefined();
    expect(workout!.name).toBe("Updated Name");
    expect(workout!.end_time).toBe("2024-01-01T11:00:00Z");
    expect(workout!.notes).toBe("Original notes"); // Should remain unchanged
  });

  it("deletes a workout", () => {
    const { result } = renderHook(() => useGuestStore());
    let workoutId!: string;

    act(() => {
      workoutId = addGuestWorkout(result.current);
    });

    expect(result.current.workouts).toHaveLength(1);

    act(() => {
      result.current.deleteWorkout(workoutId);
    });

    expect(result.current.workouts).toHaveLength(0);
  });

  it("adds an exercise to a workout", () => {
    const { result } = renderHook(() => useGuestStore());
    let workoutId!: string;

    act(() => {
      workoutId = addGuestWorkout(result.current);
    });

    act(() => {
      addGuestExercise(result.current, workoutId, {
        notes: "Exercise notes",
      });
    });

    const state = result.current;
    const workout = state.workouts.find((w) => w.id === workoutId);
    expect(workout).toBeDefined();
    expect(workout!.exercises).toHaveLength(1);
    expect(workout!.exercises[0].notes).toBe("Exercise notes");
    expect(workout!.exercises[0].exercise_sets).toEqual([]);
  });

  it("adds exercise sets to an exercise", () => {
    const { result } = renderHook(() => useGuestStore());
    let workoutId!: string;
    let exerciseId!: string;

    act(() => {
      workoutId = addGuestWorkout(result.current);
      exerciseId = addGuestExercise(result.current, workoutId);
    });

    act(() => {
      addGuestSet(result.current, exerciseId);
    });

    const state = result.current;
    const workout = state.workouts.find((w) => w.id === workoutId);
    const exercise = workout!.exercises.find((e) => e.id === exerciseId);
    expect(exercise!.exercise_sets).toHaveLength(1);
    expect(exercise!.exercise_sets[0].reps).toBe(10);
    expect(exercise!.exercise_sets[0].intensity).toBe(50);
    expect(exercise!.exercise_sets[0].done).toBe(false);
  });

  it("preserves untouched workout and exercise references when updating an exercise", () => {
    const { result } = renderHook(() => useGuestStore());
    let firstWorkoutId!: string;
    let secondWorkoutId!: string;
    let touchedExerciseId!: string;
    let untouchedExerciseId!: string;

    act(() => {
      firstWorkoutId = addGuestWorkout(result.current, {
        name: "Workout A",
      });

      secondWorkoutId = addGuestWorkout(result.current, {
        name: "Workout B",
        start_time: "2024-01-01T11:00:00Z",
      });

      touchedExerciseId = addGuestExercise(result.current, firstWorkoutId, {
        notes: "Touched",
      });

      untouchedExerciseId = addGuestExercise(result.current, firstWorkoutId, {
        notes: "Untouched",
        timestamp: "2024-01-01T10:05:00Z",
      });

      addGuestExercise(result.current, secondWorkoutId, {
        notes: "Other workout",
        timestamp: "2024-01-01T11:00:00Z",
      });
    });

    const firstWorkoutBefore = result.current.getWorkout(firstWorkoutId)!;
    const secondWorkoutBefore = result.current.getWorkout(secondWorkoutId)!;
    const touchedExerciseBefore = firstWorkoutBefore.exercises.find(
      (exercise) => exercise.id === touchedExerciseId,
    )!;
    const untouchedExerciseBefore = firstWorkoutBefore.exercises.find(
      (exercise) => exercise.id === untouchedExerciseId,
    )!;

    act(() => {
      result.current.updateExercise(touchedExerciseId, {
        notes: "Updated notes",
      });
    });

    const firstWorkoutAfter = result.current.getWorkout(firstWorkoutId)!;
    const secondWorkoutAfter = result.current.getWorkout(secondWorkoutId)!;
    const touchedExerciseAfter = firstWorkoutAfter.exercises.find(
      (exercise) => exercise.id === touchedExerciseId,
    )!;
    const untouchedExerciseAfter = firstWorkoutAfter.exercises.find(
      (exercise) => exercise.id === untouchedExerciseId,
    )!;

    expect(firstWorkoutAfter).not.toBe(firstWorkoutBefore);
    expect(secondWorkoutAfter).toBe(secondWorkoutBefore);
    expect(touchedExerciseAfter).not.toBe(touchedExerciseBefore);
    expect(untouchedExerciseAfter).toBe(untouchedExerciseBefore);
    expect(touchedExerciseAfter.notes).toBe("Updated notes");
  });

  it("creates exercises from a server routine", () => {
    const { result } = renderHook(() => useGuestStore());
    let workoutId!: string;

    act(() => {
      workoutId = addGuestWorkout(result.current);
    });

    const routine = makeRoutine({
      exercise_templates: [
        {
          id: 11,
          exercise_type_id: 7,
          created_at: "2024-01-01T10:00:00Z",
          updated_at: "2024-01-01T10:00:00Z",
          exercise_type: {
            id: 7,
            name: "Bench Press",
            description: "Chest press",
            default_intensity_unit: 2,
            times_used: 0,
            images: ["https://cdn.example.com/bench-press-1.webp"],
          },
          set_templates: [
            {
              id: 21,
              reps: 12,
              intensity: 60,
              intensity_unit_id: 2,
              created_at: "2024-01-01T10:00:00Z",
              updated_at: "2024-01-01T10:00:00Z",
              intensity_unit: {
                id: 2,
                name: "Kilograms",
                abbreviation: "kg",
              },
            },
          ],
        },
      ],
    });

    act(() => {
      result.current.createExercisesFromRoutine(routine, workoutId);
    });

    const state = result.current;
    const workout = state.workouts.find((w) => w.id === workoutId)!;
    expect(workout.exercises).toHaveLength(1);
    expect(workout.exercises[0].notes).toBeNull();
    expect(workout.exercises[0].exercise_type.name).toBe("Bench Press");
    expect(workout.exercises[0].exercise_type.images).toEqual([
      "https://cdn.example.com/bench-press-1.webp",
    ]);
    expect(workout.exercises[0].exercise_sets).toHaveLength(1);
    expect(workout.exercises[0].exercise_sets[0].reps).toBe(12);
    expect(workout.exercises[0].exercise_sets[0].done).toBe(false);
  });

  it("finds a workout by id", () => {
    const { result } = renderHook(() => useGuestStore());
    let workoutId!: string;

    act(() => {
      workoutId = addGuestWorkout(result.current);
    });

    expect(result.current.getWorkout(workoutId)?.name).toBe("Test Workout");
  });

  it("does not reuse a soft-deleted set's position for a new set", () => {
    const { result } = renderHook(() => useGuestStore());
    let exerciseId!: string;

    act(() => {
      const workoutId = addGuestWorkout(result.current);
      exerciseId = addGuestExercise(result.current, workoutId);
      addGuestSet(result.current, exerciseId);
      addGuestSet(result.current, exerciseId);
      // Older versions persisted soft-deleted sets.
      const [firstSet, secondSet] =
        useGuestStore.getState().workouts[0].exercises[0].exercise_sets;
      result.current.updateExercise(exerciseId, {
        exercise_sets: [
          firstSet,
          { ...secondSet, deleted_at: "2024-01-01T10:00:00Z" },
        ],
      });
      addGuestSet(result.current, exerciseId);
    });

    const positions = result.current.workouts[0].exercises[0]
      .exercise_sets.map((set) => set.position);
    expect(positions).toEqual([0, 1, 2]);
  });

  it("ensures clear() produces identical state to fresh initialization", () => {
    const { result: freshResult } = renderHook(() => useGuestStore());
    const { result: clearResult } = renderHook(() => useGuestStore());

    // Get fresh state
    const freshState = {
      workouts: freshResult.current.workouts,
      exerciseTypes: freshResult.current.exerciseTypes,
      workoutTypes: freshResult.current.workoutTypes,
      hasAttemptedSync: freshResult.current.hasAttemptedSync,
    };

    // Add some data to the clear test store
    act(() => {
      addGuestWorkout(clearResult.current);
    });

    // Verify data was added
    expect(clearResult.current.workouts).toHaveLength(1);

    // Clear the store
    act(() => {
      clearResult.current.clear();
    });

    // Get cleared state
    const clearedState = {
      workouts: clearResult.current.workouts,
      exerciseTypes: clearResult.current.exerciseTypes,
      workoutTypes: clearResult.current.workoutTypes,
      hasAttemptedSync: clearResult.current.hasAttemptedSync,
    };

    // Compare structures (excluding specific IDs since they're random)
    expect(clearedState.workouts).toEqual(freshState.workouts);
    expect(clearedState.hasAttemptedSync).toEqual(freshState.hasAttemptedSync);

    // Compare exercise types (same count and names)
    expect(clearedState.exerciseTypes).toHaveLength(
      freshState.exerciseTypes.length,
    );
    expect(clearedState.exerciseTypes.map((e) => e.name)).toEqual(
      freshState.exerciseTypes.map((e) => e.name),
    );

    // Compare workout types (same count and names)
    expect(clearedState.workoutTypes).toHaveLength(
      freshState.workoutTypes.length,
    );
    expect(clearedState.workoutTypes.map((w) => w.name)).toEqual(
      freshState.workoutTypes.map((w) => w.name),
    );
  });

  it("clears all data", () => {
    const { result } = renderHook(() => useGuestStore());

    act(() => {
      addGuestWorkout(result.current);
    });

    expect(result.current.workouts).toHaveLength(1);

    act(() => {
      result.current.clear();
    });

    const state = result.current;
    expect(state.workouts).toEqual([]);
    expect(state.hasAttemptedSync).toBe(false);
    // Should still have default exercise types and workout types
    expect(state.exerciseTypes.length).toBeGreaterThan(0);
    expect(state.workoutTypes.length).toBeGreaterThan(0);
  });

  it("awaits the shared in-flight sync promise for concurrent callers", async () => {
    let resolveSync: ((value: SyncResult) => void) | undefined;

    mocks.authState.user = {
      id: 1,
      email: "user@example.com",
    };

    const { result } = renderHook(() => useGuestStore());

    act(() => {
      addGuestWorkout(result.current, {
        name: "Pending Sync Workout",
      });
    });

    mockSyncGuestDataToServer.mockImplementationOnce(
      () =>
        new Promise<SyncResult>((resolve) => {
          resolveSync = resolve;
        }),
    );

    const firstSyncPromise = result.current.syncWithServer();
    const secondSyncPromise = result.current.syncWithServer();

    expect(mockSyncGuestDataToServer).toHaveBeenCalledTimes(1);

    let secondResolved = false;
    void secondSyncPromise.then(() => {
      secondResolved = true;
    });

    await Promise.resolve();
    expect(secondResolved).toBe(false);

    const syncResult = makeSyncResult({ syncedWorkouts: 1 });
    resolveSync?.(syncResult);

    await expect(firstSyncPromise).resolves.toEqual(syncResult);
    await expect(secondSyncPromise).resolves.toEqual(syncResult);
  });

  describe("targeted cleanup after sync", () => {
    const deferSync = () => {
      let resolve: (value: SyncResult) => void = () => {};
      mockSyncGuestDataToServer.mockImplementationOnce(
        () =>
          new Promise<SyncResult>((r) => {
            resolve = r;
          }),
      );
      return (value: SyncResult) => resolve(value);
    };

    const addWorkoutWithSet = (name: string) => {
      const store = useGuestStore.getState();
      const workoutId = addGuestWorkout(store, { name });
      const exerciseId = addGuestExercise(useGuestStore.getState(), workoutId);
      addGuestSet(useGuestStore.getState(), exerciseId, {
        reps: 10,
      });
      return { workoutId, exerciseId };
    };

    beforeEach(() => {
      mocks.authState.user = { id: 1, email: "user@example.com" };
    });

    const syncEditingMidFlight = async (importedIds: (ids: string[]) => string[]) => {
      const unchanged = addWorkoutWithSet("Unchanged");
      const edited = addWorkoutWithSet("Edited");
      const resolveSync = deferSync();

      const syncPromise = useGuestStore.getState().syncWithServer();
      const editedSets = useGuestStore
        .getState()
        .getWorkout(edited.workoutId)!.exercises[0].exercise_sets;
      useGuestStore.getState().updateExercise(edited.exerciseId, {
        exercise_sets: editedSets.map((set) => ({ ...set, reps: 12 })),
      });

      // The dispatched payload is the pre-edit snapshot.
      const sent = mockSyncGuestDataToServer.mock.calls[0][0].workouts;
      expect(
        sent.find((w) => w.id === edited.workoutId)?.exercises[0]
          .exercise_sets[0].reps,
      ).toBe(10);

      const ids = [unchanged.workoutId, edited.workoutId];
      const workoutIdMap = { [ids[0]]: 101, [ids[1]]: 102 };
      resolveSync(
        makeSyncResult({
          syncedWorkouts: 2,
          workoutIdMap,
          importedWorkoutIds: importedIds(ids),
        }),
      );
      await syncPromise;
      return { unchanged, edited, workoutIdMap };
    };

    const editedReps = () =>
      useGuestStore.getState().workouts[0].exercises[0].exercise_sets[0].reps;

    it("keeps a workout edited during sync and removes the unchanged imported one", async () => {
      const { edited } = await syncEditingMidFlight((ids) => ids);

      expect(useGuestStore.getState().workouts.map((w) => w.id)).toEqual([
        edited.workoutId,
      ]);
      expect(editedReps()).toBe(12);
    });

    it("keeps everything on a mapping-only replay", async () => {
      const { unchanged, edited } = await syncEditingMidFlight(() => []);

      expect(useGuestStore.getState().workouts.map((w) => w.id)).toEqual([
        unchanged.workoutId,
        edited.workoutId,
      ]);
      expect(
        useGuestStore.getState().workouts[1].exercises[0].exercise_sets[0].reps,
      ).toBe(12);
    });

    it("keeps an edited workout local and never imports it into any account again", async () => {
      const { edited } = await syncEditingMidFlight((ids) => ids);
      expect(useGuestStore.getState().syncClaimedWorkoutIds).toEqual([
        edited.workoutId,
      ]);

      // Neither the same account nor another one signing in later resends it.
      for (const user of [
        { id: 1, email: "user@example.com" },
        { id: 2, email: "other@example.com" },
      ]) {
        mocks.authState.user = user;
        useGuestStore.setState({ hasAttemptedSync: false });
        await useGuestStore.getState().syncWithServer();
      }

      expect(mockSyncGuestDataToServer).toHaveBeenCalledTimes(1);
      expect(useGuestStore.getState().workouts.map((w) => w.id)).toEqual([
        edited.workoutId,
      ]);
      expect(editedReps()).toBe(12);
    });

    it("leaves workouts unclaimed when the sync fails", async () => {
      addWorkoutWithSet("Failed");
      mockSyncGuestDataToServer.mockResolvedValueOnce(
        makeSyncResult({ success: false, error: "boom" }),
      );

      await useGuestStore.getState().syncWithServer();

      expect(useGuestStore.getState().syncClaimedWorkoutIds).toEqual([]);
    });

    it("keeps workouts created during sync, routines and the types they reference", async () => {
      const synced = addWorkoutWithSet("Synced");
      const routine = makeRoutine();
      useGuestStore.setState({ routines: [routine] });
      const resolveSync = deferSync();

      const syncPromise = useGuestStore.getState().syncWithServer();
      const { exerciseTypes, workoutTypes } = useGuestStore.getState();
      const exerciseType = exerciseTypes[1];
      const workoutType = workoutTypes[workoutTypes.length - 1];
      const createdId = addGuestWorkout(useGuestStore.getState(), {
        name: "Created during sync",
        workout_type: workoutType,
        workout_type_id: workoutType.id,
      });
      addGuestExercise(useGuestStore.getState(), createdId, {
        exercise_type: exerciseType,
        exercise_type_id: exerciseType.id,
      });

      resolveSync(
        makeSyncResult({
          syncedWorkouts: 1,
          workoutIdMap: { [synced.workoutId]: 101 },
          importedWorkoutIds: [synced.workoutId],
        }),
      );
      await syncPromise;

      const state = useGuestStore.getState();
      expect(state.workouts.map((w) => w.id)).toEqual([createdId]);
      expect(state.routines).toEqual([routine]);
      expect(state.exerciseTypes.map((t) => t.id)).toContain(exerciseType.id);
      expect(state.workoutTypes.map((t) => t.id)).toContain(workoutType.id);
    });

    it("keeps a submitted workout the server omits from the map", async () => {
      const mapped = addWorkoutWithSet("Mapped");
      const omitted = addWorkoutWithSet("Omitted");
      mockSyncGuestDataToServer.mockResolvedValueOnce(
        makeSyncResult({
          workoutIdMap: { [mapped.workoutId]: 101 },
          importedWorkoutIds: [mapped.workoutId],
        }),
      );

      await useGuestStore.getState().syncWithServer();

      expect(useGuestStore.getState().workouts.map((w) => w.id)).toEqual([
        omitted.workoutId,
      ]);
    });

    it("retries the rest without deleted workouts, keeps them, warns, and skips them after reload", async () => {
      const deleted = addWorkoutWithSet("Deleted on server");
      const other = addWorkoutWithSet("Other");
      mockSyncGuestDataToServer
        .mockResolvedValueOnce(
          makeSyncResult({
            success: false,
            error: "Workouts were deleted",
            deletedWorkoutIds: [deleted.workoutId],
          }),
        )
        .mockResolvedValueOnce(
          makeSyncResult({
            syncedWorkouts: 1,
            workoutIdMap: { [other.workoutId]: 101 },
            importedWorkoutIds: [other.workoutId],
          }),
        );

      const result = await useGuestStore.getState().syncWithServer();

      expect(result.success).toBe(true);
      expect(result.deletedWorkoutIds).toEqual([deleted.workoutId]);
      expect(mockSyncGuestDataToServer).toHaveBeenCalledTimes(2);
      expect(
        mockSyncGuestDataToServer.mock.calls[1][0].workouts.map((w) => w.id),
      ).toEqual([other.workoutId]);
      expect(showSyncDeletedWorkoutsToast).toHaveBeenCalledWith(1);
      expect(useGuestStore.getState().workouts.map((w) => w.id)).toEqual([
        deleted.workoutId,
      ]);

      // Simulate a reload from the persisted snapshot.
      await flushGuestPersist();
      const persisted = mocks.setItem.mock.calls.at(-1)?.[1] as string;
      expect(JSON.parse(persisted).state.syncClaimedWorkoutIds).toEqual([
        deleted.workoutId,
      ]);
      useGuestStore.getState().clear();
      mocks.getItem.mockResolvedValue(persisted);
      await useGuestStore.persist.rehydrate();
      expect(useGuestStore.getState().workouts.map((w) => w.id)).toEqual([
        deleted.workoutId,
      ]);

      // Only the deleted workout is left, so no request is sent at all.
      await useGuestStore.getState().syncWithServer();
      expect(mockSyncGuestDataToServer).toHaveBeenCalledTimes(2);

      // A different account on the reloaded device must not import it either.
      mocks.authState.user = { id: 2, email: "other@example.com" };
      useGuestStore.setState({ hasAttemptedSync: false });
      await useGuestStore.getState().syncWithServer();
      expect(mockSyncGuestDataToServer).toHaveBeenCalledTimes(2);

      useGuestStore.getState().deleteWorkout(deleted.workoutId);
      expect(useGuestStore.getState().syncClaimedWorkoutIds).toEqual([]);
    });

    it("completes when the retry reports that all remaining workouts were deleted", async () => {
      const first = addWorkoutWithSet("First deleted");
      const second = addWorkoutWithSet("Second deleted");
      for (const workout of [first, second]) {
        mockSyncGuestDataToServer.mockResolvedValueOnce(
          makeSyncResult({ success: false, deletedWorkoutIds: [workout.workoutId] }),
        );
      }

      const result = await useGuestStore.getState().syncWithServer();

      expect(result.success).toBe(true);
      expect(result.deletedWorkoutIds).toEqual([first.workoutId, second.workoutId]);
      expect(mockSyncGuestDataToServer).toHaveBeenCalledTimes(2);
      expect(useGuestStore.getState().workouts).toHaveLength(2);
      expect(showSyncDeletedWorkoutsToast).toHaveBeenCalledWith(2);
    });

    it("completes without failing when every submitted workout was deleted on the server", async () => {
      const deleted = addWorkoutWithSet("Deleted on server");
      mockSyncGuestDataToServer.mockResolvedValueOnce(
        makeSyncResult({
          success: false,
          deletedWorkoutIds: [deleted.workoutId],
        }),
      );

      const result = await useGuestStore.getState().syncWithServer();

      expect(result.success).toBe(true);
      expect(result.deletedWorkoutIds).toEqual([deleted.workoutId]);
      expect(mockSyncGuestDataToServer).toHaveBeenCalledTimes(1);
      expect(useGuestStore.getState().workouts).toHaveLength(1);
      expect(showSyncDeletedWorkoutsToast).toHaveBeenCalledWith(1);
    });
  });
});
