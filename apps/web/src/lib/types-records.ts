export type VerificationCheck = {
  key: string;
  label: string;
  ok: boolean;
  detail: string;
};

export type PersonRef = {
  id: string;
  name: string;
};

export type VerificationOut = {
  status: string;
  checks: VerificationCheck[];
  can_verify: boolean;
  cannot_verify_reason: string | null;
  recorded_by: PersonRef | null;
  verified_by: PersonRef | null;
  verified_at: string | null;
  fields: VerificationFields;
};

export type VerificationFields = {
  agreement_type: string | null;
  agreement_subtype: string | null;
  signing_date: string | null;
  effective_date: string | null;
  start_date: string | null;
  end_date: string | null;
  renewal_date: string | null;
  termination_deadline: string | null;
  notice_period_days: number | null;
};

export type ProposedDateValue = {
  value: string | null;
  quote: string | null;
};

export type ExecutionProposal = {
  status: "ok" | "failed";
  detail?: string;
  signing_date?: ProposedDateValue | null;
  effective_date?: ProposedDateValue | null;
  start_date?: ProposedDateValue | null;
  end_date?: ProposedDateValue | null;
  renewal_date?: ProposedDateValue | null;
  termination_deadline?: ProposedDateValue | null;
  notice_period_days?: number | null;
  parties?: { name: string; role: string | null; quote: string | null }[];
  notes?: string;
  model?: string | null;
  prompt_version?: string | null;
  latency_ms?: number;
  interaction_id?: string | null;
};
