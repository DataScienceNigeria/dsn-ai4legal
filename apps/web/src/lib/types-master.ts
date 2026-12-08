export type CounterpartySignatory = {
  name: string;
  title: string;
  email?: string | null;
};

export type CounterpartyMasterFields = {
  short_name?: string | null;
  former_names?: string[];
  signatories?: CounterpartySignatory[];
  verification_status?: string;
  verified_source?: string | null;
  verified_on?: string | null;
  verified_by_id?: string | null;
};

export type CounterpartyVersion = {
  id: string;
  version: number;
  snapshot: Record<string, unknown>;
  changed_by_id: string | null;
  changed_by: string | null;
  reason: string | null;
  created_at: string;
};

export type RelationshipSummary = {
  counterparty_id: string;
  reference: string;
  legal_name: string;
  entity: string;
  matters_by_status: Record<string, number>;
  contracts: {
    active: number;
    expired: number;
    terminated: number;
    total: number;
    by_status: Record<string, number>;
  };
  active_contract_value_by_currency: Record<string, number> | null;
  first_executed_at: string | null;
  latest_executed_at: string | null;
};

export type MergeRequestRow = {
  id: string;
  source_id: string;
  source_reference: string | null;
  source_legal_name: string | null;
  target_id: string;
  target_reference: string | null;
  target_legal_name: string | null;
  reason: string;
  proposed_by_id: string;
  proposed_by: string | null;
  status: string;
  decided_by_id: string | null;
  decided_by: string | null;
  decided_at: string | null;
  decision_reason: string | null;
  created_at: string;
};

export type OrganisationSignatoryRow = {
  id: string;
  entity_code: string;
  name: string;
  title: string;
  email: string | null;
  authority_limit_ngn: number | null;
  active: boolean;
  created_at: string;
  updated_at: string;
};

export type ConnectorMasterRow = {
  id?: string;
  code: string;
  name: string;
  purpose: string;
  provider: string | null;
  data_scope: string | null;
  retention: string | null;
  sub_processors: string[];
  environment: string;
  revoked_at: string | null;
  revoked_by_id: string | null;
  revocation_reason: string | null;
  direction: string;
  permitted_data_classes: string[];
  scopes: string[];
  review_date: string | null;
  review_overdue: boolean;
  owner_id: string | null;
  owner: string | null;
  calls: number;
  active: boolean;
};

export type ConnectorHealth = {
  environment: string;
  problems: string[];
};

export type LegalHoldRow = {
  id: string;
  entity: string;
  object_type: string;
  object_id: string;
  object_reference: string | null;
  reason: string;
  issued_by_id: string;
  issued_by: string | null;
  issued_at: string;
  released_by_id: string | null;
  released_by: string | null;
  released_at: string | null;
  release_reason: string | null;
  status: string;
};

export type DisposalRow = {
  id: string;
  entity: string;
  object_type: string;
  object_id: string;
  object_reference: string | null;
  category: string;
  trigger_date: string | null;
  disposal_due: string | null;
  status: string;
  decided_by_id: string | null;
  decided_by: string | null;
  decided_at: string | null;
  decision_reason: string | null;
  disposed_at: string | null;
  evidence: Record<string, unknown> | null;
};

export type MatterExportResult = {
  export_id: string;
  token: string;
  download_url: string;
  expires_at: string;
  matter_id: string;
  matter_number: string;
};
