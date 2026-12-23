import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor, act } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  makeExercise,
  makeExerciseType,
  makeWorkout,
  makeWorkoutsCache,
} from "@/test/fixtures";

const mockNavigate = vi.fn();

const {
  mockCreateExercise,
  mockGetExerciseTypes,
  mockGuestAddExercise,
  mockGuestDeleteExercise,
  mockGuestGetWorkout,
  mockGuestUpdateExercise,
  mockGuestUpdateWorkout,
  mockFlushGuestPersist,
  mockToastError,
} = vi.hoisted(() => ({
  mockCreateExercise: vi.fn(),
  mockGetExerciseTypes: vi.fn(),
  mockGuestAddExercise: vi.fn(),
  mockGuestDeleteExercise: vi.fn(),
  mockGuestGetWorkout: vi.fn(),
  mockGuestUpdateExercise: vi.fn(),
  mockGuestUpdateWorkout: vi.fn(),
  mockFlushGuestPersist: vi.fn(() => Promise.resolve()),
  mockToastError: vi.fn(),
}));

vi.mock("sonner", () => ({ toast: { error: mockToastError } }));

vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual<typeof import("react-router-dom")>(
    "react-router-dom",
  );
  return {
    ...actual,
    useNavigate: () => mockNavigate,
  };
});

vi.mock("@/shared/api/client", () => ({
  default: {
    patch: vi.fn(),
    post: vi.fn(),
  },
}));

vi.mock("@/features/exercises/api", async () => {
  const actual = await vi.importActual<
    typeof import("@/features/exercises/api")
  >("@/features/exercises/api");
  return {
    ...actual,
    createExercise: mockCreateExercise,
    getExerciseTypes: mockGetExerciseTypes,
  };
});

vi.mock("@/stores", () => ({
  flushGuestPersist: () => mockFlushGuestPersist(),
  useGuestStore: (
    selector: (
      state: {
        addExercise: typeof mockGuestAddExercise;
        deleteExercise: typeof mockGuestDeleteExercise;
        getWorkout: typeof mockGuestGetWorkout;
        updateExercise: typeof mockGuestUpdateExercise;
        updateWorkout: typeof mockGuestUpdateWorkout;
      },
    ) => unknown,
  ) =>
    selector({
      addExercise: mockGuestAddExercise,
      deleteExercise: mockGuestDeleteExercise,
      getWorkout: mockGuestGetWorkout,
      updateExercise: mockGuestUpdateExercise,
      updateWorkout: mockGuestUpdateWorkout,
    }),
}));

import api from "@/shared/api/client";
import { useWorkoutExerciseActions } from "./useWorkoutExerciseActions";

const createQueryClient = () =>
  new QueryClient({
    defaultOptions: {
      queries: {
        retry: false,
      },
      mutations: {
        retry: false,
      },
    },
  });

const createWrapper = (queryClient = createQueryClient()) =>
  ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );

describe("useWorkoutExerciseActions", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.patch).mockResolvedValue({
      data: makeWorkout({
        id: 123,
        end_time: "2024-01-01T11:00:00.000Z",
      }),
    });
    vi.mocked(api.post).mockResolvedValue({ data: {} });
  });

  it("finishes an authenticated workout and navigates back to workouts", async () => {
    const closeFinishModal = vi.fn();
    const { result } = renderHook(
      () =>
        useWorkoutExerciseActions({
          exercises: [],
          isAuthenticated: true,
          onFinishModalClose: closeFinishModal,
          serverWorkout: makeWorkout({ id: 123 }),
          showFinishModal: false,
          workoutId: "123",
        }),
      {
        wrapper: createWrapper(),
      },
    );

    act(() => {
      result.current.handleFinishWorkout();
    });

    await waitFor(() => {
      expect(vi.mocked(api.patch)).toHaveBeenCalledWith("/workouts/123", {
        end_time: expect.any(String),
      });
      expect(closeFinishModal).toHaveBeenCalled();
      expect(mockNavigate).toHaveBeenCalledWith("/workouts");
    });
  });

  it.each(["finish", "resume"] as const)(
    "updates the paginated workouts cache on %s",
    async (action) => {
      const queryClient = createQueryClient();
      const other = makeWorkout({ id: 200 });
      const workout = makeWorkout({ id: 123 });
      const updated = makeWorkout({ id: 123, name: "Updated" });
      vi.mocked(api.patch).mockResolvedValue({ data: updated });
      queryClient.setQueryData(["workouts"], makeWorkoutsCache([other], [workout]));

      const { result } = renderHook(
        () =>
          useWorkoutExerciseActions({
            exercises: [],
            isAuthenticated: true,
            onFinishModalClose: vi.fn(),
            serverWorkout: workout,
            showFinishModal: false,
            workoutId: "123",
          }),
        { wrapper: createWrapper(queryClient) },
      );

      act(() => {
        if (action === "finish") {
          void result.current.handleFinishWorkout();
        } else {
          result.current.handleResumeWorkout();
        }
      });

      await waitFor(() => {
        expect(queryClient.getQueryData(["workouts"])).toEqual(
          makeWorkoutsCache([other], [updated]),
        );
      });
    },
  );

  it("keeps the finish modal open and shows an error when the guest save fails", async () => {
    const closeFinishModal = vi.fn();
    mockFlushGuestPersist.mockRejectedValueOnce(new Error("disk full"));
    const { result } = renderHook(
      () =>
        useWorkoutExerciseActions({
          exercises: [],
          isAuthenticated: false,
          onFinishModalClose: closeFinishModal,
          serverWorkout: undefined,
          showFinishModal: false,
          workoutId: "123",
        }),
      { wrapper: createWrapper() },
    );

    await act(async () => {
      expect(await result.current.handleFinishWorkout()).toBe(false);
    });

    expect(mockToastError).toHaveBeenCalledWith(
      "Couldn't save your workout. Please try again.",
    );
    expect(closeFinishModal).not.toHaveBeenCalled();
    expect(mockNavigate).not.toHaveBeenCalled();

    await act(async () => {
      expect(await result.current.handleFinishWorkout()).toBe(true);
    });
    expect(closeFinishModal).toHaveBeenCalledTimes(1);
    expect(mockNavigate).toHaveBeenCalledWith("/workouts");
  });

  it("resumes a guest workout without counting the time it was finished", () => {
    const now = new Date("2024-01-01T13:00:00.000Z").getTime();
    const dateNow = vi.spyOn(Date, "now").mockReturnValue(now);
    mockGuestGetWorkout.mockReturnValue({
      start_time: "2024-01-01T10:00:00.000Z",
      end_time: "2024-01-01T11:00:00.000Z",
    });
    const { result } = renderHook(
      () =>
        useWorkoutExerciseActions({
          exercises: [],
          isAuthenticated: false,
          onFinishModalClose: vi.fn(),
          serverWorkout: undefined,
          showFinishModal: false,
          workoutId: "guest-123",
        }),
      { wrapper: createWrapper() },
    );

    act(() => result.current.handleResumeWorkout());
    dateNow.mockRestore();

    expect(mockGuestUpdateWorkout).toHaveBeenCalledWith("guest-123", {
      start_time: "2024-01-01T12:00:00.000Z",
      end_time: null,
    });
  });

  it.each([true, false])("removes a deleted exercise (signed in: %s)", async (isAuthenticated) => {
    const queryClient = createQueryClient();
    const kept = makeExercise({ id: 2 });
    queryClient.setQueryData(["exercises", "123"], [makeExercise({ id: 1 }), kept]);
    const { result } = renderHook(
      () =>
        useWorkoutExerciseActions({
          exercises: [],
          isAuthenticated,
          onFinishModalClose: vi.fn(),
          serverWorkout: undefined,
          showFinishModal: false,
          workoutId: "123",
        }),
      { wrapper: createWrapper(queryClient) },
    );

    await act(() => result.current.handleExerciseDelete(1));

    if (isAuthenticated) {
      expect(queryClient.getQueryData(["exercises", "123"])).toEqual([kept]);
      expect(mockGuestDeleteExercise).not.toHaveBeenCalled();
    } else {
      expect(mockGuestDeleteExercise).toHaveBeenCalledExactlyOnceWith("1");
    }
  });

  it("adds a guest exercise without going through the server mutation flow", () => {
    const { result } = renderHook(
      () =>
        useWorkoutExerciseActions({
          exercises: [],
          isAuthenticated: false,
          onFinishModalClose: vi.fn(),
          serverWorkout: undefined,
          showFinishModal: false,
          workoutId: "guest-123",
        }),
      {
        wrapper: createWrapper(),
      },
    );

    act(() => {
      result.current.handleSelectExerciseType(
        makeExerciseType({ id: 99, name: "Cable Fly" }) as never,
      );
    });

    expect(mockGuestAddExercise).toHaveBeenCalledWith(
      expect.objectContaining({
        exercise_type_id: "99",
        workout_id: "guest-123",
        notes: null,
      }),
    );
    expect(mockCreateExercise).not.toHaveBeenCalled();
  });

  it("does not retrigger recap generation after a failed attempt while the finish modal stays open", async () => {
    vi.mocked(api.post).mockRejectedValue(new Error("Recap failed"));

    renderHook(
      () =>
        useWorkoutExerciseActions({
          exercises: [makeExercise({ id: 1 })],
          isAuthenticated: true,
          onFinishModalClose: vi.fn(),
          serverWorkout: makeWorkout({ id: 123, recap: null }),
          showFinishModal: true,
          workoutId: "123",
        }),
      {
        wrapper: createWrapper(),
      },
    );

    await waitFor(() => {
      expect(vi.mocked(api.post)).toHaveBeenCalledTimes(1);
    });
  });

  it("persists exercise notes to guestUpdateExercise in guest mode", () => {
    const { result } = renderHook(
      () =>
        useWorkoutExerciseActions({
          exercises: [],
          isAuthenticated: false,
          onFinishModalClose: vi.fn(),
          serverWorkout: undefined,
          showFinishModal: false,
          workoutId: "guest-123",
        }),
      {
        wrapper: createWrapper(),
      },
    );

    const updated = makeExercise({
      id: "guest-ex-1",
      notes: "Pin on 5th hole",
      exercise_sets: [],
    });

    act(() => {
      result.current.handleExerciseUpdate(updated);
    });

    expect(mockGuestUpdateExercise).toHaveBeenCalledWith("guest-ex-1", {
      notes: "Pin on 5th hole",
      exercise_sets: [],
    });
  });
});
