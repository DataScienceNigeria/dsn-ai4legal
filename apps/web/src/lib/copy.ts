import type { Tone } from "@/components/ui";

export const TERMS = {
  status: {
    submitted: "Received",
    in_triage: "Under review",
    returned_for_information: "More information required",
    accepted: "In progress",
    drafting: "In progress",
    in_review: "In progress",
    escalated: "In progress",
    on_hold: "On hold",
    in_approval: "Awaiting internal approval",
    awaiting_signature: "Awaiting signature",
    executed: "Completed",
    active: "Completed",
    amended: "Completed",
    expired: "Closed",
    terminated: "Closed",
    archived: "Closed",
    closed_without_matter: "Closed",
  } as Record<string, string>,
  requesterStatus: {
    Received: "Received",
    "Under review": "Under review",
    "More information required": "More information required",
    "In progress": "In progress",
    "On hold": "On hold",
    "Awaiting internal approval": "Awaiting internal approval",
    "Awaiting signature": "Awaiting signature",
    Completed: "Completed",
    Closed: "Closed",
  } as Record<string, string>,
  recordClass: {
    live: "Live",
    test: "Test",
    demo: "Demo",
    training: "Training",
    precedent: "Precedent",
    historical: "Historical",
  } as Record<string, string>,
  stage: {
    completed: "Completed matter",
    generated_document: "Generated document",
    ai_output: "AI output",
    executed: "Executed contract",
    in_progress: "In progress",
    pending: "Pending",
    reviewed: "Reviewed",
  } as Record<string, string>,
  button: {
    save: "Save",
    cancel: "Cancel",
    viewRecords: "View records",
    aboutThisFigure: "About this figure",
  } as Record<string, string>,
};

export const REQUESTER_STATUS_TONE: Record<string, Tone> = {
  Received: "neutral",
  "Under review": "info",
  "More information required": "warn",
  "In progress": "info",
  "On hold": "warn",
  "Awaiting internal approval": "info",
  "Awaiting signature": "info",
  Completed: "good",
  Closed: "neutral",
};

export const COUNTERPARTY_CLASS_LABELS: Record<string, string> = {
  no_counterparty: "No counterparty",
  "no counterparty": "No counterparty",
  customer: "Customer",
  supplier: "Supplier",
  partner: "Partner",
  vendor: "Vendor",
};

export const AGREEMENT_TYPE_LABELS: Record<string, string> = {
  service_agreement: "Service Agreement",
  consultancy_agreement: "Consultancy Agreement",
  vendor_supplier_agreement: "Vendor or Supplier Agreement",
  partnership_agreement: "Partnership Agreement",
  research_collaboration_agreement: "Research or Collaboration Agreement",
  nda_mutual: "Non-disclosure Agreement, mutual",
  nda_one_sided: "Non-disclosure Agreement, one-sided",
  data_sharing_agreement: "Data Sharing or Data Processing Agreement",
  memorandum_of_understanding: "Memorandum of Understanding",
  grant_agreement: "Grant Agreement",
  programme_community_participation: "Programme and Community Participation",
  content_media_ip: "Content, Media and Intellectual Property",
  other: "Other",
  dsn_revision: "DSN revision",
};

export const OUTCOME_LABELS: Record<string, string> = {
  sound: "Sound",
  minor_issue: "Minor issue",
  material_issue: "Material issue",
  reviewed: "Reviewed",
};

export const DOCUMENT_TYPE_LABELS: Record<string, string> = {
  draft: "Draft",
  counterparty: "Counterparty paper",
  dsn_revision: "DSN revision",
  redline: "Redline",
  executed: "Executed",
  evidence: "Evidence",
  correspondence: "Correspondence",
};

export function labelFor(map: Record<string, string>, value: string | null | undefined): string {
  if (!value) return "Not stated";
  return map[value] ?? value.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

export function humanLabel(value: string | null | undefined): string {
  return labelFor({}, value);
}
