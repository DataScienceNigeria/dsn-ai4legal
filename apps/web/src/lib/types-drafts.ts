export type DraftAnswerValue = string | number | boolean | null | string[];

export type RequestDraft = {
  answers: Record<string, DraftAnswerValue>;
  section: string | null;
  updated_at: string;
};

export type DraftPut = {
  answers: Record<string, DraftAnswerValue>;
  section: string | null;
};

export type DraftSaved = {
  updated_at: string;
};
