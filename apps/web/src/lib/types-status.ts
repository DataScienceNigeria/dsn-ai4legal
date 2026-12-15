import type { TimelineEntry } from "@/lib/types";

export type RequesterStatus =
  | "Received"
  | "Under review"
  | "More information required"
  | "In progress"
  | "On hold"
  | "Awaiting internal approval"
  | "Awaiting signature"
  | "Completed"
  | "Closed";

export type AwaitingConfirmation = {
  approval_id: string;
  document_name: string;
  due_at: string | null;
  changes_requested: string | null;
};

export type RequestStatus = {
  id: string;
  reference: string;
  subject: string;
  status: RequesterStatus;
  next_action_by: string | null;
  owner_first_name: string | null;
  requested_date: string | null;
  agreed_date: string | null;
  date_state: "not_confirmed" | "on_track" | "overdue";
  overdue_since: string | null;
  revised: boolean;
  revised_at: string | null;
  last_update: string;
  matter_number: string | null;
  timeline: TimelineEntry[];
  awaiting_confirmation: AwaitingConfirmation | null;
  request_type_code: string | null;
  legal_note: string | null;
  editable: boolean;
  returned: boolean;
  can_request_change: boolean;
  out_for_signature: boolean;
  can_raise_again: boolean;
  changes: RequestedChange[];
};

export type RequestedChange = {
  id: string;
  reference: string;
  proposed_change: string;
  reason: string;
  status: "pending" | "applied" | "declined" | "withdrawn";
  response: string | null;
  created_at: string;
  decided_at: string | null;
  requested_by_name: string | null;
  decided_by_name: string | null;
  hold: "out_for_signature" | "finished" | null;
};
