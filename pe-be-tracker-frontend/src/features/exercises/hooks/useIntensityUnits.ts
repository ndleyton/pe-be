import { useQuery } from "@tanstack/react-query";

import { getIntensityUnits } from "@/features/exercises/api";
import { KNOWN_INTENSITY_UNITS } from "@/features/exercises/constants";

/** Falls back to the known units so logging works before, or without, the request. */
export const useIntensityUnits = () => {
  const { data: intensityUnits = KNOWN_INTENSITY_UNITS, isPending } = useQuery({
    queryKey: ["intensityUnits"],
    queryFn: getIntensityUnits,
  });

  return { intensityUnits, isPending };
};
