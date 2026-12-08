export type Option = { value: string; label: string };

export type Condition =
  | { field: string; in: string[] }
  | { types: string[] }
  | { not_types: string[] }
  | { any: Condition[] };

export type Question = {
  name: string;
  label: string;
  type:
    | "text"
    | "textarea"
    | "email"
    | "number"
    | "date"
    | "choice"
    | "multi"
    | "counterparty"
    | "agreement"
    | "file";
  section: string;
  required: boolean;
  options?: Option[];
  show_when?: Condition[];
  help_text?: string;
  unavailable?: Option;
  default?: string;
  min?: "today";
  after?: string;
  required_unless_file?: string;
};

export type Section = { key: string; title: string; intent: string };

export type IntakeDefinition = {
  sections: Section[];
  questions: Question[];
  template_lines: Record<string, Record<string, string>>;
  limits: { text: number; textarea: number; email: number };
};

export type AnswerValue = string | string[];
export type Answers = Record<string, AnswerValue>;

const EMAIL_PATTERN = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
const AMOUNT_PATTERN = /^\d{1,13}(\.\d{1,2})?$/;

function holds(
  condition: Condition,
  answers: Answers,
  typeCode: string,
): boolean {
  if ("any" in condition)
    return condition.any.some((part) => holds(part, answers, typeCode));
  if ("types" in condition) return condition.types.includes(typeCode);
  if ("not_types" in condition) return !condition.not_types.includes(typeCode);
  const value = answers[condition.field];
  if (Array.isArray(value))
    return value.some((item) => condition.in.includes(item));
  return value !== undefined && condition.in.includes(value);
}

export function blank(value: AnswerValue | undefined): boolean {
  if (value === undefined) return true;
  return Array.isArray(value) ? value.length === 0 : value.trim() === "";
}

export function answerOf(
  question: Question,
  answers: Answers,
): AnswerValue | undefined {
  const value = answers[question.name];
  return blank(value) && question.default !== undefined
    ? question.default
    : value;
}

export function localToday(): string {
  const now = new Date();
  const offset = now.getTimezoneOffset() * 60_000;
  return new Date(now.getTime() - offset).toISOString().slice(0, 10);
}

/* Which questions are shown, walking the form in order so a condition only
   ever reads an answer that is itself shown. Mirrors the server's validate(). */
export function visibleAnswers(
  questions: Question[],
  answers: Answers,
  typeCode: string,
): { shown: Set<string>; kept: Answers } {
  const shown = new Set<string>();
  const kept: Answers = {};
  for (const question of questions) {
    if (!(question.show_when ?? []).every((c) => holds(c, kept, typeCode)))
      continue;
    shown.add(question.name);
    const value = answerOf(question, answers);
    if (question.type !== "file" && value !== undefined && !blank(value))
      kept[question.name] = value;
  }
  return { shown, kept };
}

function valueProblem(
  question: Question,
  value: AnswerValue,
  kept: Answers,
  limits: IntakeDefinition["limits"],
  labels: Record<string, string>,
): string | null {
  if (question.unavailable && value === question.unavailable.value) return null;
  if (question.type === "choice" || question.type === "multi") {
    const allowed = new Set(
      (question.options ?? []).map((option) => option.value),
    );
    const items = Array.isArray(value) ? value : [value];
    return items.every((item) => allowed.has(item))
      ? null
      : "Choose one of the options given.";
  }
  if (Array.isArray(value))
    return "This answer is not in a form the platform can read.";
  const text = value.trim();
  if (question.type === "text" && text.length > limits.text)
    return `Use at most ${limits.text} characters.`;
  if (question.type === "textarea" && text.length > limits.textarea)
    return `Use at most ${limits.textarea} characters.`;
  if (
    question.type === "email" &&
    (text.length > limits.email || !EMAIL_PATTERN.test(text))
  )
    return "Enter an email address in the form name@example.com.";
  if (question.type === "number" && !AMOUNT_PATTERN.test(text))
    return `${question.label} must be a number with at most thirteen digits and two decimal places.`;
  if (question.type === "date") {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(text)) return "Enter a date.";
    if (question.min === "today" && text < localToday())
      return "This date cannot be in the past.";
    const earlier = question.after ? kept[question.after] : undefined;
    if (typeof earlier === "string" && earlier && text < earlier)
      return `This date cannot be before the ${(labels[question.after ?? ""] ?? "").toLowerCase()}.`;
  }
  return null;
}

/* The browser's copy of the server's checks, for feedback before upload.
   The server repeats every one of them and its answer is the one that counts. */
export function validateIntake(
  definition: IntakeDefinition,
  typeCode: string,
  answers: Answers,
  fileCounts: Record<string, number>,
): Record<string, string> {
  const labels = Object.fromEntries(
    definition.questions.map((q) => [q.name, q.label]),
  );
  const { shown, kept } = visibleAnswers(
    definition.questions,
    answers,
    typeCode,
  );
  const errors: Record<string, string> = {};
  for (const question of definition.questions) {
    if (!shown.has(question.name)) continue;
    if (question.type === "file") {
      const covered = question.required_unless_file
        ? (fileCounts[question.required_unless_file] ?? 0) > 0
        : false;
      if (question.required && !covered && !(fileCounts[question.name] ?? 0))
        errors[question.name] = "Attach at least one document.";
      continue;
    }
    const value = answerOf(question, answers);
    if (blank(value)) {
      if (question.required)
        errors[question.name] = "This question needs an answer.";
      continue;
    }
    const problem = valueProblem(
      question,
      value as AnswerValue,
      kept,
      definition.limits,
      labels,
    );
    if (problem) errors[question.name] = problem;
  }
  return errors;
}

export function readable(
  question: Question,
  value: AnswerValue,
  names: Record<string, string>,
): string {
  if (question.unavailable && value === question.unavailable.value)
    return question.unavailable.label;
  if (
    (question.type === "counterparty" || question.type === "agreement") &&
    typeof value === "string"
  )
    return names[value] ?? value;
  const labels = Object.fromEntries(
    (question.options ?? []).map((o) => [o.value, o.label]),
  );
  if (Array.isArray(value))
    return value.map((item) => labels[item] ?? item).join(", ");
  return labels[value] ?? value;
}
