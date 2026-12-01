import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";

import { useIntensityUnits } from "@/features/exercises/hooks/useIntensityUnits";
import { getRoutine } from "@/features/routines/api";
import {
  canEditRoutine,
  getRoutineEditAccessMessage,
} from "@/features/routines/lib/routinePermissions";
import { useAuthStore } from "@/stores";

export const useRoutineDetailsData = (routineId: string | undefined) => {
  const isAuthenticated = useAuthStore((state) => state.isAuthenticated);
  const authInitialized = useAuthStore((state) => state.initialized);
  const currentUser = useAuthStore((state) => state.user);
  const canFetchServerRoutine = routineId != null && /^\d+$/.test(routineId);

  const {
    data: serverRoutine,
    isPending: routinePending,
    error: routineError,
  } = useQuery({
    queryKey: ["routine", routineId],
    queryFn: () => getRoutine(Number(routineId)),
    enabled: canFetchServerRoutine,
  });

  const { intensityUnits: availableIntensityUnits, isPending: unitsPending } =
    useIntensityUnits();

  const routine = useMemo(() => {
    return serverRoutine ?? null;
  }, [serverRoutine]);

  const canEdit = useMemo(
    () =>
      canEditRoutine({
        currentUserId: currentUser?.id,
        isAuthenticated,
        isSuperuser: currentUser?.is_superuser,
        routine,
      }),
    [
      currentUser?.id,
      currentUser?.is_superuser,
      isAuthenticated,
      routine,
    ],
  );

  const editAccessMessage = useMemo(
    () =>
      getRoutineEditAccessMessage({
        currentUserId: currentUser?.id,
        isAuthenticated,
        isSuperuser: currentUser?.is_superuser,
        routine,
      }),
    [
      currentUser?.id,
      currentUser?.is_superuser,
      isAuthenticated,
      routine,
    ],
  );

  return {
    availableIntensityUnits,
    authInitialized,
    canEdit,
    editAccessMessage,
    isAuthenticated,
    routine,
    routineError,
    routinePending: canFetchServerRoutine ? routinePending : false,
    unitsPending,
  };
};
