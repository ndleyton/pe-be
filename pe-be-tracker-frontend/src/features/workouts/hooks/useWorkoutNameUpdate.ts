import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { updateWorkout } from "@/features/workouts/api";
import {
  updateWorkoutInCache,
  type WorkoutsCache,
} from "@/features/workouts/lib/workoutsCache";
import type { Workout } from "@/features/workouts/types";
import { useGuestStore } from "@/stores";

type WorkoutNameUpdateContext = {
  previousWorkout?: Workout;
  previousWorkouts?: WorkoutsCache;
};

export const useWorkoutNameUpdate = ({
  isAuthenticated,
  workoutId,
}: {
  isAuthenticated: boolean;
  workoutId: string | undefined;
}) => {
  const queryClient = useQueryClient();
  const guestUpdateWorkout = useGuestStore((state) => state.updateWorkout);

  return useMutation<
    Workout | null,
    Error,
    string | null,
    WorkoutNameUpdateContext
  >({
    mutationFn: async (name) => {
      if (!workoutId) {
        throw new Error("Workout id is required.");
      }

      if (!isAuthenticated) {
        guestUpdateWorkout(workoutId, { name });
        return null;
      }

      return updateWorkout(workoutId, { name });
    },
    onMutate: async (name) => {
      if (!workoutId || !isAuthenticated) {
        return {};
      }

      const workoutQueryKey = ["workout", workoutId] as const;
      const workoutsQueryKey = ["workouts"] as const;

      await Promise.all([
        queryClient.cancelQueries({ queryKey: workoutQueryKey }),
        queryClient.cancelQueries({ queryKey: workoutsQueryKey }),
      ]);

      const previousWorkout =
        queryClient.getQueryData<Workout>(workoutQueryKey);
      const previousWorkouts =
        queryClient.getQueryData<WorkoutsCache>(workoutsQueryKey);
      const updatedAt = new Date().toISOString();

      queryClient.setQueryData<Workout | undefined>(
        workoutQueryKey,
        (current) =>
          current ? { ...current, name, updated_at: updatedAt } : current,
      );
      queryClient.setQueryData<WorkoutsCache | undefined>(
        workoutsQueryKey,
        (current) =>
          updateWorkoutInCache(current, workoutId, (workout) => ({
            ...workout,
            name,
            updated_at: updatedAt,
          })),
      );

      return { previousWorkout, previousWorkouts };
    },
    onError: (_error, _name, context) => {
      if (workoutId && isAuthenticated) {
        if (context?.previousWorkout) {
          queryClient.setQueryData(
            ["workout", workoutId],
            context.previousWorkout,
          );
        }
        if (context?.previousWorkouts) {
          queryClient.setQueryData(["workouts"], context.previousWorkouts);
        }
      }

      toast.error("Could not update workout name.");
    },
    onSuccess: (updatedWorkout) => {
      if (!workoutId || !updatedWorkout) {
        return;
      }

      queryClient.setQueryData(["workout", workoutId], updatedWorkout);
      queryClient.setQueryData<WorkoutsCache | undefined>(
        ["workouts"],
        (current) =>
          updateWorkoutInCache(
            current,
            updatedWorkout.id,
            () => updatedWorkout,
          ),
      );
    },
    onSettled: () => {
      if (isAuthenticated) {
        queryClient.invalidateQueries({ queryKey: ["workouts"] });
      }
    },
  });
};
