import type { DpiaQuestion } from "@/lib/types";

export const UNKNOWN = "unknown";
export const NOT_APPLICABLE = "not_applicable";
export const REASONS_KEY = "not_applicable_reasons";
export const REASON_LIMIT = 1000;
export const TEXT_LIMIT = 255;
export const LONG_TEXT_LIMIT = 10000;

export const BOOLEAN_CHOICES: { label: string; value: boolean | string }[] = [
  { label: "Yes", value: true },
  { label: "No", value: false },
  { label: "I do not know", value: UNKNOWN },
  { label: "Not applicable", value: NOT_APPLICABLE },
];

export type Answers = Record<string, unknown>;

export function reasonFor(answers: Answers, key: string): string {
  const reasons = answers[REASONS_KEY];
  if (!reasons || typeof reasons !== "object") return "";
  const reason = (reasons as Record<string, unknown>)[key];
  return typeof reason === "string" ? reason.trim() : "";
}

export function visible(question: DpiaQuestion, answers: Answers): boolean {
  if (!question.depends_on) return true;
  const [key, expected] = question.depends_on.split("=");
  const given = answers[key];
  if (expected === "true") return given === true || String(given) === "true";
  return String(given).toLowerCase() === expected.toLowerCase();
}

export function answerState(
  question: DpiaQuestion,
  answers: Answers,
): "answered" | "unknown" | "not_applicable" | "unanswered" {
  const value = answers[question.key];
  if (question.kind === "boolean") {
    if (value === true || value === false) return "answered";
    if (value === UNKNOWN || value === NOT_APPLICABLE) return value;
    return "unanswered";
  }
  if (value === undefined || value === null || value === "") return "unanswered";
  if (Array.isArray(value)) return value.length ? "answered" : "unanswered";
  return "answered";
}

export function answerProblem(question: DpiaQuestion, answers: Answers): string | null {
  const value = answers[question.key];
  if (question.kind === "boolean" && value === NOT_APPLICABLE) {
    const reason = reasonFor(answers, question.key);
    if (question.material && !reason) return "Say why this does not apply.";
    if (reason.length > REASON_LIMIT) return `Keep the reason to ${REASON_LIMIT} characters.`;
  }
  if (typeof value === "string" && (question.kind === "text" || question.kind === "long_text")) {
    const limit = question.kind === "long_text" ? LONG_TEXT_LIMIT : TEXT_LIMIT;
    if (value.trim().length > limit) return `Use at most ${limit} characters.`;
  }
  return null;
}

export function counts(question: DpiaQuestion, answers: Answers): boolean {
  return answerState(question, answers) !== "unanswered" && !answerProblem(question, answers);
}

export function display(question: DpiaQuestion, value: unknown): string | null {
  if (value === undefined || value === null || value === "") return null;
  if (question.kind === "boolean") {
    const choice = BOOLEAN_CHOICES.find((each) => each.value === value);
    return choice ? choice.label : null;
  }
  if (Array.isArray(value)) return value.length ? value.join(", ") : null;
  return String(value);
}
