/* The browser's copy of identity_problems in apps/api/app/api/v1/counterparties.py.
   The server repeats every check and its answer is the one that counts. */

export const NAME_LIMIT = 255;
export const REGISTRATION_LIMIT = 64;
export const ADDRESS_LIMIT = 500;

export type IdentityDraft = {
  legal_name?: string;
  registration_number?: string;
  registered_address?: string;
};

export function identityProblems(draft: IdentityDraft): Record<string, string> {
  const problems: Record<string, string> = {};
  if (draft.legal_name !== undefined) {
    const name = draft.legal_name.split(/\s+/).filter(Boolean).join(" ");
    if (name.length < 2)
      problems.legal_name = "Enter the counterparty's full legal name.";
    else if (name.length > NAME_LIMIT)
      problems.legal_name = `Keep the legal name to ${NAME_LIMIT} characters or fewer.`;
  }
  if ((draft.registration_number ?? "").trim().length > REGISTRATION_LIMIT)
    problems.registration_number = `Keep the registration number to ${REGISTRATION_LIMIT} characters or fewer.`;
  if ((draft.registered_address ?? "").trim().length > ADDRESS_LIMIT)
    problems.registered_address = `Keep the address to ${ADDRESS_LIMIT} characters or fewer.`;
  return problems;
}

export type PartyChangeImpact = {
  fields: string[];
  matters: number;
  drafts: number;
  approvals: number;
  matter_numbers: string[];
};

export type PartySnapshot = {
  legal_name: string;
  counterparty_type: string | null;
  registration_number: string | null;
  registered_address: string | null;
  jurisdiction: string | null;
  signatory_name: string | null;
  signatory_title: string | null;
  taken_at: string;
  source: "execution" | "migration" | "import";
};

export const FIELD_LABELS: Record<string, string> = {
  legal_name: "legal name",
  registration_number: "registration number",
  registered_address: "registered address",
};
