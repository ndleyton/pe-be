import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { toast } from "sonner";

import { render } from "@/test/testUtils";
import { addExerciseToCurrentWorkout } from "@/features/workouts";
import {
  makeExercise,
  makeExerciseType,
  makeMuscle,
  makeMuscleGroup,
  makeOngoingWorkout,
  makeWorkoutsCache,
} from "@/test/fixtures";
import ExerciseTypeDetailsPage from "./ExerciseTypeDetailsPage";
import {
  getExerciseTypeById,
  getIntensityUnits,
  getMuscles,
  getExerciseTypeStats,
  getSimilarExerciseTypes,
  getExerciseTypeImages,
  uploadExerciseTypeImage,
  deleteExerciseTypeImage,
  releaseExerciseType,
  requestExerciseTypeEvaluation,
  updateExerciseType,
} from "@/features/exercises/api";

const { mockNavigate } = vi.hoisted(() => ({
  mockNavigate: vi.fn(),
}));

vi.mock("@/features/exercises/api", async () => {
  const actual = await vi.importActual<
    typeof import("@/features/exercises/api")
  >("@/features/exercises/api");

  return {
    ...actual,
    getExerciseTypeById: vi.fn(),
    getIntensityUnits: vi.fn(),
    getMuscles: vi.fn(),
    getExerciseTypeStats: vi.fn(),
    getSimilarExerciseTypes: vi.fn(),
    getExerciseTypeImages: vi.fn(),
    uploadExerciseTypeImage: vi.fn(),
    deleteExerciseTypeImage: vi.fn(),
    updateExerciseType: vi.fn(),
    requestExerciseTypeEvaluation: vi.fn(),
    releaseExerciseType: vi.fn(),
  };
});

vi.mock("@/features/workouts", () => ({
  addExerciseToCurrentWorkout: vi.fn(),
}));

const mockAuthState = {
  isAuthenticated: true,
  user: { id: 1, is_superuser: true },
};

const mockAppHistoryState = {
  entries: [],
  syncEntry: vi.fn(),
  reset: vi.fn(),
};

vi.mock("@/stores", () => ({
  useAuthStore: (selector: (state: typeof mockAuthState) => unknown) =>
    selector(mockAuthState),
  useAppHistoryStore: (
    selector: (state: typeof mockAppHistoryState) => unknown,
  ) => selector(mockAppHistoryState),
}));

vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual<typeof import("react-router-dom")>(
    "react-router-dom",
  );

  return {
    ...actual,
    useParams: () => ({ exerciseTypeId: "12" }),
    useNavigate: () => mockNavigate,
  };
});

vi.mock("sonner", () => ({
  toast: {
    error: vi.fn(),
  },
}));

const mockGetExerciseTypeById = vi.mocked(getExerciseTypeById);
const mockGetIntensityUnits = vi.mocked(getIntensityUnits);
const mockGetMuscles = vi.mocked(getMuscles);
const mockGetExerciseTypeStats = vi.mocked(getExerciseTypeStats);
const mockGetSimilarExerciseTypes = vi.mocked(getSimilarExerciseTypes);
const mockGetExerciseTypeImages = vi.mocked(getExerciseTypeImages);
const mockUploadExerciseTypeImage = vi.mocked(uploadExerciseTypeImage);
const mockDeleteExerciseTypeImage = vi.mocked(deleteExerciseTypeImage);
const mockUpdateExerciseType = vi.mocked(updateExerciseType);
const mockRequestExerciseTypeEvaluation = vi.mocked(requestExerciseTypeEvaluation);
const mockReleaseExerciseType = vi.mocked(releaseExerciseType);
const mockToastError = vi.mocked(toast.error);

describe("ExerciseTypeDetailsPage", () => {
  beforeAll(() => {
    if (!Element.prototype.hasPointerCapture) {
      Element.prototype.hasPointerCapture = () => false;
    }
    if (!Element.prototype.releasePointerCapture) {
      Element.prototype.releasePointerCapture = () => {};
    }
    if (!Element.prototype.scrollIntoView) {
      Element.prototype.scrollIntoView = () => {};
    }
  });

  beforeEach(() => {
    vi.clearAllMocks();
    mockNavigate.mockReset();
    mockAuthState.isAuthenticated = true;
    mockAuthState.user = { id: 1, is_superuser: true };
    mockGetIntensityUnits.mockResolvedValue([
      { id: 1, name: "Kilograms", abbreviation: "kg" },
      { id: 2, name: "Pounds", abbreviation: "lb" },
    ]);
    mockGetMuscles.mockResolvedValue([
      makeMuscle({
        id: 10,
        name: "Latissimus Dorsi",
        muscle_group: makeMuscleGroup({ id: 100, name: "Back" }),
      }),
      makeMuscle({
        id: 11,
        name: "Biceps",
        muscle_group: makeMuscleGroup({ id: 101, name: "Arms" }),
      }),
    ]);
    mockGetExerciseTypeStats.mockResolvedValue({
      progressiveOverload: [],
      lastWorkout: null,
      personalBest: null,
      totalSets: 0,
      intensityUnit: { id: 1, name: "Pounds", abbreviation: "lb" },
    });
    mockGetSimilarExerciseTypes.mockResolvedValue({
      data: [],
      strategy: "same_primary_muscle_then_group_by_times_used",
    });
    mockGetExerciseTypeImages.mockResolvedValue({
      exercise_type_id: 12,
      images: [],
    });
    mockUploadExerciseTypeImage.mockResolvedValue({
      id: 101,
      asset_kind: "uploaded_reference",
      status: "active",
      url: "/api/v1/exercises/assets/uploads/reference.png",
      mime_type: "image/png",
      original_filename: "reference.png",
      created_at: "2026-04-29T00:00:00Z",
      deleted_at: null,
    });
    mockDeleteExerciseTypeImage.mockResolvedValue(undefined);
    mockUpdateExerciseType.mockImplementation(async (_id, updates) =>
      makeExerciseType({
        id: 12,
        status: "released",
        owner_id: null,
        images: [],
        ...updates,
      }),
    );
    mockRequestExerciseTypeEvaluation.mockResolvedValue(
      makeExerciseType({ id: 12, status: "in_review", images: [] }),
    );
    mockReleaseExerciseType.mockResolvedValue(
      makeExerciseType({ id: 12, status: "released", images: [] }),
    );
    mockToastError.mockReset();
  });

  it("shows side-specific personal records when the v2 legacy record is null", async () => {
    mockGetExerciseTypeById.mockResolvedValue(makeExerciseType({ id: 12, status: "released", images: [] }));
    mockGetExerciseTypeStats.mockResolvedValue({
      progressiveOverload: [], lastWorkout: null, personalBest: null, totalSets: 2,
      intensityUnit: { id: 1, name: "Kilograms", abbreviation: "kg" },
      sidePersonalBests: {
        left: { date: "2026-09-01", weight: 25, reps: 10, volume: 250 },
        right: { date: "2026-09-01", weight: 20, reps: 10, volume: 200 },
      },
    });
    render(<ExerciseTypeDetailsPage />);
    expect(await screen.findByText("Left")).toBeInTheDocument();
    expect(screen.getByText("Right")).toBeInTheDocument();
    expect(screen.queryByText("No personal best recorded yet.")).not.toBeInTheDocument();
  });

  it("keeps the exercise detail shell visible while data is pending", () => {
    mockGetExerciseTypeById.mockImplementation(
      () => new Promise(() => undefined),
    );

    const { container } = render(<ExerciseTypeDetailsPage />);

    expect(screen.getByRole("button", { name: /go back/i })).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: /progressive overload/i }),
    ).toBeInTheDocument();
    expect(container.querySelectorAll('[data-slot="skeleton"]').length).toBeGreaterThan(0);
  });

  it("lets a superuser enter edit mode for a released exercise type", async () => {
    mockGetExerciseTypeById.mockResolvedValue(
      makeExerciseType({
        id: 12,
        name: "Lat Pulldown",
        status: "released",
        owner_id: null,
        images: [],
      }),
    );

    render(<ExerciseTypeDetailsPage />);

    await waitFor(() => {
      expect(mockGetExerciseTypeById).toHaveBeenCalledWith("12");
    });

    expect(
      screen.queryByRole("heading", { name: /edit exercise type/i }),
    ).not.toBeInTheDocument();
    expect(
      await screen.findByRole("button", { name: /^edit$/i }),
    ).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /^edit$/i }));

    expect(
      await screen.findByRole("heading", { name: /edit exercise type/i }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/admin edits apply directly to this released exercise type/i),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /save changes/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /cancel/i })).toBeInTheDocument();
  });

  it("saves admin edits for a released exercise type after entering edit mode", async () => {
    const backGroup = makeMuscleGroup({ id: 100, name: "Back" });
    const lat = makeMuscle({
      id: 10,
      name: "Latissimus Dorsi",
      muscle_group: backGroup,
    });
    mockGetExerciseTypeById.mockResolvedValue(
      makeExerciseType({
        id: 12,
        name: "Lat Pulldown",
        description: "Cable back exercise",
        default_intensity_unit: 1,
        muscles: [lat],
        status: "released",
        owner_id: null,
        images: [],
      }),
    );

    render(<ExerciseTypeDetailsPage />);

    await screen.findByRole("button", { name: /^edit$/i });
    await userEvent.click(screen.getByRole("button", { name: /^edit$/i }));

    const nameInput = await screen.findByLabelText(/name/i);
    await userEvent.clear(nameInput);
    await userEvent.type(nameInput, "Wide Grip Lat Pulldown");
    await userEvent.click(
      screen.getByRole("combobox", { name: /default intensity unit/i }),
    );
    await userEvent.click(await screen.findByRole("option", { name: "LB - Pounds" }));
    await userEvent.click(
      screen.getByRole("button", { name: "Latissimus Dorsi" }),
    );
    await userEvent.click(screen.getByRole("button", { name: "Biceps" }));
    await userEvent.click(screen.getByRole("button", { name: /save changes/i }));

    await waitFor(() => {
      expect(mockUpdateExerciseType).toHaveBeenCalledWith(12, {
        name: "Wide Grip Lat Pulldown",
        description: "Cable back exercise",
        default_intensity_unit: 2,
        equipment: null,
        category: null,
        instructions: null,
        muscle_ids: [11],
      });
    });
  });

  it("disables the save button while an update is pending", async () => {
    let resolveUpdate = () => {};
    mockUpdateExerciseType.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveUpdate = () =>
            resolve(
              makeExerciseType({
                id: 12,
                name: "Lat Pulldown",
                status: "released",
                owner_id: null,
                images: [],
              }),
            );
        }),
    );
    mockGetExerciseTypeById.mockResolvedValue(
      makeExerciseType({
        id: 12,
        name: "Lat Pulldown",
        status: "released",
        owner_id: null,
        images: [],
      }),
    );

    render(<ExerciseTypeDetailsPage />);

    await screen.findByRole("button", { name: /^edit$/i });
    await userEvent.click(screen.getByRole("button", { name: /^edit$/i }));

    const saveButton = await screen.findByRole("button", {
      name: /save changes/i,
    });
    await userEvent.click(saveButton);

    await waitFor(() => {
      expect(screen.getByRole("button", { name: /saving/i })).toBeDisabled();
    });

    await userEvent.click(screen.getByRole("button", { name: /saving/i }));
    expect(mockUpdateExerciseType).toHaveBeenCalledTimes(1);

    resolveUpdate();
  });

  it("keeps candidate and in-review exercise types editable without the extra button", async () => {
    mockGetExerciseTypeById.mockResolvedValue(
      makeExerciseType({
        id: 12,
        name: "Pending Exercise",
        status: "in_review",
        owner_id: 7,
        images: [],
      }),
    );

    render(<ExerciseTypeDetailsPage />);

    expect(
      await screen.findByRole("heading", { name: /edit exercise type/i }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^edit$/i })).not.toBeInTheDocument();
    expect(
      screen.getByText(/non-released exercise types can be reviewed and updated before release/i),
    ).toBeInTheDocument();
  });

  it("lets the owner upload reference images while the exercise type is a candidate", async () => {
    mockAuthState.user = { id: 7, is_superuser: false };
    mockGetExerciseTypeById.mockResolvedValue(
      makeExerciseType({
        id: 12,
        name: "Owner Curl",
        status: "candidate",
        owner_id: 7,
        images: [],
      }),
    );

    render(<ExerciseTypeDetailsPage />);

    expect(
      await screen.findByRole("heading", { name: /reference images/i }),
    ).toBeInTheDocument();

    const file = new File(["fake-image"], "reference.png", {
      type: "image/png",
    });
    await userEvent.upload(screen.getByLabelText(/upload reference image/i), file);

    await waitFor(() => {
      expect(mockUploadExerciseTypeImage).toHaveBeenCalledWith(12, file);
    });
  });

  it("does not show the upload panel to non-owner regular users", async () => {
    mockAuthState.user = { id: 8, is_superuser: false };
    mockGetExerciseTypeById.mockResolvedValue(
      makeExerciseType({
        id: 12,
        name: "Private Curl",
        status: "candidate",
        owner_id: 7,
        images: [],
      }),
    );

    render(<ExerciseTypeDetailsPage />);

    await screen.findByRole("heading", { name: /private curl/i });

    expect(
      screen.queryByRole("heading", { name: /reference images/i }),
    ).not.toBeInTheDocument();
    expect(mockGetExerciseTypeImages).not.toHaveBeenCalled();
  });

  it("lets admins upload reference images for exercise types in review", async () => {
    mockAuthState.user = { id: 1, is_superuser: true };
    mockGetExerciseTypeById.mockResolvedValue(
      makeExerciseType({
        id: 12,
        name: "Reviewed Curl",
        status: "in_review",
        owner_id: 7,
        images: [],
      }),
    );

    render(<ExerciseTypeDetailsPage />);

    expect(
      await screen.findByRole("heading", { name: /reference images/i }),
    ).toBeInTheDocument();
    expect(mockGetExerciseTypeImages).toHaveBeenCalledWith(12);
  });

  it("displays equipment, category, and instructions", async () => {
    mockGetExerciseTypeById.mockResolvedValue(
      makeExerciseType({
        id: 12,
        name: "Barbell Bench Press",
        equipment: "barbell",
        category: "strength",
        instructions: "Lie on the bench and press the bar up.",
        status: "released",
        images: [],
      }),
    );

    render(<ExerciseTypeDetailsPage />);

    await waitFor(() => {
      // Use exact match for badges to avoid matching the title "Barbell Bench Press"
      expect(screen.getByText("barbell")).toBeInTheDocument();
    });
    expect(screen.getByText("strength")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /instructions/i })).toBeInTheDocument();
    expect(
      screen.getByText(/lie on the bench and press the bar up/i),
    ).toBeInTheDocument();
  });

  it("renders similar exercises and routes the CTA through grounded chat", async () => {
    mockGetExerciseTypeById.mockResolvedValue(
      makeExerciseType({
        id: 12,
        name: "Lat Pulldown",
        muscles: [
          makeMuscle({
            id: 77,
            name: "Latissimus Dorsi",
            muscle_group: makeMuscleGroup({ id: 101, name: "Back" }),
          }),
        ],
        images: [],
      }),
    );
    mockGetSimilarExerciseTypes.mockResolvedValue({
      data: [
        {
          exercise_type: makeExerciseType({
            id: 99,
            name: "Chest-Supported Row",
            equipment: "machine",
            category: "strength",
            muscles: [
              makeMuscle({
                id: 78,
                name: "Latissimus Dorsi",
                muscle_group: makeMuscleGroup({ id: 101, name: "Back" }),
              }),
            ],
          }),
          match_reason: "same_primary_muscle",
        },
      ],
      strategy: "same_primary_muscle_then_group_by_times_used",
    });

    render(<ExerciseTypeDetailsPage />);

    expect(
      await screen.findByRole("heading", { name: /alternatives/i }),
    ).toBeInTheDocument();
    expect(screen.getByText("Chest-Supported Row")).toBeInTheDocument();

    await userEvent.click(
      screen.getByRole("button", { name: /ask personal bestie/i }),
    );

    expect(mockNavigate).toHaveBeenCalledWith("/chat", {
      state: {
        chatIntent: {
          kind: "exercise_substitutions",
          exerciseTypeId: 12,
          exerciseTypeName: "Lat Pulldown",
        },
        autoStartChatIntent: true,
      },
    });
  });

  it("shows a toast instead of navigating guests into chat", async () => {
    mockAuthState.isAuthenticated = false;
    mockAuthState.user = null as any;
    mockGetExerciseTypeById.mockResolvedValue(
      makeExerciseType({
        id: 12,
        name: "Lat Pulldown",
        images: [],
      }),
    );

    render(<ExerciseTypeDetailsPage />);

    await userEvent.click(
      await screen.findByRole("button", { name: /ask personal bestie/i }),
    );

    expect(mockToastError).toHaveBeenCalledWith(
      "Only signed-in users can use Personal Bestie.",
    );
    expect(mockNavigate).not.toHaveBeenCalled();
  });

  describe("adding to the current workout", () => {
    const older = makeOngoingWorkout({ id: 5, start_time: "2024-01-01T08:00:00Z" });
    const active = makeOngoingWorkout({ id: 7, start_time: "2024-01-02T08:00:00Z" });
    const existing = makeExercise({ id: 1, workout_id: 7 });

    const addExercise = async (cachedExercises?: typeof existing[]) => {
      mockGetExerciseTypeById.mockResolvedValue(
        makeExerciseType({ id: 12, status: "released", images: [] }),
      );
      let settle!: { resolve: (value: unknown) => void; reject: (error: Error) => void };
      vi.mocked(addExerciseToCurrentWorkout).mockReturnValue(
        new Promise((resolve, reject) => {
          settle = { resolve, reject };
        }),
      );
      const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
      });
      queryClient.setQueryData(["workouts"], makeWorkoutsCache([active], [older]));
      if (cachedExercises) {
        queryClient.setQueryData(["exercises", "7"], cachedExercises);
      }

      render(<ExerciseTypeDetailsPage />, { queryClient });
      await userEvent.click(
        await screen.findByRole("button", { name: /^add/i }),
      );
      await waitFor(() => expect(addExerciseToCurrentWorkout).toHaveBeenCalled());
      return { queryClient, settle };
    };

    it("appends to the latest open workout and rolls back on error", async () => {
      const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
      const { queryClient, settle } = await addExercise([existing]);

      expect(queryClient.getQueryData(["exercises", "7"])).toEqual([
        existing,
        expect.objectContaining({ exercise_type_id: 12, workout_id: 7 }),
      ]);
      expect(queryClient.getQueryData(["exercises", "5"])).toBeUndefined();

      await act(async () => settle.reject(new Error("failed")));
      await waitFor(() =>
        expect(queryClient.getQueryData(["exercises", "7"])).toEqual([existing]),
      );
      consoleError.mockRestore();
    });

    it("rolls back when the server adds to a different workout", async () => {
      const { queryClient, settle } = await addExercise([existing]);
      expect(queryClient.getQueryData(["exercises", "7"])).toHaveLength(2);

      await act(async () => settle.resolve(makeOngoingWorkout({ id: 8 })));
      await waitFor(() =>
        expect(queryClient.getQueryData(["exercises", "7"])).toEqual([existing]),
      );
    });

    it("keeps the row and marks the list stale when the guess was right", async () => {
      const { queryClient, settle } = await addExercise([existing]);

      await act(async () => settle.resolve(active));
      await waitFor(() =>
        expect(queryClient.getQueryState(["exercises", "7"])?.isInvalidated).toBe(true),
      );
      expect(queryClient.getQueryData(["exercises", "7"])).toHaveLength(2);
    });

    it("does not create a partial list when exercises are not cached", async () => {
      const { queryClient } = await addExercise();
      expect(queryClient.getQueryData(["exercises", "7"])).toBeUndefined();
    });
  });
});
