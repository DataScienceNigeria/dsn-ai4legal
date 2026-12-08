import { Pill } from "@/components/ui";

export const RECORD_CLASS_LABELS: Record<string, string> = {
  live: "Live",
  test: "Test",
  demo: "Demo",
  training: "Training",
  precedent: "Precedent",
  historical: "Historical",
};

export const RECORD_CLASS_OPTIONS = Object.entries(RECORD_CLASS_LABELS);

export function RecordClassBadge({ value }: Readonly<{ value?: string | null }>) {
  const recordClass = value ?? "live";
  if (recordClass === "live") return null;
  return (
    <Pill tone={recordClass === "test" ? "warn" : "info"}>
      {RECORD_CLASS_LABELS[recordClass] ?? recordClass}
    </Pill>
  );
}
