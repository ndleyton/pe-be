import type { IntensityUnit } from "@/features/exercises/api";

export const INTENSITY_UNIT_IDS = {
  kilograms: 1,
  pounds: 2,
  kilometersPerHour: 3,
  milesPerHour: 4,
  bodyweight: 5,
} as const;

export const KNOWN_INTENSITY_UNITS: IntensityUnit[] = [
  {
    id: INTENSITY_UNIT_IDS.kilograms,
    name: "Kilograms",
    abbreviation: "kg",
  },
  {
    id: INTENSITY_UNIT_IDS.pounds,
    name: "Pounds",
    abbreviation: "lbs",
  },
  {
    id: INTENSITY_UNIT_IDS.kilometersPerHour,
    name: "Kilometers per hour",
    abbreviation: "km/h",
  },
  {
    id: INTENSITY_UNIT_IDS.milesPerHour,
    name: "Miles per hour",
    abbreviation: "mph",
  },
  {
    id: INTENSITY_UNIT_IDS.bodyweight,
    name: "Bodyweight",
    abbreviation: "BW",
  },
];

export const EXERCISE_TYPE_MODAL_INITIAL_LIMIT = 30;
