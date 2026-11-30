import React, { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { BrowserMultiFormatReader, IScannerControls } from "@zxing/browser";

export interface HomeAssistant {
  callApi<T>(method: string, path: string, data?: unknown): Promise<T>;
  config?: { time_zone?: string };
  states?: Record<string, HomeAssistantEntityState>;
}

interface HomeAssistantEntityState {
  state: string;
  last_updated?: string;
  attributes?: Record<string, unknown>;
}

interface Product {
  id: number;
  upc: string | null;
  name: string;
  brand: string | null;
  source: string;
  lookup_status: string;
  serving_size: string | null;
  serving_weight_g: number | null;
  calories: number | null;
  protein_g: number | null;
  carbs_g: number | null;
  fat_g: number | null;
}

interface FoodSearchCandidate {
  source_record_id: string;
  upc: string | null;
  name: string;
  brand: string | null;
  source: "usda" | "open_food_facts";
  country: string | null;
  serving_size: string | null;
  serving_weight_g: number | null;
  calories: number;
  protein_g: number;
  carbs_g: number;
  fat_g: number;
}

type ProviderStatus =
  | "found"
  | "not_found"
  | "unavailable"
  | "not_configured"
  | "not_checked";

interface ProductLookupResult {
  product: Product | null;
  providers: {
    usda: ProviderStatus;
    open_food_facts: ProviderStatus;
  } | null;
}

interface FoodSearchResult {
  candidates: FoodSearchCandidate[];
  providers: {
    usda: ProviderStatus;
    open_food_facts: ProviderStatus;
  };
}

interface Profile {
  id: number;
  display_name: string;
  calorie_target: number;
  protein_target_g: number;
  carbs_target_g: number;
  fat_target_g: number;
  exercise_adjustment_enabled: boolean;
  exercise_burn_entity_id: string | null;
}

type GoalMethod = "calculated" | "manual";
type WeightUnit = "lb" | "kg";

interface WeightGoalData {
  current_weight_kg: number;
  target_weight_kg: number;
  pace_kg_per_week: number;
  method: GoalMethod;
  manual_calorie_target_kcal: number | null;
  age_years: number | null;
  height_cm: number | null;
  sex_parameter: "male" | "female" | null;
  activity_level: number | null;
}

interface WeightGoal {
  id: number;
  goal_domain: "weight" | "protein";
  goal_type: string;
  status: string;
  goal_data: WeightGoalData | ProteinGoalData;
  created_at: string;
}

interface ProteinGoalData {
  weight_basis: "current" | "goal_reference" | "custom";
  weight_kg: number;
  protein_target_g: number;
}

interface WeightCheckIn {
  id: number;
  measured_on: string;
  weight_kg: number;
}

interface WeightGoalPlan {
  method: GoalMethod;
  calorie_target_kcal: number | null;
  duration_days: number;
  estimated_end_date: string;
  projected_weight_kg: number | null;
  model_note: string;
  source: string | null;
}

interface ActiveGoal {
  goal: WeightGoal;
  check_ins: WeightCheckIn[];
  latest_plan: WeightGoalPlan | null;
  plan_error: string | null;
  baseline_maintenance_kcal: number | null;
}

interface CurrentGoals {
  goals: ActiveGoal[];
}

interface ProteinGoalRequest {
  goal_type: "build_muscle" | "retain_muscle";
  weight_basis: "current" | "goal_reference" | "custom";
  weight_kg: number;
  protein_target_g: number | null;
}

interface ProteinGoalPlan {
  goal_type: "build_muscle" | "retain_muscle";
  weight_basis: "current" | "goal_reference" | "custom";
  weight_kg: number;
  formula_g_per_kg: number;
  calculated_target_g: number;
  protein_target_g: number;
  model_note: string;
  source: string;
}

interface WeightGoalRequest {
  current_weight_kg: number;
  target_weight_kg: number;
  pace_kg_per_week: number;
  method: GoalMethod;
  manual_calorie_target_kcal: number | null;
  age_years: number | null;
  height_cm: number | null;
  sex_parameter: "male" | "female" | null;
  activity_level: number | null;
  adult_confirmed: boolean;
  not_pregnant_or_breastfeeding: boolean;
}

interface Meal {
  id: number;
  consumed_at: string;
  amount_mode: "servings" | "grams" | "ounces";
  amount: number;
  calories: number;
  protein_g: number;
  carbs_g: number;
  fat_g: number;
  product: Product;
}

interface Totals {
  date: string;
  calories: number;
  protein_g: number;
  carbs_g: number;
  fat_g: number;
  profile: Profile;
}

interface TrackerProps {
  hass: HomeAssistant;
}

function toggleHomeAssistantMenu(event: React.MouseEvent<HTMLButtonElement>): void {
  event.currentTarget.dispatchEvent(
    new CustomEvent("hass-toggle-menu", { bubbles: true, composed: true }),
  );
}

const zonedParts = (value: Date, timeZone?: string): Record<string, string> => {
  const formatter = new Intl.DateTimeFormat("en-CA", {
    ...(timeZone ? { timeZone } : {}),
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  });
  return Object.fromEntries(
    formatter.formatToParts(value).map(({ type, value: part }) => [type, part]),
  );
};

const todayLocal = (timeZone?: string): string => {
  const parts = zonedParts(new Date(), timeZone);
  return `${parts.year}-${parts.month}-${parts.day}`;
};

const dateInTimeZone = (value: Date, timeZone?: string): string => {
  const parts = zonedParts(value, timeZone);
  return `${parts.year}-${parts.month}-${parts.day}`;
};

const localDateTime = (value = new Date(), timeZone?: string): string => {
  const parts = zonedParts(value, timeZone);
  return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}`;
};

const localDateTimeToIso = (value: string, timeZone?: string): string => {
  if (!timeZone) return new Date(value).toISOString();
  const [datePart, timePart] = value.split("T");
  const [year, month, day] = (datePart ?? "").split("-").map(Number);
  const [hour, minute] = (timePart ?? "").split(":").map(Number);
  const expected = Date.UTC(
    year ?? 0,
    (month ?? 1) - 1,
    day ?? 1,
    hour ?? 0,
    minute ?? 0,
  );
  let guess = expected;
  for (let attempt = 0; attempt < 2; attempt += 1) {
    const parts = zonedParts(new Date(guess), timeZone);
    const observed = Date.UTC(
      Number(parts.year),
      Number(parts.month) - 1,
      Number(parts.day),
      Number(parts.hour),
      Number(parts.minute),
    );
    guess += expected - observed;
  }
  return new Date(guess).toISOString();
};

const nextCalendarDate = (date: string): string => {
  const next = new Date(`${date}T00:00:00Z`);
  next.setUTCDate(next.getUTCDate() + 1);
  return next.toISOString().slice(0, 10);
};

const fractionOfLocalDayElapsed = (date: string, timeZone?: string): number => {
  const start = new Date(localDateTimeToIso(`${date}T00:00`, timeZone)).getTime();
  const end = new Date(
    localDateTimeToIso(`${nextCalendarDate(date)}T00:00`, timeZone),
  ).getTime();
  if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) return 0;
  return Math.min(1, Math.max(0, (Date.now() - start) / (end - start)));
};

const isCumulativeKcalSensor = (
  entityId: string,
  entity: HomeAssistantEntityState | undefined,
): boolean => {
  const attributes = entity?.attributes;
  return (
    entityId.startsWith("sensor.") &&
    attributes?.device_class === "energy" &&
    attributes.unit_of_measurement === "kcal" &&
    (attributes.state_class === "total" || attributes.state_class === "total_increasing")
  );
};

const sensorReadingDate = (
  entity: HomeAssistantEntityState,
  timeZone?: string,
): string | null => {
  const timestamps = [
    entity.attributes?.endTime,
    entity.attributes?.last_reset,
    entity.last_updated,
  ];
  for (const timestamp of timestamps) {
    if (typeof timestamp !== "string") continue;
    const instant = new Date(timestamp);
    if (Number.isFinite(instant.getTime())) return dateInTimeZone(instant, timeZone);
  }
  return null;
};

const api = <T,>(
  hass: HomeAssistant,
  method: string,
  path: string,
  data?: unknown,
): Promise<T> => hass.callApi<T>(method, `calorie_tracker/api/v1/${path}`, data);

const metric = (value: number): string => Math.round(value).toLocaleString();
const kilogramsPerPound = 2.2046226218;

const displayWeight = (weightKg: number, unit: WeightUnit): string =>
  `${(unit === "lb" ? weightKg * kilogramsPerPound : weightKg).toFixed(1)} ${unit}`;

const parseWeight = (value: string, unit: WeightUnit): number =>
  Number(value) / (unit === "lb" ? kilogramsPerPound : 1);

const providerStatusLabel: Record<ProviderStatus, string> = {
  found: "Match found",
  not_found: "Not found",
  unavailable: "Unavailable",
  not_configured: "Key not configured",
  not_checked: "Not checked",
};

function NutritionLine({
  product,
}: {
  product: Pick<Product, "calories" | "protein_g" | "carbs_g" | "fat_g">;
}): React.ReactElement {
  const value = (fact: number | null): string => (fact === null ? "—" : metric(fact));
  return (
    <p className="nutrition-line">
      {value(product.calories)} kcal · P {value(product.protein_g)}g · C{" "}
      {value(product.carbs_g)}g · F {value(product.fat_g)}g
    </p>
  );
}

export function CalorieTrackerApp({ hass }: TrackerProps): React.ReactElement {
  const [date, setDate] = useState(() => todayLocal(hass.config?.time_zone));
  const [profile, setProfile] = useState<Profile | null>(null);
  const [totals, setTotals] = useState<Totals | null>(null);
  const [meals, setMeals] = useState<Meal[]>([]);
  const [products, setProducts] = useState<Product[]>([]);
  const [selected, setSelected] = useState<Product | null>(null);
  const [editingProduct, setEditingProduct] = useState(false);
  const [query, setQuery] = useState("");
  const [foodQuery, setFoodQuery] = useState("");
  const [foodCandidates, setFoodCandidates] = useState<FoodSearchCandidate[]>([]);
  const [foodSearchProviders, setFoodSearchProviders] =
    useState<FoodSearchResult["providers"] | null>(null);
  const [foodSearchMessage, setFoodSearchMessage] = useState("");
  const [foodSearchBusy, setFoodSearchBusy] = useState(false);
  const [amountMode, setAmountMode] = useState<"servings" | "grams" | "ounces">("servings");
  const [amount, setAmount] = useState("1");
  const [consumedAt, setConsumedAt] = useState(() =>
    localDateTime(new Date(), hass.config?.time_zone),
  );
  const [upc, setUpc] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [lookupProviders, setLookupProviders] = useState<ProductLookupResult["providers"]>(null);
  const [scanSuccess, setScanSuccess] = useState(false);
  const [scannerOpen, setScannerOpen] = useState(false);
  const [labelOpen, setLabelOpen] = useState(false);
  const [targetsOpen, setTargetsOpen] = useState(false);
  const [currentGoal, setCurrentGoal] = useState<CurrentGoals | null>(null);
  const [goalOpen, setGoalOpen] = useState(false);
  const [proteinGoalOpen, setProteinGoalOpen] = useState(false);
  const [goalMethod, setGoalMethod] = useState<GoalMethod>("calculated");
  const [goalWeightUnit, setGoalWeightUnit] = useState<WeightUnit>("lb");
  const [goalPreview, setGoalPreview] = useState<WeightGoalPlan | null>(null);
  const [goalDraft, setGoalDraft] = useState<WeightGoalRequest | null>(null);
  const [proteinGoalPreview, setProteinGoalPreview] = useState<ProteinGoalPlan | null>(null);
  const [proteinGoalDraft, setProteinGoalDraft] = useState<ProteinGoalRequest | null>(null);
  const [proteinTargetDraft, setProteinTargetDraft] = useState("");
  const [goalMessage, setGoalMessage] = useState("");
  const [goalBusy, setGoalBusy] = useState(false);
  const [checkInWeight, setCheckInWeight] = useState("");
  const goalFormRef = useRef<HTMLFormElement | null>(null);
  const proteinGoalFormRef = useRef<HTMLFormElement | null>(null);

  const changeWeightUnit = (unit: WeightUnit): void => {
    if (unit === goalWeightUnit) return;
    const convert = (value: number): number =>
      unit === "lb" ? value * kilogramsPerPound : value / kilogramsPerPound;
    if (goalFormRef.current) {
      for (const name of ["current_weight", "target_weight", "pace", "protein_weight"]) {
        const input = goalFormRef.current.elements.namedItem(name);
        if (input instanceof HTMLInputElement && input.value) {
          input.value = convert(Number(input.value)).toFixed(1);
        }
      }
    }
    if (proteinGoalFormRef.current) {
      const input = proteinGoalFormRef.current.elements.namedItem("protein_weight");
      if (input instanceof HTMLInputElement && input.value) {
        input.value = convert(Number(input.value)).toFixed(1);
      }
    }
    if (checkInWeight) setCheckInWeight(convert(Number(checkInWeight)).toFixed(1));
    setGoalWeightUnit(unit);
    setGoalPreview(null);
    setGoalDraft(null);
  };

  const reload = useCallback(async () => {
    try {
      const [currentProfile, dayTotals, dayMeals, catalog] = await Promise.all([
        api<Profile>(hass, "GET", "me"),
        api<Totals>(hass, "GET", `totals?date=${date}`),
        api<Meal[]>(hass, "GET", `meals?date=${date}`),
        api<Product[]>(hass, "GET", `products?q=${encodeURIComponent(query)}`),
      ]);
      setProfile(currentProfile);
      setTotals(dayTotals);
      setMeals(dayMeals);
      setProducts(catalog);
      try {
        setCurrentGoal(await api<CurrentGoals>(hass, "GET", "goals/current"));
      } catch {
        // Keep the rest of the tracker usable during a staged backend update.
        setCurrentGoal(null);
      }
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Could not load tracker data.");
    }
  }, [date, hass, query]);

  useEffect(() => {
    void reload();
  }, [reload]);

  const lookup = useCallback(
    async (barcode: string, refresh = false, cameraScan = false) => {
      setBusy(true);
      setMessage("Looking up product…");
      setLookupProviders(null);
      setScanSuccess(false);
      try {
        const lookupPath =
          `products/lookup?upc=${encodeURIComponent(barcode)}${refresh ? "&refresh=true" : ""}`;
        let result: ProductLookupResult;
        try {
          result = await api<ProductLookupResult>(
            hass,
            "GET",
            `products/lookup/details?upc=${encodeURIComponent(barcode)}${refresh ? "&refresh=true" : ""}`,
          );
        } catch {
          // Keep this frontend usable with an older add-on during staged updates.
          const legacyProduct = await api<Product | null>(hass, "GET", lookupPath);
          result = { product: legacyProduct, providers: null };
        }
        if (!result.product) {
          setSelected(null);
          setEditingProduct(false);
          setUpc(barcode);
          setLookupProviders(result.providers);
          setMessage(
            result.providers
              ? "No product result. Check each source below, then retry or scan the nutrition label."
              : "This cached miss has no source details. Retry the lookup to check both providers.",
          );
        } else {
          setSelected(result.product);
          setEditingProduct(false);
          setUpc(barcode);
          setAmount("1");
          setAmountMode("servings");
          setLookupProviders(null);
          setMessage(`Found via ${result.product.source.replaceAll("_", " ")}. Review before logging.`);
          if (cameraScan) {
            try {
              if (typeof navigator.vibrate === "function") navigator.vibrate(70);
            } catch {
              // Haptics may be unavailable or blocked in an embedded browser.
            }
            setScanSuccess(true);
          }
        }
      } catch (error) {
        setMessage(error instanceof Error ? error.message : "Product lookup failed.");
      } finally {
        setBusy(false);
        setScannerOpen(false);
      }
    },
    [hass],
  );

  useEffect(() => {
    if (!scanSuccess) return;
    const timeout = window.setTimeout(() => setScanSuccess(false), 900);
    return () => window.clearTimeout(timeout);
  }, [scanSuccess]);

  const submitUpc = (event: FormEvent<HTMLFormElement>): void => {
    event.preventDefault();
    if (/^\d{8,14}$/.test(upc.trim())) void lookup(upc.trim());
    else setMessage("Enter a UPC with 8–14 digits.");
  };

  const searchFoods = async (event: FormEvent<HTMLFormElement>): Promise<void> => {
    event.preventDefault();
    const searchTerm = foodQuery.trim();
    if (searchTerm.length < 2) {
      setFoodSearchMessage("Enter at least two characters to search.");
      return;
    }
    setFoodSearchBusy(true);
    setFoodSearchMessage("");
    setFoodCandidates([]);
    setFoodSearchProviders(null);
    try {
      const result = await api<FoodSearchResult>(hass, "POST", "products/search", {
        query: searchTerm,
      });
      setFoodCandidates(result.candidates);
      setFoodSearchProviders(result.providers);
      setFoodSearchMessage(
        result.candidates.length
          ? `${result.candidates.length} database result${result.candidates.length === 1 ? "" : "s"}. Choose one to review its serving.`
          : "No complete nutrition records found. Try another food name.",
      );
    } catch (error) {
      setFoodSearchMessage(error instanceof Error ? error.message : "Food search failed.");
    } finally {
      setFoodSearchBusy(false);
    }
  };

  const selectFoodCandidate = async (candidate: FoodSearchCandidate): Promise<void> => {
    setBusy(true);
    try {
      const product = await api<Product>(hass, "POST", "products/search/select", candidate);
      setSelected(product);
      setEditingProduct(false);
      setUpc(product.upc ?? "");
      setAmount("1");
      setAmountMode("servings");
      setFoodCandidates([]);
      setFoodSearchMessage("");
      setFoodSearchProviders(null);
      setMessage(
        `Selected ${product.source.replaceAll("_", " ")}. Default serving: ${product.serving_size || "1 serving"}. Review the portion before logging.`,
      );
      await reload();
    } catch (error) {
      setFoodSearchMessage(
        error instanceof Error ? error.message : "Could not select this database food.",
      );
    } finally {
      setBusy(false);
    }
  };

  const onBarcodeScan = useCallback(
    (code: string) => {
      void lookup(code, false, true);
    },
    [lookup],
  );

  const addMeal = async (): Promise<void> => {
    if (!selected) return;
    setBusy(true);
    try {
      await api<Meal>(hass, "POST", "meals", {
        product_id: selected.id,
        consumed_at: localDateTimeToIso(consumedAt, hass.config?.time_zone),
        amount_mode: amountMode,
        amount: Number(amount),
      });
      setSelected(null);
      setUpc("");
      setMessage("Meal logged.");
      await reload();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Could not log meal.");
    } finally {
      setBusy(false);
    }
  };

  const saveOcrProduct = async (facts: OcrFacts): Promise<void> => {
    try {
      const product = await api<Product>(hass, "POST", "products", {
        upc: upc || null,
        name: facts.name || `Scanned food ${new Date().toLocaleDateString()}`,
        source: "label",
        serving_size: facts.servingSize || null,
        serving_weight_g: facts.servingWeightG,
        calories: facts.calories,
        protein_g: facts.protein,
        carbs_g: facts.carbs,
        fat_g: facts.fat,
      });
      setSelected(product);
      setEditingProduct(false);
      setLabelOpen(false);
      setMessage("Label facts extracted locally. Review and confirm the product.");
      await reload();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Could not save label facts.");
    }
  };

  const saveTargets = async (event: FormEvent<HTMLFormElement>): Promise<void> => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    try {
      const updated = await api<Profile>(hass, "PUT", "me/targets", {
        calorie_target: Number(data.get("calories")),
        protein_target_g: Number(data.get("protein")),
        carbs_target_g: Number(data.get("carbs")),
        fat_target_g: Number(data.get("fat")),
        exercise_adjustment_enabled: data.get("exercise_adjustment_enabled") === "on",
        exercise_burn_entity_id:
          String(data.get("exercise_burn_entity_id") ?? "") || null,
      });
      setProfile(updated);
      setTargetsOpen(false);
      await reload();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Could not save targets.");
    }
  };

  const goalRequestFromForm = (): WeightGoalRequest | null => {
    const form = goalFormRef.current;
    if (!form || !form.reportValidity()) return null;
    const data = new FormData(form);
    const weight = (name: string): number =>
      parseWeight(String(data.get(name) ?? ""), goalWeightUnit);
    return {
      current_weight_kg: weight("current_weight"),
      target_weight_kg: weight("target_weight"),
      pace_kg_per_week: weight("pace"),
      method: goalMethod,
      manual_calorie_target_kcal:
        goalMethod === "manual" ? Number(data.get("manual_calories")) : null,
      age_years: goalMethod === "calculated" ? Number(data.get("age_years")) : null,
      height_cm: goalMethod === "calculated" ? Number(data.get("height_cm")) : null,
      sex_parameter:
        goalMethod === "calculated"
          ? (String(data.get("sex_parameter")) as "male" | "female")
          : null,
      activity_level: goalMethod === "calculated" ? Number(data.get("activity_level")) : null,
      adult_confirmed: data.get("adult_confirmed") === "on",
      not_pregnant_or_breastfeeding: data.get("not_pregnant_or_breastfeeding") === "on",
    };
  };

  const previewGoal = async (event: FormEvent<HTMLFormElement>): Promise<void> => {
    event.preventDefault();
    const payload = goalRequestFromForm();
    if (!payload) return;
    setGoalBusy(true);
    setGoalMessage("");
    try {
      const preview = await api<WeightGoalPlan>(hass, "POST", "goals/preview", payload);
      setGoalDraft(payload);
      setGoalPreview(preview);
    } catch (error) {
      setGoalPreview(null);
      setGoalDraft(null);
      setGoalMessage(error instanceof Error ? error.message : "Could not calculate this plan.");
    } finally {
      setGoalBusy(false);
    }
  };

  const createGoal = async (): Promise<void> => {
    if (!goalDraft || !goalPreview) return;
    setGoalBusy(true);
    try {
      await api<WeightGoal>(hass, "POST", "goals", goalDraft);
      setGoalOpen(false);
      setGoalPreview(null);
      setGoalDraft(null);
      setGoalMessage(
        "Weight-loss goal saved. Its calorie target is now active; your saved daily targets are preserved.",
      );
      await reload();
    } catch (error) {
      setGoalMessage(error instanceof Error ? error.message : "Could not save this goal.");
    } finally {
      setGoalBusy(false);
    }
  };

  const proteinGoalRequestFromForm = (): ProteinGoalRequest | null => {
    const form = proteinGoalFormRef.current;
    if (!form || !form.reportValidity()) return null;
    const data = new FormData(form);
    return {
      goal_type: String(data.get("protein_goal_type")) as ProteinGoalRequest["goal_type"],
      weight_basis: String(data.get("weight_basis")) as ProteinGoalRequest["weight_basis"],
      weight_kg: parseWeight(String(data.get("protein_weight") ?? ""), goalWeightUnit),
      protein_target_g: null,
    };
  };

  const previewProteinGoal = async (event: FormEvent<HTMLFormElement>): Promise<void> => {
    event.preventDefault();
    const payload = proteinGoalRequestFromForm();
    if (!payload) return;
    setGoalBusy(true);
    setGoalMessage("");
    try {
      const preview = await api<ProteinGoalPlan>(
        hass,
        "POST",
        "goals/protein/preview",
        payload,
      );
      setProteinGoalDraft(payload);
      setProteinGoalPreview(preview);
      setProteinTargetDraft(String(preview.protein_target_g));
    } catch (error) {
      setProteinGoalPreview(null);
      setProteinGoalDraft(null);
      setGoalMessage(
        error instanceof Error ? error.message : "Could not calculate this protein target.",
      );
    } finally {
      setGoalBusy(false);
    }
  };

  const createProteinGoal = async (): Promise<void> => {
    if (!proteinGoalDraft || !proteinGoalPreview) return;
    const target = Number(proteinTargetDraft);
    if (!Number.isFinite(target) || target <= 0) {
      setGoalMessage("Enter a positive daily protein target.");
      return;
    }
    setGoalBusy(true);
    try {
      await api<WeightGoal>(hass, "POST", "goals/protein", {
        ...proteinGoalDraft,
        protein_target_g: target,
      });
      setProteinGoalOpen(false);
      setProteinGoalPreview(null);
      setProteinGoalDraft(null);
      setProteinTargetDraft("");
      setGoalMessage(
        "Protein goal saved. It now supplies your daily protein target; your saved target is preserved.",
      );
      await reload();
    } catch (error) {
      setGoalMessage(error instanceof Error ? error.message : "Could not save this protein goal.");
    } finally {
      setGoalBusy(false);
    }
  };

  const saveWeightCheckIn = async (event: FormEvent<HTMLFormElement>): Promise<void> => {
    event.preventDefault();
    if (!checkInWeight.trim()) return;
    const weightGoal = currentGoal?.goals.find(
      ({ goal }) => goal.goal_domain === "weight" && goal.goal_type === "weight_loss",
    );
    if (!weightGoal) return;
    setGoalBusy(true);
    try {
      await api<WeightCheckIn>(
        hass,
        "PUT",
        `goals/${weightGoal.goal.id}/check-ins`,
        {
          measured_on: todayLocal(hass.config?.time_zone),
          weight_kg: parseWeight(checkInWeight, goalWeightUnit),
        },
      );
      setCheckInWeight("");
      setGoalMessage(
        "Weight check-in saved. The goal’s latest calorie target now guides your budget.",
      );
      await reload();
    } catch (error) {
      setGoalMessage(error instanceof Error ? error.message : "Could not save your check-in.");
    } finally {
      setGoalBusy(false);
    }
  };

  const cancelGoal = async (goalId: number): Promise<void> => {
    if (!window.confirm("Cancel this goal? Its history and weigh-ins will be kept.")) return;
    setGoalBusy(true);
    try {
      await api<WeightGoal>(hass, "DELETE", `goals/${goalId}`);
      setGoalMessage("Goal cancelled. You can create another goal now.");
      await reload();
    } catch (error) {
      setGoalMessage(error instanceof Error ? error.message : "Could not cancel this goal.");
    } finally {
      setGoalBusy(false);
    }
  };

  const completeGoal = async (goalId: number): Promise<void> => {
    if (!window.confirm("Mark this goal complete? Its history and weigh-ins will be kept.")) return;
    setGoalBusy(true);
    try {
      await api<WeightGoal>(hass, "POST", `goals/${goalId}/complete`);
      setGoalMessage("Goal completed. You can create another goal now.");
      await reload();
    } catch (error) {
      setGoalMessage(error instanceof Error ? error.message : "Could not complete this goal.");
    } finally {
      setGoalBusy(false);
    }
  };

  const saveProductFacts = async (event: FormEvent<HTMLFormElement>): Promise<void> => {
    event.preventDefault();
    if (!selected) return;
    const data = new FormData(event.currentTarget);
    const optionalNumber = (key: string): number | null => {
      const value = String(data.get(key) ?? "").trim();
      return value ? Number(value) : null;
    };
    try {
      const updated = await api<Product>(hass, "PATCH", `products/${selected.id}`, {
        name: String(data.get("product_name") ?? selected.name).trim(),
        brand: String(data.get("brand") ?? "").trim() || null,
        serving_size: String(data.get("serving_size") ?? "").trim() || null,
        serving_weight_g: optionalNumber("serving_weight_g"),
        calories: optionalNumber("calories"),
        protein_g: optionalNumber("protein_g"),
        carbs_g: optionalNumber("carbs_g"),
        fat_g: optionalNumber("fat_g"),
      });
      setSelected(updated);
      setEditingProduct(false);
      setMessage("Product facts saved to your catalog.");
      await reload();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Could not update product facts.");
    }
  };

  const selectProduct = (product: Product): void => {
    setSelected(product);
    setEditingProduct(false);
    setUpc(product.upc ?? "");
    setAmount("1");
    setAmountMode("servings");
    setConsumedAt(localDateTime(new Date(), hass.config?.time_zone));
  };

  const editMeal = async (meal: Meal): Promise<void> => {
    const nextAmount = window.prompt("Amount consumed:", String(meal.amount));
    if (nextAmount === null || !Number.isFinite(Number(nextAmount)) || Number(nextAmount) <= 0) return;
    const nextTime = window.prompt(
      "Local date and time (YYYY-MM-DDTHH:mm):",
      localDateTime(new Date(meal.consumed_at), hass.config?.time_zone),
    );
    if (nextTime === null) return;
    await api(hass, "PATCH", `meals/${meal.id}`, {
      amount: Number(nextAmount),
      consumed_at: localDateTimeToIso(nextTime, hass.config?.time_zone),
    });
    await reload();
  };

  const deleteMeal = async (meal: Meal): Promise<void> => {
    if (!window.confirm(`Delete ${meal.product.name} from this day?`)) return;
    await api(hass, "DELETE", `meals/${meal.id}`);
    await reload();
  };

  const activeWeightEntry = currentGoal?.goals.find(
    ({ goal }) => goal.goal_domain === "weight" && goal.goal_type === "weight_loss",
  ) ?? null;
  const activeWeightGoal = activeWeightEntry?.goal ?? null;
  const activeGoalData = activeWeightGoal?.goal_data as WeightGoalData | undefined;
  const activeProteinEntry =
    currentGoal?.goals.find(({ goal }) => goal.goal_domain === "protein") ?? null;
  const activeProteinGoal = activeProteinEntry?.goal ?? null;
  const activeProteinData = activeProteinGoal?.goal_data as ProteinGoalData | undefined;
  const effectiveProteinTarget =
    activeProteinData?.protein_target_g ?? profile?.protein_target_g ?? 0;
  const exerciseBurnSensors = Object.entries(hass.states ?? {})
    .filter(([entityId, entity]) => isCumulativeKcalSensor(entityId, entity))
    .map(([entityId, entity]) => ({
      entityId,
      label:
        typeof entity.attributes?.friendly_name === "string"
          ? entity.attributes.friendly_name
          : entityId,
    }))
    .sort((left, right) => left.label.localeCompare(right.label));
  const selectedBurnEntityId = profile?.exercise_burn_entity_id ?? "";
  const selectedBurnEntity = selectedBurnEntityId
    ? hass.states?.[selectedBurnEntityId]
    : undefined;
  if (
    selectedBurnEntityId &&
    !exerciseBurnSensors.some(({ entityId }) => entityId === selectedBurnEntityId)
  ) {
    exerciseBurnSensors.push({
      entityId: selectedBurnEntityId,
      label: `${selectedBurnEntityId} (not currently a cumulative kcal sensor)`,
    });
  }

  let exerciseBonusKcal = 0;
  let exerciseAdjustmentNote: string | null = null;
  if (profile?.exercise_adjustment_enabled) {
    if (date !== todayLocal(hass.config?.time_zone)) {
      exerciseAdjustmentNote = "Exercise adjustment is available for today only.";
    } else if (
      !activeWeightGoal ||
      activeGoalData?.method !== "calculated" ||
      activeWeightEntry?.baseline_maintenance_kcal == null
    ) {
      exerciseAdjustmentNote =
        "Exercise adjustment needs an active calculated weight-loss goal.";
    } else if (!selectedBurnEntityId) {
      exerciseAdjustmentNote = "Choose a cumulative daily-total sensor in Daily targets.";
    } else if (!isCumulativeKcalSensor(selectedBurnEntityId, selectedBurnEntity)) {
      exerciseAdjustmentNote =
        "The selected sensor is unavailable or does not report a cumulative kcal total.";
    } else {
      const burnedKcal = Number(selectedBurnEntity?.state);
      if (!Number.isFinite(burnedKcal) || burnedKcal < 0) {
        exerciseAdjustmentNote = "The selected sensor has no numeric reading.";
      } else if (
        !selectedBurnEntity ||
        sensorReadingDate(selectedBurnEntity, hass.config?.time_zone) !== date
      ) {
        exerciseAdjustmentNote =
          "The selected sensor has no current-day reading; using the base budget.";
      } else {
        const expectedBurnSoFar =
          activeWeightEntry.baseline_maintenance_kcal *
          fractionOfLocalDayElapsed(date, hass.config?.time_zone);
        exerciseBonusKcal = Math.min(
          300,
          Math.max(0, burnedKcal - expectedBurnSoFar) * 0.5,
        );
      }
    }
  }
  const activeGoalCalorieTarget =
    activeWeightGoal && activeWeightEntry?.latest_plan?.calorie_target_kcal != null
      ? activeWeightEntry.latest_plan.calorie_target_kcal
      : null;
  const calorieBudget =
    (activeGoalCalorieTarget ?? profile?.calorie_target ?? 0) + exerciseBonusKcal;

  const progress = useMemo(() => {
    if (!totals || !profile) return [0, 0, 0, 0];
    return [
      (totals.calories / calorieBudget) * 100,
      (totals.protein_g / effectiveProteinTarget) * 100,
      (totals.carbs_g / profile.carbs_target_g) * 100,
      (totals.fat_g / profile.fat_target_g) * 100,
    ].map((value) => Math.min(100, Math.max(0, value)));
  }, [calorieBudget, effectiveProteinTarget, profile, totals]);
  const caloriesRemaining = Math.max(
    0,
    calorieBudget - (totals?.calories ?? 0),
  );
  const nutritionComplete =
    selected !== null &&
    selected.calories !== null &&
    selected.protein_g !== null &&
    selected.carbs_g !== null &&
    selected.fat_g !== null;
  const currentGoalWeightKg =
    activeWeightEntry?.check_ins[0]?.weight_kg ?? activeGoalData?.current_weight_kg ?? null;
  const referenceGoalWeightKg = activeGoalData?.target_weight_kg ?? null;
  const goalProgress = activeGoalData && currentGoalWeightKg !== null
    ? Math.min(
        100,
        Math.max(
          0,
          ((activeGoalData.current_weight_kg - currentGoalWeightKg) /
            (activeGoalData.current_weight_kg - activeGoalData.target_weight_kg)) *
            100,
        ),
      )
    : 0;

  return (
    <main className="tracker">
      <header className="topbar">
        <div className="topbar-left">
          <button className="icon-button ha-menu-button" onClick={toggleHomeAssistantMenu} aria-label="Open Home Assistant menu">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16" /></svg>
          </button>
          <div className="brand-lockup">
            <span className="brand-mark" aria-hidden="true">
              <svg viewBox="0 0 24 24"><path d="M19.8 4.2C12.9 4.4 7.4 5.8 5 9.7c-1.5 2.5-.6 5.7 1.8 6.7 2.3 1 4.8-.4 5.8-2.6.9-1.9 2.5-4.7 7.2-8.4ZM5.2 20c2.4-4.8 5.7-8.2 10.1-10.6" /></svg>
            </span>
            <span className="brand-name">NOURISH</span>
          </div>
        </div>
        <button className="icon-button" onClick={() => setTargetsOpen(true)} aria-label="Edit daily targets">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 8.5a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7Z" /><path d="m19.4 13.5 1.1.8-1.1 1.9-1.3-.5a7.8 7.8 0 0 1-1.5.9l-.2 1.4h-2.2l-.3-1.4a7.8 7.8 0 0 1-1.7 0l-.8 1.2-1.9-1.1.5-1.3a7.8 7.8 0 0 1-.9-1.5l-1.4-.2v-2.2l1.4-.3a7.8 7.8 0 0 1 0-1.7L6 8.7l1.1-1.9 1.3.5a7.8 7.8 0 0 1 1.5-.9l.2-1.4h2.2l.3 1.4a7.8 7.8 0 0 1 1.7 0l.8-1.2L17 6.3l-.5 1.3a7.8 7.8 0 0 1 .9 1.5l1.4.2v2.2l-1.4.3a7.8 7.8 0 0 1 0 1.7Z" /></svg>
        </button>
      </header>

      <section className="page-intro">
        <p className="eyebrow">YOUR DAILY CHECK-IN</p>
        <h1>Today</h1>
        <p className="intro-copy">A little awareness goes a long way, {profile?.display_name ?? "there"}.</p>
      </section>

      {activeWeightGoal && activeGoalData && activeWeightEntry && (
        <section className="goal-card" aria-label="Weight goal">
          <div className="section-heading">
            <div>
              <p className="eyebrow">WEIGHT GOAL · ACTIVE</p>
              <h2>Weight loss</h2>
              <p className="muted">
                {displayWeight(activeGoalData.current_weight_kg, goalWeightUnit)} to{" "}
                {displayWeight(activeGoalData.target_weight_kg, goalWeightUnit)} · about{" "}
                {(activeGoalData.pace_kg_per_week *
                  (goalWeightUnit === "lb" ? kilogramsPerPound : 1)).toFixed(1)}{" "}
                {goalWeightUnit}/week
              </p>
            </div>
            <div className="goal-actions">
              <button
                className="text-button"
                type="button"
                onClick={() => void completeGoal(activeWeightGoal.id)}
                disabled={goalBusy}
              >
                Complete
              </button>
              <button
                className="text-button"
                type="button"
                onClick={() => void cancelGoal(activeWeightGoal.id)}
                disabled={goalBusy}
              >
                Cancel
              </button>
            </div>
          </div>
          <div className="goal-progress-label">
            <span>Progress toward your target</span>
            <strong>
              {currentGoalWeightKg === null
                ? "No check-in yet"
                : displayWeight(currentGoalWeightKg, goalWeightUnit)}
            </strong>
          </div>
          <div className="goal-progress-track" aria-label={`${Math.round(goalProgress)}% complete`}>
            <div className="goal-progress-fill" style={{ width: `${goalProgress}%` }} />
          </div>
          {activeWeightEntry.plan_error && (
            <p className="goal-warning" role="status">{activeWeightEntry.plan_error}</p>
          )}
          {activeWeightEntry.latest_plan && (
            <div className="goal-plan">
              <div>
                <p className="eyebrow">CALORIE BUDGET WHILE GOAL IS ACTIVE</p>
                {activeWeightEntry.latest_plan.calorie_target_kcal !== null && (
                  <strong className="goal-calorie-number">
                    {metric(activeWeightEntry.latest_plan.calorie_target_kcal)} kcal/day
                  </strong>
                )}
                {activeWeightEntry.latest_plan.calorie_target_kcal !== null && (
                  <p className="muted">
                    This goal target is the active calorie budget. Your saved daily calorie target
                    returns when the goal ends; protein and other macro targets stay as set unless
                    a Protein goal is active.
                  </p>
                )}
                <p className="muted">
                  Pace schedule ends around{" "}
                  {new Intl.DateTimeFormat(undefined, { dateStyle: "medium" }).format(
                    new Date(`${activeWeightEntry.latest_plan.estimated_end_date}T12:00:00`),
                  )}
                  . This is an estimate, not a promise.
                </p>
              </div>
              <p className="goal-model-note">
                {activeWeightEntry.latest_plan.model_note}
                {activeWeightEntry.latest_plan.source && (
                  <>
                    {" "}
                    <a
                      href="https://pubmed.ncbi.nlm.nih.gov/21872751/"
                      target="_blank"
                      rel="noreferrer"
                    >
                      Research
                    </a>
                  </>
                )}
              </p>
            </div>
          )}
          <form className="checkin-form" onSubmit={(event) => void saveWeightCheckIn(event)}>
            <label>
              Weekly weight check-in
              <span className="checkin-input-row">
                <input
                  type="number"
                  min="1"
                  max="1100"
                  step="0.1"
                  inputMode="decimal"
                  value={checkInWeight}
                  onChange={(event) => setCheckInWeight(event.target.value)}
                  placeholder="Weight"
                  required
                />
                <select
                  value={goalWeightUnit}
                  onChange={(event) => changeWeightUnit(event.target.value as WeightUnit)}
                  aria-label="Weight unit"
                >
                  <option value="lb">lb</option>
                  <option value="kg">kg</option>
                </select>
                <button className="secondary-button" type="submit" disabled={goalBusy}>
                  Save
                </button>
              </span>
            </label>
          </form>
          {activeWeightEntry.check_ins.length > 0 && (
            <ul className="checkin-list" aria-label="Recent weight check-ins">
              {activeWeightEntry.check_ins.slice(0, 4).map((checkIn) => (
                <li key={checkIn.id}>
                  <span>
                    {new Intl.DateTimeFormat(undefined, { dateStyle: "medium" }).format(
                      new Date(`${checkIn.measured_on}T12:00:00`),
                    )}
                  </span>
                  <strong>{displayWeight(checkIn.weight_kg, goalWeightUnit)}</strong>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}

      {activeProteinGoal && activeProteinData && (
        <section className="goal-card" aria-label="Protein goal">
          <div className="section-heading">
            <div>
              <p className="eyebrow">PROTEIN GOAL · ACTIVE</p>
              <h2>
                {activeProteinGoal.goal_type === "build_muscle"
                  ? "Build muscle"
                  : "Retain muscle"}
              </h2>
            </div>
            <div className="goal-actions">
              <button
                className="text-button"
                type="button"
                onClick={() => void completeGoal(activeProteinGoal.id)}
                disabled={goalBusy}
              >
                Complete
              </button>
              <button
                className="text-button"
                type="button"
                onClick={() => void cancelGoal(activeProteinGoal.id)}
                disabled={goalBusy}
              >
                Cancel
              </button>
            </div>
          </div>
          <div className="goal-plan">
            <div>
              <p className="eyebrow">DAILY PROTEIN SUPPORT TARGET</p>
              <strong className="goal-calorie-number">
                {metric(activeProteinData.protein_target_g)} g/day
              </strong>
              <p className="muted">
                Based on {metric(activeProteinData.weight_kg)} kg (
                {activeProteinData.weight_basis.replace("_", " ")} weight) at 1.6 g/kg/day.
                This tracks protein intake only; it does not measure or guarantee muscle change.
              </p>
            </div>
          </div>
        </section>
      )}

      {currentGoal && (
        <section className="goal-card" aria-label="Goal setup">
          <p className="eyebrow">GOALS</p>
          <h2>Your goals</h2>
          <p className="muted">
            One Weight goal and one Protein goal can run together. Saved daily targets return when
            their goal ends.
          </p>
          <div className="goal-start-actions">
            {!activeWeightGoal && (
              <button
                className="primary-button"
                type="button"
                onClick={() => {
                  setGoalMethod("calculated");
                  setGoalWeightUnit("lb");
                  setGoalPreview(null);
                  setGoalDraft(null);
                  setGoalMessage("");
                  setGoalOpen(true);
                }}
              >
                Create a weight-loss goal
              </button>
            )}
            {!activeProteinGoal && (
              <button
                className="secondary-button"
                type="button"
                onClick={() => {
                  setGoalWeightUnit("lb");
                  setProteinGoalPreview(null);
                  setProteinGoalDraft(null);
                  setProteinTargetDraft("");
                  setGoalMessage("");
                  setProteinGoalOpen(true);
                }}
              >
                Create a protein goal
              </button>
            )}
          </div>
          {goalMessage && <p className="goal-message" role="status">{goalMessage}</p>}
        </section>
      )}

      <section className="summary-card" aria-label="Daily nutrition summary">
        <div className="summary-heading">
          <div>
            <p className="summary-kicker">DAILY INTAKE</p>
            <h2>Calories</h2>
          </div>
          <label className="date-control">
            <span className="visually-hidden">Choose log date</span>
            <input type="date" value={date} onChange={(event) => setDate(event.target.value)} />
          </label>
        </div>
        <div className="calorie-total">
          <strong>{metric(totals?.calories ?? 0)}<span>kcal</span></strong>
          <span className="goal-copy">
            of {metric(calorieBudget)} kcal budget
            {exerciseBonusKcal > 0 && (
              <small> (+{metric(exerciseBonusKcal)} exercise)</small>
            )}
          </span>
        </div>
        <Progress label="Calories" current={totals?.calories ?? 0} target={calorieBudget} percent={progress[0] ?? 0} />
        <div className="macro-grid">
          <Progress label="Protein" current={totals?.protein_g ?? 0} target={effectiveProteinTarget} percent={progress[1] ?? 0} unit="g" />
          <Progress label="Carbs" current={totals?.carbs_g ?? 0} target={profile?.carbs_target_g ?? 0} percent={progress[2] ?? 0} unit="g" />
          <Progress label="Fat" current={totals?.fat_g ?? 0} target={profile?.fat_target_g ?? 0} percent={progress[3] ?? 0} unit="g" />
        </div>
        <p className="remaining-copy">{metric(caloriesRemaining)} kcal remaining today</p>
        {exerciseAdjustmentNote && (
          <p className="exercise-adjustment-note" role="status">
            {exerciseAdjustmentNote}
          </p>
        )}
      </section>

      <section className="scan-card">
        <p className="eyebrow">QUICK ADD</p>
        <h2>Add food to your day</h2>
        <p className="muted">Scan a barcode, search nutrition databases, or choose a previous food.</p>
        <button className="primary-button" onClick={() => setScannerOpen(true)} disabled={busy}>
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5v14M7 5v14m3-14v14m5-14v14m2-14v14m3-14v14" /><path d="M2 8h2m16 0h2M2 16h2m16 0h2" /></svg>
          Scan a barcode
        </button>
        <div className="manual-divider"><span>or enter the barcode</span></div>
        <form className="manual-upc" onSubmit={submitUpc}>
          <input
            inputMode="numeric"
            pattern="[0-9]*"
            value={upc}
            onChange={(event) => setUpc(event.target.value)}
            placeholder="UPC number"
            aria-label="Enter UPC barcode"
          />
          <button type="submit" disabled={busy}>Look up</button>
        </form>
        <button className="text-button label-scan-button" onClick={() => setLabelOpen(true)}>
          <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="3" width="16" height="18" rx="2" /><path d="M8 8h8M8 12h8M8 16h5" /></svg>
          Add from nutrition label
        </button>
        {!selected && /^\d{8,14}$/.test(upc) && (
          <button
            className="text-button"
            onClick={() => void lookup(upc, true)}
            disabled={busy}
          >
            Retry UPC lookup
          </button>
        )}
        {message && <p className="status-message" role="status">{message}</p>}
        {!selected && lookupProviders && (
          <div className="provider-results" aria-label="Barcode lookup results">
            <div><span>USDA</span><strong>{providerStatusLabel[lookupProviders.usda]}</strong></div>
            <div><span>Open Food Facts</span><strong>{providerStatusLabel[lookupProviders.open_food_facts]}</strong></div>
          </div>
        )}
      </section>

      <section className="food-search-card">
        <div className="section-heading">
          <div>
            <p className="eyebrow">DATABASE SEARCH</p>
            <h2>Find a food by name</h2>
            <p className="muted">USDA first, then Open Food Facts. Only database nutrition records are shown.</p>
          </div>
        </div>
        <form className="food-search-form" onSubmit={(event) => void searchFoods(event)}>
          <input
            value={foodQuery}
            onChange={(event) => {
              setFoodQuery(event.target.value);
              setFoodCandidates([]);
              setFoodSearchProviders(null);
              setFoodSearchMessage("");
            }}
            placeholder="e.g. McDonald’s McChicken"
            aria-label="Search foods by name"
          />
          <button className="primary-button" type="submit" disabled={busy || foodSearchBusy}>
            {foodSearchBusy ? "Searching…" : "Search"}
          </button>
        </form>
        {foodSearchMessage && <p className="status-message" role="status">{foodSearchMessage}</p>}
        {!foodCandidates.length && foodSearchProviders && (
          <div className="provider-results" aria-label="Food search providers">
            <div><span>USDA</span><strong>{providerStatusLabel[foodSearchProviders.usda]}</strong></div>
            <div><span>Open Food Facts</span><strong>{providerStatusLabel[foodSearchProviders.open_food_facts]}</strong></div>
          </div>
        )}
        {foodCandidates.length > 0 && (
          <div className="food-search-results" aria-label="Database food results">
            {foodCandidates.map((candidate) => (
              <button
                className="food-result"
                key={`${candidate.source}:${candidate.source_record_id}`}
                onClick={() => void selectFoodCandidate(candidate)}
                disabled={busy}
              >
                <span className="food-result-details">
                  <strong>{candidate.name}</strong>
                  <small>
                    {candidate.source === "usda" ? "USDA FoodData Central" : "Open Food Facts"}
                    {candidate.brand ? ` · ${candidate.brand}` : ""}
                    {candidate.source === "open_food_facts"
                      ? ` · Country: ${candidate.country || "not listed"}`
                      : ""}
                  </small>
                  <small>{candidate.serving_size || "Database serving not specified"}</small>
                </span>
                <span className="food-result-nutrition">
                  <NutritionLine product={candidate} />
                  <small>per serving · tap to review</small>
                </span>
              </button>
            ))}
          </div>
        )}
      </section>

      {selected && (
        <section className="product-card">
          <div className="section-heading">
            <div>
              <p className="eyebrow">REVIEW PRODUCT · {selected.source.replaceAll("_", " ")}</p>
              <h2>{selected.name}</h2>
              <p className="muted">{selected.brand || "Brand not listed"} · {selected.serving_size || "Serving size unavailable"}</p>
            </div>
            <button className="close-button" onClick={() => setSelected(null)} aria-label="Close">×</button>
          </div>
          <NutritionLine product={selected} />
          {!nutritionComplete && (
            <p className="error-message">
              Fill in all four nutrition values before logging this product.
            </p>
          )}
          <div className="product-actions">
            <button className="text-button inline-button" onClick={() => setEditingProduct((value) => !value)}>
              {editingProduct ? "Cancel fact edits" : "Edit product facts"}
            </button>
            {selected.upc && (
              <button
                className="text-button inline-button"
                onClick={() => void lookup(selected.upc ?? "", true)}
                disabled={busy}
              >
                Refresh lookup
              </button>
            )}
          </div>
          {editingProduct && (
            <form className="product-edit-form" onSubmit={(event) => void saveProductFacts(event)}>
              <label>Product name<input name="product_name" defaultValue={selected.name} required /></label>
              <label>Brand<input name="brand" defaultValue={selected.brand ?? ""} /></label>
              <label>Serving size<input name="serving_size" defaultValue={selected.serving_size ?? ""} /></label>
              <label>Serving weight (g)<input name="serving_weight_g" type="number" min="0.1" step="0.1" defaultValue={selected.serving_weight_g ?? ""} /></label>
              <label>Calories<input name="calories" type="number" min="0" step="0.1" defaultValue={selected.calories ?? ""} /></label>
              <label>Protein (g)<input name="protein_g" type="number" min="0" step="0.1" defaultValue={selected.protein_g ?? ""} /></label>
              <label>Carbs (g)<input name="carbs_g" type="number" min="0" step="0.1" defaultValue={selected.carbs_g ?? ""} /></label>
              <label>Fat (g)<input name="fat_g" type="number" min="0" step="0.1" defaultValue={selected.fat_g ?? ""} /></label>
              <button className="secondary-button wide-field" type="submit">Save product facts</button>
            </form>
          )}
          <div className="form-grid">
            <label>
              Amount
              <input type="number" min="0.1" step="0.1" value={amount} onChange={(event) => setAmount(event.target.value)} />
            </label>
            <label>
              Measure
              <select value={amountMode} onChange={(event) => setAmountMode(event.target.value as "servings" | "grams" | "ounces")}>
                <option value="servings">Servings</option>
                <option value="grams" disabled={!selected.serving_weight_g}>Grams</option>
                <option value="ounces" disabled={!selected.serving_weight_g}>Ounces</option>
              </select>
            </label>
            <label className="wide-field">
              Date and time
              <input type="datetime-local" value={consumedAt} onChange={(event) => setConsumedAt(event.target.value)} />
            </label>
          </div>
          {amountMode !== "servings" && selected.serving_weight_g && (
            <p className="muted">Serving weight: {selected.serving_weight_g} g</p>
          )}
          <button
            className="primary-button"
            onClick={() => void addMeal()}
            disabled={busy || !nutritionComplete}
          >
            Add to daily log
          </button>
        </section>
      )}

      <section className="catalog-card">
        <div className="section-heading">
          <div>
            <p className="eyebrow">YOUR FOOD LIBRARY</p>
            <h2>Recently scanned</h2>
            <p className="muted">Tap a food to add it to today’s log.</p>
          </div>
        </div>
        <input
          className="search-input"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Search your product catalog"
          aria-label="Search catalog"
        />
        <div className="product-list">
          {products.map((product) => (
            <button className="product-row" key={product.id} onClick={() => selectProduct(product)}>
              <span><strong>{product.name}</strong><small>{product.serving_size || "Serving details unavailable"}</small></span>
              <NutritionLine product={product} />
              <span aria-hidden="true">›</span>
            </button>
          ))}
          {products.length === 0 && <p className="empty-state">Scanned products will appear here.</p>}
        </div>
      </section>

      <section className="history-card">
        <div className="section-heading log-heading">
          <div><p className="eyebrow">WHAT YOU’VE HAD</p><h2>Today’s log</h2></div>
          <span className="meal-count">{meals.length} {meals.length === 1 ? "item" : "items"}</span>
        </div>
        {meals.length === 0 ? (
          <p className="empty-state">Nothing logged for this day yet.</p>
        ) : (
          meals.map((meal) => (
            <article className="meal-row" key={meal.id}>
              <div className="meal-main">
                <strong>{meal.product.name}</strong>
                <small>
                  {new Intl.DateTimeFormat(undefined, {
                    hour: "numeric",
                    minute: "2-digit",
                    ...(hass.config?.time_zone ? { timeZone: hass.config.time_zone } : {}),
                  }).format(new Date(meal.consumed_at))} · {meal.amount} {meal.amount_mode}
                </small>
              </div>
              <div className="meal-nutrition">
                <strong>{metric(meal.calories)} kcal</strong>
                <small>P {metric(meal.protein_g)} · C {metric(meal.carbs_g)} · F {metric(meal.fat_g)}g</small>
              </div>
              <button className="small-button" onClick={() => void editMeal(meal)} aria-label={`Edit ${meal.product.name}`}>Edit</button>
              <button className="small-button danger" onClick={() => void deleteMeal(meal)} aria-label={`Delete ${meal.product.name}`}>×</button>
            </article>
          ))
        )}
      </section>

      {scannerOpen && <BarcodeScanner onClose={() => setScannerOpen(false)} onScan={onBarcodeScan} />}
      {labelOpen && (
        <LabelScanner
          onClose={() => setLabelOpen(false)}
          onExtract={(facts) => void saveOcrProduct(facts)}
        />
      )}
      {targetsOpen && profile && (
        <div className="modal-backdrop">
          <form className="modal-card" onSubmit={(event) => void saveTargets(event)}>
            <h2>Daily targets</h2>
            <p className="muted">
              {activeWeightGoal || activeProteinGoal
                ? "Active goals temporarily set the calorie and/or protein target. Your saved daily targets are preserved and return when those goals end."
                : "This saved calorie target sets your budget when no weight goal is active. Protein, carbs, and fat remain your manual targets."}
            </p>
            <TargetField label="Calories" name="calories" unit="kcal" value={profile.calorie_target} />
            <TargetField label="Protein" name="protein" unit="g" value={profile.protein_target_g} />
            <TargetField label="Carbs" name="carbs" unit="g" value={profile.carbs_target_g} />
            <TargetField label="Fat" name="fat" unit="g" value={profile.fat_target_g} />
            <label className="exercise-adjustment-toggle">
              <input
                name="exercise_adjustment_enabled"
                type="checkbox"
                defaultChecked={profile.exercise_adjustment_enabled}
              />
              <span>
                <strong>Adjust today’s budget for exercise</strong>
                <small>
                  Credits 50% of burn above your calculated goal baseline, up to 300 kcal.
                  Off unless enabled.
                </small>
              </span>
            </label>
            <label className="target-field">
              Daily total-burned sensor
              <select
                name="exercise_burn_entity_id"
                defaultValue={profile.exercise_burn_entity_id ?? ""}
              >
                <option value="">Select a cumulative kcal sensor</option>
                {exerciseBurnSensors.map(({ entityId, label }) => (
                  <option key={entityId} value={entityId}>
                    {label} ({entityId})
                  </option>
                ))}
              </select>
              <small className="sensor-help">
                Choose a daily total that includes basal calories. Latest-record active-calorie
                sensors aren’t supported.
              </small>
            </label>
            <div className="modal-actions">
              <button type="button" className="secondary-button" onClick={() => setTargetsOpen(false)}>Cancel</button>
              <button className="primary-button" type="submit">Save targets</button>
            </div>
          </form>
        </div>
      )}
      {goalOpen && (
              <div className="modal-backdrop" role="presentation">
          <form
            ref={goalFormRef}
            className="modal-card goal-modal"
            onSubmit={(event) => void previewGoal(event)}
            onChange={() => {
              setGoalPreview(null);
              setGoalDraft(null);
            }}
            aria-labelledby="weight-goal-title"
          >
            <div className="section-heading">
              <div>
                <p className="eyebrow">ONE ACTIVE GOAL</p>
                <h2 id="weight-goal-title">Create a weight-loss goal</h2>
              </div>
              <button
                type="button"
                className="close-button"
                onClick={() => setGoalOpen(false)}
                aria-label="Close goal setup"
              >
                ×
              </button>
            </div>
            <label className="goal-unit-control">
              Weight units
              <select
                value={goalWeightUnit}
                onChange={(event) => changeWeightUnit(event.target.value as WeightUnit)}
              >
                <option value="lb">Pounds (lb)</option>
                <option value="kg">Kilograms (kg)</option>
              </select>
            </label>
            <div className="goal-form-grid">
              <label>
                Starting weight ({goalWeightUnit})
                <input name="current_weight" type="number" min="1" max="1100" step="0.1" required />
              </label>
              <label>
                Target weight ({goalWeightUnit})
                <input name="target_weight" type="number" min="1" max="1100" step="0.1" required />
              </label>
              <label className="wide-field">
                Desired loss pace ({goalWeightUnit}/week)
                <input name="pace" type="number" min="0.1" max="11" step="0.1" defaultValue="1.0" required />
              </label>
            </div>
            <label className="goal-method-field">
              Calorie target
              <select
                value={goalMethod}
                onChange={(event) => {
                  setGoalMethod(event.target.value as GoalMethod);
                  setGoalPreview(null);
                  setGoalDraft(null);
                }}
              >
                <option value="calculated">Calculate a suggested target</option>
                <option value="manual">I’ll enter my own target</option>
              </select>
            </label>
            {goalMethod === "calculated" ? (
              <>
                <p className="goal-science-note">
                  This estimate uses the published dynamic body-weight model. Its equation
                  requires age, height, activity level and a male/female parameter for the
                  baseline estimate. If you don’t want to use that parameter, choose manual
                  entry instead.
                </p>
                <div className="goal-form-grid">
                  <label>
                    Age
                    <input name="age_years" type="number" min="18" max="120" step="1" required />
                  </label>
                  <label>
                    Height (cm)
                    <input name="height_cm" type="number" min="100" max="250" step="0.1" required />
                  </label>
                  <label>
                    Sex parameter used by equation
                    <select name="sex_parameter" defaultValue="male" required>
                      <option value="male">Male</option>
                      <option value="female">Female</option>
                    </select>
                  </label>
                  <label>
                    Physical activity level
                    <select name="activity_level" defaultValue="1.6" required>
                      <option value="1.4">1.4 · mostly seated, little exercise</option>
                      <option value="1.6">1.6 · light work, some weekly activity</option>
                      <option value="1.8">1.8 · regular moderate activity</option>
                      <option value="2.0">2.0 · active most days</option>
                      <option value="2.2">2.2 · very active</option>
                      <option value="2.5">2.5 · strenuous activity several times weekly</option>
                    </select>
                  </label>
                </div>
              </>
            ) : (
              <label className="goal-method-field">
                Daily calorie target
                <input
                  name="manual_calories"
                  type="number"
                  min="1"
                  max="10000"
                  step="10"
                  defaultValue={profile?.calorie_target ?? ""}
                  required
                />
              </label>
            )}
            <label className="goal-consent">
              <input name="adult_confirmed" type="checkbox" required />
              <span>I’m 18 or older.</span>
            </label>
            <label className="goal-consent">
              <input name="not_pregnant_or_breastfeeding" type="checkbox" required />
              <span>I’m not currently pregnant or breastfeeding.</span>
            </label>
            <p className="goal-disclaimer">
              Automated weight-loss estimates are not available for minors, pregnancy or
              breastfeeding. Pregnancy and lactation goals are planned as separate goal types.
              Estimates are not medical advice.
            </p>
            {goalMessage && <p className="goal-warning" role="status">{goalMessage}</p>}
            {goalPreview && (
              <div className="goal-preview" role="status">
                <p className="eyebrow">
                  {goalPreview.method === "calculated"
                    ? "MODEL ESTIMATE — REVIEW BEFORE STARTING"
                    : "MANUAL TARGET — REVIEW BEFORE STARTING"}
                </p>
                {goalPreview.calorie_target_kcal !== null && (
                  <strong>{metric(goalPreview.calorie_target_kcal)} kcal/day</strong>
                )}
                <p>
                  Target pace schedule: {Math.ceil(goalPreview.duration_days / 7)} weeks,
                  ending around{" "}
                  {new Intl.DateTimeFormat(undefined, { dateStyle: "medium" }).format(
                    new Date(`${goalPreview.estimated_end_date}T12:00:00`),
                  )}.
                </p>
                <p>
                  Starting this goal makes its calorie target the daily budget while it is active.
                  Your saved daily targets are preserved, and macro targets stay unchanged.
                </p>
                <p className="goal-model-note">{goalPreview.model_note}</p>
                {goalPreview.source && (
                  <a
                    href="https://pubmed.ncbi.nlm.nih.gov/21872751/"
                    target="_blank"
                    rel="noreferrer"
                  >
                    Hall et al. (2011), research citation
                  </a>
                )}
              </div>
            )}
            <div className="modal-actions">
              <button
                type="button"
                className="secondary-button"
                onClick={() => setGoalOpen(false)}
                disabled={goalBusy}
              >
                Cancel
              </button>
              {goalPreview ? (
                <button
                  type="button"
                  className="primary-button"
                  onClick={() => void createGoal()}
                  disabled={goalBusy}
                >
                  Start goal
                </button>
              ) : (
                <button className="primary-button" type="submit" disabled={goalBusy}>
                  {goalBusy ? "Calculating…" : "Preview plan"}
                </button>
              )}
            </div>
          </form>
        </div>
      )}
      {proteinGoalOpen && (
        <div className="modal-backdrop" role="presentation">
          <form
            ref={proteinGoalFormRef}
            className="modal-card goal-modal"
            onSubmit={(event) => void previewProteinGoal(event)}
            onChange={() => {
              setProteinGoalPreview(null);
              setProteinGoalDraft(null);
            }}
            aria-labelledby="protein-goal-title"
          >
            <div className="section-heading">
              <div>
                <p className="eyebrow">PROTEIN SUPPORT</p>
                <h2 id="protein-goal-title">Create a protein goal</h2>
              </div>
              <button
                type="button"
                className="close-button"
                onClick={() => setProteinGoalOpen(false)}
                aria-label="Close protein goal setup"
              >
                ×
              </button>
            </div>
            <label className="goal-method-field">
              Protein goal
              <select name="protein_goal_type" defaultValue="build_muscle">
                <option value="build_muscle">Build muscle</option>
                <option value="retain_muscle">Retain muscle</option>
              </select>
            </label>
            <label className="goal-method-field">
              Weight basis for the estimate
              <select
                name="weight_basis"
                defaultValue="current"
                onChange={(event) => {
                  const basis = event.target.value;
                  const weightInput =
                    proteinGoalFormRef.current?.elements.namedItem("protein_weight");
                  const weightKg =
                    basis === "current"
                      ? currentGoalWeightKg
                      : basis === "goal_reference"
                        ? referenceGoalWeightKg
                        : null;
                  if (weightInput instanceof HTMLInputElement && weightKg !== null) {
                    weightInput.value = (
                      goalWeightUnit === "lb" ? weightKg * kilogramsPerPound : weightKg
                    ).toFixed(1);
                  }
                }}
              >
                <option value="current">Current weight</option>
                <option value="goal_reference">Goal/reference weight</option>
                <option value="custom">Custom weight</option>
              </select>
            </label>
            <label className="goal-unit-control">
              Weight units
              <select
                value={goalWeightUnit}
                onChange={(event) => changeWeightUnit(event.target.value as WeightUnit)}
              >
                <option value="lb">Pounds (lb)</option>
                <option value="kg">Kilograms (kg)</option>
              </select>
            </label>
            <label className="protein-weight-field">
              Enter the selected basis weight ({goalWeightUnit})
              <input
                name="protein_weight"
                type="number"
                min="1"
                max="1100"
                step="0.1"
                inputMode="decimal"
                defaultValue={
                  currentGoalWeightKg === null
                    ? ""
                    : (
                        goalWeightUnit === "lb"
                          ? currentGoalWeightKg * kilogramsPerPound
                          : currentGoalWeightKg
                      ).toFixed(1)
                }
                required
              />
              <small>
                If you have an active Weight goal, Current weight uses its latest check-in (or
                starting weight), and Goal/reference uses its target weight. Otherwise, enter the
                weight for the selected basis.
              </small>
            </label>
            <p className="goal-science-note">
              The suggested starting estimate is 1.6 g/kg/day for both goal types. This is an
              editable protein-support target, not a measurement or guarantee of muscle gain or
              retention. Individual needs vary.
            </p>
            {goalMessage && <p className="goal-warning" role="status">{goalMessage}</p>}
            {proteinGoalPreview && (
              <div className="goal-preview" role="status">
                <p className="eyebrow">REVIEW YOUR DAILY TARGET</p>
                <p>
                  Estimate: {proteinGoalPreview.calculated_target_g} g/day from{" "}
                  {metric(proteinGoalPreview.weight_kg)} kg ×{" "}
                  {proteinGoalPreview.formula_g_per_kg} g/kg.
                </p>
                <label className="goal-method-field">
                  Daily protein target (g)
                  <input
                    type="number"
                    min="1"
                    max="1000"
                    step="1"
                    value={proteinTargetDraft}
                    onChange={(event) => setProteinTargetDraft(event.target.value)}
                    required
                  />
                </label>
                <p className="goal-model-note">{proteinGoalPreview.model_note}</p>
                <a
                  href="https://pubmed.ncbi.nlm.nih.gov/28698222/"
                  target="_blank"
                  rel="noreferrer"
                >
                  Morton et al. (2018), research citation
                </a>
              </div>
            )}
            <div className="modal-actions">
              <button
                type="button"
                className="secondary-button"
                onClick={() => setProteinGoalOpen(false)}
                disabled={goalBusy}
              >
                Cancel
              </button>
              {proteinGoalPreview ? (
                <button
                  type="button"
                  className="primary-button"
                  onClick={() => void createProteinGoal()}
                  disabled={goalBusy}
                >
                  Start protein goal
                </button>
              ) : (
                <button className="primary-button" type="submit" disabled={goalBusy}>
                  {goalBusy ? "Calculating…" : "Preview target"}
                </button>
              )}
            </div>
          </form>
        </div>
      )}
      {scanSuccess && (
        <div className="scan-success-overlay" role="status" aria-label="Product found">
          <div className="scan-success-mark">
            <svg viewBox="0 0 48 48" aria-hidden="true">
              <path d="m12 25 8 8 17-18" />
            </svg>
            <span>Product found</span>
          </div>
        </div>
      )}
    </main>
  );
}

function Progress({
  label,
  current,
  target,
  percent,
  unit = "",
}: {
  label: string;
  current: number;
  target: number;
  percent: number;
  unit?: string;
}): React.ReactElement {
  return (
    <div className="progress-block">
      <div className="progress-label"><span>{label}</span><strong>{metric(current)}{unit} / {metric(target)}{unit}</strong></div>
      <div className="progress-track"><div className="progress-fill" style={{ width: `${percent}%` }} /></div>
    </div>
  );
}

function TargetField({
  label,
  name,
  unit,
  value,
}: {
  label: string;
  name: string;
  unit: string;
  value: number;
}): React.ReactElement {
  return <label className="target-field">{label} ({unit})<input name={name} type="number" min="1" step="1" defaultValue={value} required /></label>;
}

function cameraErrorName(error: unknown): string {
  if (error instanceof DOMException || error instanceof Error) return error.name;
  return "";
}

function cameraErrorMessage(error: unknown): string {
  if (!window.isSecureContext) {
    return "Camera access needs a secure Home Assistant connection (HTTPS). You can still enter the barcode below.";
  }
  if (!navigator.mediaDevices?.getUserMedia) {
    return "This Home Assistant app/browser does not provide camera access to this page. Enter the barcode manually instead.";
  }
  switch (cameraErrorName(error)) {
    case "NotAllowedError":
    case "SecurityError":
      return "Camera access was blocked by the app or browser. Check both the Home Assistant app permission and this site’s camera permission, then reopen the scanner.";
    case "NotFoundError":
    case "DevicesNotFoundError":
      return "No camera was found. Enter the barcode manually instead.";
    case "NotReadableError":
    case "TrackStartError":
      return "The camera could not start. Close other apps using the camera and try again.";
    case "OverconstrainedError":
      return "This device could not select a camera. Try again or enter the barcode manually.";
    case "AbortError":
      return "Camera startup was interrupted. Try opening the scanner again.";
    default:
      return "The camera could not start. Check the app and site permissions, or enter the barcode manually.";
  }
}

function canRetryDefaultCamera(error: unknown): boolean {
  return ["OverconstrainedError", "NotFoundError", "DevicesNotFoundError"].includes(
    cameraErrorName(error),
  );
}

function BarcodeScanner({
  onScan,
  onClose,
}: {
  onScan: (code: string) => void;
  onClose: () => void;
}): React.ReactElement {
  const videoRef = useRef<HTMLVideoElement>(null);
  const controlsRef = useRef<IScannerControls | null>(null);
  const onScanRef = useRef(onScan);
  const hasScannedRef = useRef(false);
  const [error, setError] = useState("");
  const [torchSupported, setTorchSupported] = useState(false);
  const [torchOn, setTorchOn] = useState(false);
  const [torchBusy, setTorchBusy] = useState(false);

  useEffect(() => {
    onScanRef.current = onScan;
  }, [onScan]);

  useEffect(() => {
    const reader = new BrowserMultiFormatReader();
    let active = true;
    let scannerControls: IScannerControls | null = null;
    const video = videoRef.current;
    if (!video) return;
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
      setError(cameraErrorMessage(new Error("Camera API unavailable")));
      return () => {
        active = false;
        controlsRef.current?.stop();
      };
    }
    const scan = async (): Promise<void> => {
      const constraints: MediaStreamConstraints[] = [
        { video: { facingMode: { ideal: "environment" } }, audio: false },
        { video: true, audio: false },
      ];
      for (const [index, constraint] of constraints.entries()) {
        try {
          const startedControls = await reader.decodeFromConstraints(
            constraint,
            video,
            (result, _error, callbackControls) => {
              controlsRef.current = callbackControls;
              if (active && result && !hasScannedRef.current) {
                hasScannedRef.current = true;
                active = false;
                callbackControls.stop();
                onScanRef.current(result.getText());
              }
            },
          );
          scannerControls = startedControls;
          if (!active) startedControls.stop();
          else {
            controlsRef.current = startedControls;
            const stream = video.srcObject;
            if (stream instanceof MediaStream) {
              const track = stream.getVideoTracks()[0];
              const capabilities = track?.getCapabilities() as
                | (MediaTrackCapabilities & { torch?: boolean })
                | undefined;
              setTorchSupported(Boolean(capabilities?.torch));
            }
          }
          return;
        } catch (error) {
          if (index === 0 && canRetryDefaultCamera(error)) continue;
          throw error;
        }
      }
    };
    void scan().catch((error: unknown) => {
      if (active) setError(cameraErrorMessage(error));
    });
    return () => {
      active = false;
      scannerControls?.stop();
      controlsRef.current = null;
    };
  }, []);

  const toggleTorch = async (): Promise<void> => {
    const stream = videoRef.current?.srcObject;
    const track = stream instanceof MediaStream ? stream.getVideoTracks()[0] : undefined;
    if (!track || !torchSupported || torchBusy) return;

    const nextTorchState = !torchOn;
    setTorchBusy(true);
    try {
      await track.applyConstraints({
        advanced: [{ torch: nextTorchState } as MediaTrackConstraintSet],
      });
      setTorchOn(nextTorchState);
      setError("");
    } catch {
      setError("This camera could not change its flash setting. You can continue scanning without it.");
    } finally {
      setTorchBusy(false);
    }
  };

  return (
      <div className="modal-backdrop">
        <section className="camera-modal">
        <div className="section-heading"><div><p className="eyebrow">ADD TO YOUR DAY</p><h2>Scan barcode</h2></div><button className="close-button" onClick={onClose} aria-label="Close scanner">×</button></div>
        <div className="camera-frame">
          <video ref={videoRef} muted playsInline aria-label="Barcode camera preview" />
          <div className="barcode-guide" />
          {torchSupported && (
            <button
              className={`torch-button${torchOn ? " torch-button-on" : ""}`}
              onClick={() => void toggleTorch()}
              disabled={torchBusy}
              aria-label={torchOn ? "Turn flash off" : "Turn flash on"}
              aria-pressed={torchOn}
            >
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M13 2 4.5 13h6l-.5 9 9-12h-6l.5-8Z" /></svg>
              {torchBusy ? "Changing…" : torchOn ? "Flash on" : "Flash"}
            </button>
          )}
        </div>
        <p className="muted camera-tip">Hold the barcode steady inside the frame.</p>
        {error && <p role="alert" className="error-message">{error}</p>}
        <button className="secondary-button full-button" onClick={onClose}>Enter barcode manually</button>
        </section>
      </div>
  );
}

interface OcrFacts {
  name: string;
  servingSize: string;
  servingWeightG: number | null;
  calories: number | null;
  protein: number | null;
  carbs: number | null;
  fat: number | null;
}

function readNutritionText(text: string): OcrFacts {
  const value = (pattern: RegExp): number | null => {
    const match = text.match(pattern);
    if (!match?.[1]) return null;
    const parsed = Number(match[1].replace(",", "."));
    return Number.isFinite(parsed) ? parsed : null;
  };
  const serving = text.match(/serving size\s*[:\-]?\s*([^\n]+)/i)?.[1]?.trim() ?? "";
  const grams = serving.match(/([\d.]+)\s*g\b/i)?.[1];
  return {
    name: "",
    servingSize: serving,
    servingWeightG: grams ? Number(grams) : null,
    calories: value(/calories\s*[:\-]?\s*(\d+(?:[.,]\d+)?)/i),
    protein: value(/protein\s*[:\-]?\s*(\d+(?:[.,]\d+)?)/i),
    carbs: value(/total carbohydrates?\s*[:\-]?\s*(\d+(?:[.,]\d+)?)/i),
    fat: value(/total fat\s*[:\-]?\s*(\d+(?:[.,]\d+)?)/i),
  };
}

function clarityScore(video: HTMLVideoElement, canvas: HTMLCanvasElement): number {
  const context = canvas.getContext("2d", { willReadFrequently: true });
  if (!context || !video.videoWidth) return 0;
  const width = 160;
  const height = Math.max(1, Math.round((video.videoHeight / video.videoWidth) * width));
  canvas.width = width;
  canvas.height = height;
  context.drawImage(video, 0, 0, width, height);
  const { data } = context.getImageData(0, 0, width, height);
  let sum = 0;
  let sumSquares = 0;
  let count = 0;
  for (let y = 1; y < height - 1; y += 1) {
    for (let x = 1; x < width - 1; x += 1) {
      const index = (y * width + x) * 4;
      const center = data[index] ?? 0;
      const up = data[((y - 1) * width + x) * 4] ?? 0;
      const down = data[((y + 1) * width + x) * 4] ?? 0;
      const left = data[(y * width + x - 1) * 4] ?? 0;
      const right = data[(y * width + x + 1) * 4] ?? 0;
      const laplacian = 4 * center - up - down - left - right;
      sum += laplacian;
      sumSquares += laplacian * laplacian;
      count += 1;
    }
  }
  const variance = count ? sumSquares / count - (sum / count) ** 2 : 0;
  return Math.max(0, Math.min(100, Math.round(variance / 18)));
}

function LabelScanner({
  onExtract,
  onClose,
}: {
  onExtract: (facts: OcrFacts) => void;
  onClose: () => void;
}): React.ReactElement {
  const videoRef = useRef<HTMLVideoElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const [clarity, setClarity] = useState(0);
  const [captured, setCaptured] = useState("");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (captured) return;
    let interval = 0;
    let active = true;
    const openCamera = async (): Promise<MediaStream> => {
      if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
        throw new Error("Camera API unavailable");
      }
      try {
        return await navigator.mediaDevices.getUserMedia({
          video: { facingMode: { ideal: "environment" } },
          audio: false,
        });
      } catch (error) {
        if (!canRetryDefaultCamera(error)) throw error;
        return navigator.mediaDevices.getUserMedia({ video: true, audio: false });
      }
    };
    void openCamera()
      .then(async (stream) => {
        if (!active) {
          stream.getTracks().forEach((track) => track.stop());
          return;
        }
        streamRef.current = stream;
        if (videoRef.current) {
          videoRef.current.srcObject = stream;
          await videoRef.current.play();
        }
        interval = window.setInterval(() => {
          if (videoRef.current && canvasRef.current) setClarity(clarityScore(videoRef.current, canvasRef.current));
        }, 400);
      })
      .catch((error: unknown) => {
        streamRef.current?.getTracks().forEach((track) => track.stop());
        streamRef.current = null;
        if (active) setError(cameraErrorMessage(error));
      });
    return () => {
      active = false;
      window.clearInterval(interval);
      streamRef.current?.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
    };
  }, [captured]);

  const capture = async (): Promise<void> => {
    if (!videoRef.current || !canvasRef.current) return;
    const canvas = canvasRef.current;
    canvas.width = videoRef.current.videoWidth;
    canvas.height = videoRef.current.videoHeight;
    const context = canvas.getContext("2d");
    if (!context) return;
    context.drawImage(videoRef.current, 0, 0);
    setCaptured(canvas.toDataURL("image/jpeg", 0.92));
    setBusy(true);
    setError("");
    try {
      const { createWorker } = await import("tesseract.js");
      const worker = await createWorker("eng");
      try {
        const result = await worker.recognize(canvas);
        setText(result.data.text);
      } finally {
        await worker.terminate();
      }
    } catch {
      setError("Local OCR could not read the image. Try again with the label steady and closer.");
    } finally {
      setBusy(false);
    }
  };

  const confirm = (): void => onExtract(readNutritionText(text));
  const canCapture = clarity >= 35 && !busy;

  return (
    <div className="modal-backdrop">
      <section className="camera-modal label-modal">
        <div className="section-heading"><div><h2>Scan nutrition label</h2><p className="muted">Image stays on this phone.</p></div><button className="close-button" onClick={onClose}>×</button></div>
        {!captured ? (
          <>
            <div className="camera-frame label-frame"><video ref={videoRef} muted playsInline /><div className="label-guide" /></div>
            <p className={canCapture ? "clarity-ready" : "muted"}>{canCapture ? "Looks clear enough · ready to capture" : `Hold steady and focus the label · clarity ${clarity}%`}</p>
            <button className="primary-button full-button" onClick={() => void capture()} disabled={!canCapture}>Capture label</button>
          </>
        ) : (
          <>
            <img className="captured-image" src={captured} alt="Captured nutrition label, processed locally" />
            {busy ? <p>Reading label locally…</p> : (
              <>
                <label className="ocr-text-label">Recognized text (edit if needed)<textarea rows={8} value={text} onChange={(event) => setText(event.target.value)} /></label>
                <div className="modal-actions">
                  <button className="secondary-button" onClick={() => { setCaptured(""); setText(""); }}>Retake</button>
                  <button className="primary-button" onClick={confirm}>Extract facts</button>
                </div>
              </>
            )}
          </>
        )}
        {error && <p className="error-message" role="alert">{error}</p>}
        <canvas ref={canvasRef} className="hidden-canvas" />
      </section>
    </div>
  );
}
