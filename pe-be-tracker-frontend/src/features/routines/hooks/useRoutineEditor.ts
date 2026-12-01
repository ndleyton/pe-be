import { useCallback, useEffect, useMemo, useReducer, useRef } from "react";

import type {
  ExerciseType,
  IntensityUnit,
} from "@/features/exercises/api";
import type { Routine, RoutineVisibility } from "@/features/routines/types";
import type { GuestExerciseType } from "@/stores";
import {
  buildComparableSnapshot,
  buildEditorTemplatesFromRoutine,
  createDefaultSet,
  toRoutineExerciseTypeOption,
  toRoutineIntensityUnitOption,
  type ExercisePickerTarget,
  type RoutineEditorSet,
  type RoutineEditorTemplate,
  type RoutineIntensityUnitOption,
  type UnitPickerTarget,
} from "@/features/routines/lib/routineEditor";

type RoutineEditorState = {
  name: string;
  description: string;
  visibility: RoutineVisibility;
  author: string | null;
  category: string | null;
  editorTemplates: RoutineEditorTemplate[];
  initialSnapshot: string;
  exercisePickerTarget: ExercisePickerTarget | null;
  unitPickerTarget: UnitPickerTarget | null;
};

type InitializeAction = {
  type: "initialize";
  payload: {
    routine: Routine;
    availableIntensityUnits: RoutineIntensityUnitOption[];
  };
};

type RoutineEditorAction =
  | InitializeAction
  | { type: "setName"; payload: string }
  | { type: "setDescription"; payload: string }
  | { type: "setVisibility"; payload: RoutineVisibility }
  | { type: "setAuthor"; payload: string }
  | { type: "setCategory"; payload: string }
  | { type: "openExercisePicker"; payload: ExercisePickerTarget }
  | { type: "closeExercisePicker" }
  | { type: "openUnitPicker"; payload: UnitPickerTarget }
  | { type: "closeUnitPicker" }
  | {
      type: "applyExerciseTypeSelection";
      payload: {
        selectedExerciseType: ExerciseType | GuestExerciseType;
        availableIntensityUnits: RoutineIntensityUnitOption[];
      };
    }
  | {
      type: "applyIntensityUnitSelection";
      payload: IntensityUnit;
    }
  | {
      type: "updateSet";
      payload: {
        templateId: string;
        setId: string;
        updates: Partial<RoutineEditorSet>;
      };
    }
  | {
      type: "addSetToTemplate";
      payload: {
        templateId: string;
        availableIntensityUnits: RoutineIntensityUnitOption[];
      };
    }
  | {
      type: "removeSetFromTemplate";
      payload: {
        templateId: string;
        setId: string;
      };
    }
  | {
      type: "addPairToTemplate";
      payload: {
        templateId: string;
        availableIntensityUnits: RoutineIntensityUnitOption[];
      };
    }
  // TODO: Add REORDER_SET or MOVE_SET action for RFC 0010 dense position reordering
  | {
      type: "updateTemplate";
      payload: {
        templateId: string;
        updates: Partial<RoutineEditorTemplate>;
      };
    }
  | { type: "removeTemplate"; payload: { templateId: string } }
  | { type: "initializeEmpty" };

const initialState: RoutineEditorState = {
  name: "",
  description: "",
  visibility: "private",
  author: null,
  category: null,
  editorTemplates: [],
  initialSnapshot: "",
  exercisePickerTarget: null,
  unitPickerTarget: null,
};

const routineEditorReducer = (
  state: RoutineEditorState,
  action: RoutineEditorAction,
): RoutineEditorState => {
  switch (action.type) {
    case "initialize": {
      const nextName = action.payload.routine.name;
      const nextDescription = action.payload.routine.description ?? "";
      const nextVisibility = action.payload.routine.visibility;
      const nextAuthor = action.payload.routine.author ?? null;
      const nextCategory = action.payload.routine.category ?? null;
      const nextTemplates = buildEditorTemplatesFromRoutine(
        action.payload.routine,
        action.payload.availableIntensityUnits,
      );

      return {
        ...state,
        name: nextName,
        description: nextDescription,
        visibility: nextVisibility,
        author: nextAuthor,
        category: nextCategory,
        editorTemplates: nextTemplates,
        initialSnapshot: buildComparableSnapshot(
          nextName,
          nextDescription,
          nextVisibility,
          nextAuthor,
          nextCategory,
          nextTemplates,
        ),
      };
    }
    case "setName":
      return {
        ...state,
        name: action.payload,
      };
    case "setDescription":
      return {
        ...state,
        description: action.payload,
      };
    case "setVisibility":
      return {
        ...state,
        visibility: action.payload,
      };
    case "setAuthor":
      return {
        ...state,
        author: action.payload,
      };
    case "setCategory":
      return {
        ...state,
        category: action.payload,
      };
    case "openExercisePicker":
      return {
        ...state,
        exercisePickerTarget: action.payload,
      };
    case "closeExercisePicker":
      return {
        ...state,
        exercisePickerTarget: null,
      };
    case "openUnitPicker":
      return {
        ...state,
        unitPickerTarget: action.payload,
      };
    case "closeUnitPicker":
      return {
        ...state,
        unitPickerTarget: null,
      };
    case "applyExerciseTypeSelection": {
      const nextExerciseType = toRoutineExerciseTypeOption(
        action.payload.selectedExerciseType,
      );
      const defaultUnitId = nextExerciseType?.default_intensity_unit;

      if (!state.exercisePickerTarget || !nextExerciseType) {
        return state;
      }

      if (state.exercisePickerTarget.mode === "add") {
        return {
          ...state,
          editorTemplates: [
            ...state.editorTemplates,
            {
              id: `temp-${Math.random().toString(36).slice(2, 10)}-${Date.now()}`,
              exercise_type_id: Number(nextExerciseType.id),
              exercise_type: nextExerciseType,
              notes: "",
              set_templates: [
                createDefaultSet(
                  action.payload.availableIntensityUnits,
                  defaultUnitId,
                ),
              ],
            },
          ],
          exercisePickerTarget: null,
        };
      }

      const targetTemplateId = state.exercisePickerTarget.templateId;

      return {
        ...state,
        editorTemplates: state.editorTemplates.map((template) =>
          template.id === targetTemplateId
            ? {
                ...template,
                exercise_type_id: Number(nextExerciseType.id),
                exercise_type: nextExerciseType,
                set_templates:
                  template.set_templates.length > 0
                    ? template.set_templates
                    : [
                        createDefaultSet(
                          action.payload.availableIntensityUnits,
                          defaultUnitId,
                        ),
                      ],
              }
            : template,
        ),
        exercisePickerTarget: null,
      };
    }
    case "applyIntensityUnitSelection": {
      if (!state.unitPickerTarget) {
        return state;
      }

      const nextUnit = toRoutineIntensityUnitOption(action.payload);
      if (!nextUnit) {
        return state;
      }

      return {
        ...state,
        editorTemplates: state.editorTemplates.map((template) =>
          template.id !== state.unitPickerTarget?.templateId
            ? template
            : {
                ...template,
                set_templates: template.set_templates.map((setTemplate) =>
                  setTemplate.id !== state.unitPickerTarget?.setId
                    ? setTemplate
                    : {
                        ...setTemplate,
                        intensity_unit_id: nextUnit.id,
                        intensity_unit: nextUnit,
                      },
                ),
              },
        ),
        unitPickerTarget: null,
      };
    }
    case "updateSet":
      return {
        ...state,
        editorTemplates: state.editorTemplates.map((template) =>
          template.id !== action.payload.templateId
            ? template
            : {
                ...template,
                set_templates: template.set_templates.map((setTemplate) =>
                  setTemplate.id === action.payload.setId
                    ? {
                        ...setTemplate,
                        ...action.payload.updates,
                      }
                    : setTemplate,
                ),
              },
        ),
      };
    case "addSetToTemplate":
      return {
        ...state,
        editorTemplates: state.editorTemplates.map((template) =>
          template.id !== action.payload.templateId
            ? template
            : {
                ...template,
                set_templates: [
                  ...template.set_templates,
                  {
                    ...createDefaultSet(
                      action.payload.availableIntensityUnits,
                      template.exercise_type?.default_intensity_unit,
                    ),
                    position: template.set_templates.length,
                  },
                ],
              },
        ),
      };
    case "addPairToTemplate":
      return {
        ...state,
        editorTemplates: state.editorTemplates.map((template) => {
          if (template.id !== action.payload.templateId) return template;

          const firstSet = createDefaultSet(
            action.payload.availableIntensityUnits,
            template.exercise_type?.default_intensity_unit,
          );

          const secondSet = createDefaultSet(
            action.payload.availableIntensityUnits,
            template.exercise_type?.default_intensity_unit,
          );

          return {
            ...template,
            set_templates: [
              ...template.set_templates,
              {
                ...firstSet,
                side: "left",
                position: template.set_templates.length,
              },
              {
                ...secondSet,
                side: "right",
                position: template.set_templates.length + 1,
              },
            ],
          };
        }),
      };
    case "removeSetFromTemplate":
      return {
        ...state,
        editorTemplates: state.editorTemplates.map((template) =>
          template.id !== action.payload.templateId
            ? template
            : {
                ...template,
                set_templates: template.set_templates
                  .filter((setTemplate) => setTemplate.id !== action.payload.setId)
                  .map((setTemplate, position) => ({ ...setTemplate, position })),
              },
        ),
      };
    case "updateTemplate":
      return {
        ...state,
        editorTemplates: state.editorTemplates.map((template) =>
          template.id !== action.payload.templateId
            ? template
            : {
                ...template,
                ...action.payload.updates,
              },
        ),
      };
    case "removeTemplate":
      return {
        ...state,
        editorTemplates: state.editorTemplates.filter(
          (template) => template.id !== action.payload.templateId,
        ),
      };
    case "initializeEmpty":
      if (state.initialSnapshot) {
        return state;
      }
      return {
        ...state,
        initialSnapshot: buildComparableSnapshot(
          initialState.name,
          initialState.description,
          initialState.visibility,
          initialState.author,
          initialState.category,
          initialState.editorTemplates,
        ),
      };
    default:
      return state;
  }
};

export const useRoutineEditor = ({
  availableIntensityUnits,
  routine,
}: {
  availableIntensityUnits: RoutineIntensityUnitOption[];
  routine: Routine | null;
}) => {
  const [state, dispatch] = useReducer(routineEditorReducer, initialState);
  const initializedRoutineRef = useRef<Routine | null>(null);

  const comparableSnapshot = useMemo(
    () =>
      buildComparableSnapshot(
        state.name,
        state.description,
        state.visibility,
        state.author,
        state.category,
        state.editorTemplates,
      ),
    [
      state.author,
      state.category,
      state.description,
      state.editorTemplates,
      state.name,
      state.visibility,
    ],
  );

  const hasUnsavedChanges =
    state.initialSnapshot.length > 0 &&
    comparableSnapshot !== state.initialSnapshot;

  useEffect(() => {
    if (!routine) {
      dispatch({ type: "initializeEmpty" });
      return;
    }

    // A new unit list alone must not replace an unsaved draft.
    if (initializedRoutineRef.current === routine && hasUnsavedChanges) {
      return;
    }
    initializedRoutineRef.current = routine;

    dispatch({
      type: "initialize",
      payload: {
        routine,
        availableIntensityUnits,
      },
    });
  }, [availableIntensityUnits, routine]);

  const hasInvalidTemplates =
    !state.name.trim() ||
    state.editorTemplates.some(
      (template) =>
        template.exercise_type_id == null ||
        template.set_templates.some(
          (setTemplate) => !setTemplate.intensity_unit_id,
        ),
    );

  const addSetToTemplate = useCallback(
    (templateId: string) =>
      dispatch({
        type: "addSetToTemplate",
        payload: { templateId, availableIntensityUnits },
      }),
    [availableIntensityUnits],
  );

  const addPairToTemplate = useCallback(
    (templateId: string) =>
      dispatch({
        type: "addPairToTemplate",
        payload: { templateId, availableIntensityUnits },
      }),
    [availableIntensityUnits],
  );

  const closeExercisePicker = useCallback(
    () => dispatch({ type: "closeExercisePicker" }),
    [],
  );

  const closeUnitPicker = useCallback(
    () => dispatch({ type: "closeUnitPicker" }),
    [],
  );

  const handleExerciseTypeSelected = useCallback(
    (selectedExerciseType: ExerciseType | GuestExerciseType) =>
      dispatch({
        type: "applyExerciseTypeSelection",
        payload: { selectedExerciseType, availableIntensityUnits },
      }),
    [availableIntensityUnits],
  );

  const handleIntensityUnitSelected = useCallback(
    (selectedUnit: IntensityUnit) =>
      dispatch({
        type: "applyIntensityUnitSelection",
        payload: selectedUnit,
      }),
    [],
  );

  const openExercisePicker = useCallback(
    (target: ExercisePickerTarget) =>
      dispatch({ type: "openExercisePicker", payload: target }),
    [],
  );

  const openUnitPicker = useCallback(
    (target: UnitPickerTarget) =>
      dispatch({ type: "openUnitPicker", payload: target }),
    [],
  );

  const removeSetFromTemplate = useCallback(
    (templateId: string, setId: string) =>
      dispatch({
        type: "removeSetFromTemplate",
        payload: { setId, templateId },
      }),
    [],
  );

  const removeTemplate = useCallback(
    (templateId: string) =>
      dispatch({
        type: "removeTemplate",
        payload: { templateId },
      }),
    [],
  );

  const setDescription = useCallback(
    (value: string) => dispatch({ type: "setDescription", payload: value }),
    [],
  );

  const setVisibility = useCallback(
    (value: RoutineVisibility) =>
      dispatch({ type: "setVisibility", payload: value }),
    [],
  );

  const setAuthor = useCallback(
    (value: string) => dispatch({ type: "setAuthor", payload: value }),
    [],
  );

  const setCategory = useCallback(
    (value: string) => dispatch({ type: "setCategory", payload: value }),
    [],
  );

  const setName = useCallback(
    (value: string) => dispatch({ type: "setName", payload: value }),
    [],
  );

  const updateSet = useCallback(
    (templateId: string, setId: string, updates: Partial<RoutineEditorSet>) =>
      dispatch({
        type: "updateSet",
        payload: { setId, templateId, updates },
      }),
    [],
  );

  const updateTemplate = useCallback(
    (templateId: string, updates: Partial<RoutineEditorTemplate>) =>
      dispatch({
        type: "updateTemplate",
        payload: { templateId, updates },
      }),
    [],
  );

  return {
    description: state.description,
    editorTemplates: state.editorTemplates,
    exercisePickerTarget: state.exercisePickerTarget,
    hasInvalidTemplates,
    hasUnsavedChanges,
    name: state.name,
    visibility: state.visibility,
    author: state.author,
    category: state.category,
    unitPickerTarget: state.unitPickerTarget,
    addSetToTemplate,
    addPairToTemplate,
    closeExercisePicker,
    closeUnitPicker,
    handleExerciseTypeSelected,
    handleIntensityUnitSelected,
    openExercisePicker,
    openUnitPicker,
    removeSetFromTemplate,
    removeTemplate,
    setDescription,
    setVisibility,
    setAuthor,
    setCategory,
    setName,
    updateSet,
    updateTemplate,
  };
};
