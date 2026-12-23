
import type { IntensityUnit } from "@/features/exercises/api";
import { useIntensityUnits } from "@/features/exercises/hooks/useIntensityUnits";
import {
  Button,
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/shared/components/ui";
import { Trash2 } from "lucide-react";

interface ExerciseTypeMoreProps {
  currentIntensityUnit?: IntensityUnit;
  onIntensityUnitChange: (unit: IntensityUnit) => void;
  onExerciseDelete: () => void;
  disableExerciseDelete?: boolean;
  onClose?: () => void;
}

const ExerciseTypeMore = ({
  currentIntensityUnit,
  onIntensityUnitChange,
  onExerciseDelete,
  disableExerciseDelete = false,
  onClose,
}: ExerciseTypeMoreProps) => {
  const { intensityUnits } = useIntensityUnits();

  const getDisplayAbbreviation = (abbreviation: string) =>
    abbreviation.toUpperCase();


  return (
    <div className="space-y-4 p-4">
      {/* Intensity Unit Selection */}
      <div>
        <h4 className="text-foreground mb-3 text-sm font-medium">
          Intensity Unit
        </h4>

        <div className="grid grid-cols-2 gap-2">
          {intensityUnits.map((unit) => (
            <button
              key={unit.id}
              onClick={() => onIntensityUnitChange(unit)}
              className={`w-full rounded px-3 py-2 text-left text-sm transition-colors ${
                currentIntensityUnit?.id === unit.id
                  ? "bg-primary text-primary-foreground"
                  : "bg-muted hover:bg-accent text-muted-foreground"
              }`}
              aria-label={`Select ${unit.name} (${getDisplayAbbreviation(unit.abbreviation)})`}
            >
              <span className="font-medium uppercase">
                {getDisplayAbbreviation(unit.abbreviation)}
              </span>
              <span className="block text-xs opacity-75">{unit.name}</span>
            </button>
          ))}
        </div>
      </div>

      {/* Delete Exercise Section */}
      <div className="border-t pt-4">
        <div className="flex items-center justify-between">
          <AlertDialog>
            <AlertDialogTrigger asChild>
              <Button
                variant="outline"
                className="text-destructive hover:bg-destructive/10 hover:text-destructive dark:text-destructive-foreground/80 dark:hover:bg-destructive/20"
                disabled={disableExerciseDelete}
              >
                <Trash2 className="mr-2 h-4 w-4" />
                Delete Exercise
              </Button>
            </AlertDialogTrigger>
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>Delete Exercise</AlertDialogTitle>
                <AlertDialogDescription>
                  Are you sure you want to delete this exercise? This will also
                  delete all associated sets and cannot be undone.
                </AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel>Cancel</AlertDialogCancel>
                <AlertDialogAction
                  className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
                  disabled={disableExerciseDelete}
                  onClick={onExerciseDelete}
                >
                  Delete Exercise
                </AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
          {onClose && <Button onClick={onClose}>Close</Button>}
        </div>
      </div>
    </div>
  );
};

export default ExerciseTypeMore;
