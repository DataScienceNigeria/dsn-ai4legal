export type AuditTechnical = {
  action: string;
  object_type: string;
  object_id: string | null;
  digest: string;
  sequence: number;
  previous_digest: string | null;
};

export type AuditHistoryItem = {
  id: string;
  sequence: number;
  description: string;
  actor_label: string;
  actor_role: string | null;
  occurred_at: string | null;
  result: string;
  reason: string | null;
  detail: string | null;
  related_type: string | null;
  related_id: string | null;
  related_version: string | null;
  version: number | null;
  matter_id: string | null;
  kind: string[];
  technical: AuditTechnical | null;
};

export type AuditHistoryPage = {
  matter_id: string;
  matter_number: string;
  kind: string;
  items: AuditHistoryItem[];
  next_before: number | null;
};

export type AuditEventRow = {
  id: string;
  sequence: number;
  occurred_at: string;
  actor_id: string | null;
  actor_label: string;
  actor_role?: string | null;
  entity: string | null;
  object_type: string;
  object_id: string | null;
  action: string;
  result: string;
  detail: string | null;
  reason?: string | null;
  related_type?: string | null;
  related_id?: string | null;
  matter_id?: string | null;
  description?: string;
  before_state: Record<string, unknown> | null;
  after_state: Record<string, unknown> | null;
  ip_address: string | null;
  session_id: string | null;
  previous_digest: string | null;
  digest: string;
};

export type AiSource = {
  reference: string;
  kind: string;
  detail?: string | null;
  quote?: string | null;
  document_id?: string | null;
  document_version?: number | null;
  clause_code?: string | null;
  clause_version?: string | null;
};
