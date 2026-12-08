"use client";

import * as React from "react";

import {
  Button,
  Field,
  Modal,
  Notice,
  Refusal,
  Textarea,
} from "@/components/ui";
import { api } from "@/lib/api";
import { FIELD_LABELS } from "@/lib/counterparty";
import { useAction } from "@/lib/hooks";
import type { DocumentRecord } from "@/lib/types";
import { formatDateTime } from "@/lib/utils";

const REASON_LIMIT = 1000;

function fieldList(fields: string[]) {
  return fields.map((field) => FIELD_LABELS[field] ?? field).join(", ");
}

export function PartyDetailsFlag({
  document,
  canConfirm,
  onChange,
}: Readonly<{
  document: DocumentRecord;
  canConfirm: boolean;
  onChange: () => void;
}>) {
  const [open, setOpen] = React.useState(false);
  const [reason, setReason] = React.useState("");
  const tooLong = reason.trim().length > REASON_LIMIT;

  const confirm = useAction(async () => {
    await api(`/documents/${document.id}/party-details-confirm`, {
      method: "POST",
      body: { reason: reason.trim() || null },
    });
    setOpen(false);
    setReason("");
    onChange();
  });

  const changed = document.party_details_changed;
  const cleared = document.party_details_cleared;

  if (!changed) {
    if (!cleared) return null;
    return (
      <Notice tone="info" title="Party details checked">
        {cleared.how === "confirmed"
          ? `${cleared.by} confirmed on ${formatDateTime(cleared.at)} that the ${fieldList(cleared.fields)} in this draft is still correct.${cleared.reason ? ` Reason: ${cleared.reason}` : ""}`
          : `Cleared by regeneration on ${formatDateTime(cleared.at)}.`}
      </Notice>
    );
  }

  const register = changed.register ?? {};
  return (
    <>
      <Notice tone="bad" title="Party details changed">
        <span data-testid="party-details-changed">
          {`The counterparty's ${fieldList(changed.fields)} changed in the register on ${formatDateTime(changed.at)} (${changed.by}). The register now reads: ${changed.fields.map((field) => `${FIELD_LABELS[field] ?? field} "${register[field] ?? "none"}"`).join(", ")}. Approvals on this draft were invalidated. Regenerate the draft, or confirm the party details are still correct, before approval or signature.`}
        </span>
        {canConfirm ? (
          <div className="mt-2">
            <Button size="sm" onClick={() => setOpen(true)}>
              Party details still correct
            </Button>
          </div>
        ) : null}
      </Notice>
      <Modal
        open={open}
        title="Confirm the party details are still correct"
        subtitle="Recorded on the audit trail. The draft can then be routed for approval again without regeneration."
        width="sm"
        onClose={() => setOpen(false)}
        footer={
          <>
            <Button onClick={() => setOpen(false)} disabled={confirm.busy}>
              Cancel
            </Button>
            <Button
              variant="primary"
              disabled={tooLong}
              loading={confirm.busy}
              onClick={() => void confirm.run()}
            >
              Confirm still correct
            </Button>
          </>
        }
      >
        <Field
          label="Reason (optional)"
          hint="For example, the register change was a typo correction."
          error={
            tooLong
              ? `Keep the reason to ${REASON_LIMIT} characters or fewer.`
              : (confirm.error?.fieldErrors?.reason ?? null)
          }
        >
          <Textarea
            value={reason}
            onChange={(event) => setReason(event.target.value)}
          />
        </Field>
        {confirm.error && !confirm.error.fieldErrors?.reason ? (
          <Refusal
            title="The confirmation was refused"
            reason={confirm.error.message}
          />
        ) : null}
      </Modal>
    </>
  );
}
