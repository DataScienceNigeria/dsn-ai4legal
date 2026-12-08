import { AMOUNT_PATTERN } from "@/lib/utils";

export type Milestone = { label: string; date: string | null; amount: string | null };

export type MatterTerms = {
  requested_completion_date: string | null;
  counterparty_deadline: string | null;
  start_date: string | null;
  end_date: string | null;
  value_amount: string | null;
  value_currency: string;
  tax_treatment: string | null;
  payment_structure: string | null;
  payment_schedule: string | null;
  milestones_note: string | null;
  payment_on_acceptance: string | null;
  finance_budget_status: string | null;
  purchase_order_required: string | null;
  milestones: Milestone[];
  finance_reasons: string[];
  warnings: string[];
};

export type TermsDraft = Omit<MatterTerms, "finance_reasons" | "warnings">;

export const TEXT_LIMIT = 4000;
export const LABEL_LIMIT = 255;
export const MILESTONE_LIMIT = 50;

export const CURRENCIES = [
  { value: "NGN", label: "Naira (NGN)" },
  { value: "USD", label: "US dollar (USD)" },
  { value: "GBP", label: "Pound sterling (GBP)" },
  { value: "EUR", label: "Euro (EUR)" },
];

export const TAX_TREATMENTS = [
  { value: "inclusive", label: "Inclusive of tax" },
  { value: "exclusive", label: "Exclusive of tax" },
  { value: "unknown", label: "Not known" },
];

export const PAYMENT_STRUCTURES = [
  { value: "one_payment", label: "One payment" },
  { value: "instalments", label: "Instalments" },
  { value: "milestones", label: "Milestone payments" },
  { value: "recurring", label: "Recurring payments" },
  { value: "reimbursement", label: "Reimbursement of approved expenses" },
  { value: "no_payment", label: "No payment" },
  { value: "unknown", label: "Not known" },
];

export const YES_NO_UNKNOWN = [
  { value: "yes", label: "Yes" },
  { value: "no", label: "No" },
  { value: "unknown", label: "Not known" },
];

export const BUDGET_STATUSES = [
  { value: "yes", label: "Yes" },
  { value: "no", label: "No" },
  { value: "not_yet", label: "Not yet" },
];

export function optionLabel(
  options: readonly { value: string; label: string }[],
  value: string | null,
): string {
  if (!value) return "Not stated";
  return options.find((option) => option.value === value)?.label ?? value;
}

function amountProblem(value: string | null): string | null {
  if (!value?.trim()) return null;
  const text = value.trim();
  if (text.startsWith("-")) return "The amount cannot be negative.";
  if (!AMOUNT_PATTERN.test(text))
    return "Enter an amount with at most thirteen digits and two decimal places.";
  return null;
}

/* Mirrors app/domain/terms.py. The server check is the one that counts; this
   one puts the message under the field before anything is sent. */
export function termsProblems(draft: TermsDraft): Record<string, string> {
  const problems: Record<string, string> = {};
  const value = amountProblem(draft.value_amount);
  if (value) problems.value_amount = value;
  for (const field of ["payment_schedule", "milestones_note"] as const) {
    if ((draft[field] ?? "").trim().length > TEXT_LIMIT)
      problems[field] = `Keep this to ${TEXT_LIMIT} characters.`;
  }
  const { start_date: start, end_date: end } = draft;
  if (start && end && end < start) problems.end_date = "The end date cannot be before the start date.";
  if (draft.milestones.length > MILESTONE_LIMIT)
    problems.milestones = `Record at most ${MILESTONE_LIMIT} milestones.`;
  draft.milestones.forEach((row, index) => {
    const key = `milestones.${index}`;
    const label = row.label.trim();
    if (!label) problems[`${key}.label`] = "Give the milestone a label.";
    else if (label.length > LABEL_LIMIT)
      problems[`${key}.label`] = `Keep the label to ${LABEL_LIMIT} characters.`;
    const amount = amountProblem(row.amount);
    if (amount) problems[`${key}.amount`] = amount;
    if (row.date && start && row.date < start)
      problems[`${key}.date`] = "This milestone falls before the start date.";
    else if (row.date && end && row.date > end)
      problems[`${key}.date`] = "This milestone falls after the end date.";
  });
  return problems;
}
