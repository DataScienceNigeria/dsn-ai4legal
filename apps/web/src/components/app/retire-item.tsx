"use client";

import * as React from "react";

import { useRoles } from "@/components/app/session";
import { Button, Field, Modal, Textarea } from "@/components/ui";
import { api, ApiError } from "@/lib/api";

export type RetirableKind = "clause" | "template" | "playbook";

export const REASON_MIN = 3;
export const REASON_MAX = 500;

export function reasonProblem(reason: string): string | null {
  const text = reason.trim().replace(/\s+/g, " ");
  if (text.length < REASON_MIN) return `Say why it is being retired, at least ${REASON_MIN} characters.`;
  if (text.length > REASON_MAX) return `Keep the reason to ${REASON_MAX} characters or fewer.`;
  return null;
}

export function RetireItem({
  kind,
  id,
  label,
  onDone,
  size = "sm",
}: Readonly<{
  kind: RetirableKind;
  id: string;
  label: string;
  onDone: (message: string) => void;
  size?: "sm" | "md";
}>) {
  const { has } = useRoles();
  const [open, setOpen] = React.useState(false);
  const [reason, setReason] = React.useState("");
  const [fieldError, setFieldError] = React.useState<string | null>(null);
  const [formError, setFormError] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);
  const fieldId = React.useId();

  if (!has("head_of_legal", "admin")) return null;

  const close = () => {
    setOpen(false);
    setReason("");
    setFieldError(null);
    setFormError(null);
  };

  const confirm = async () => {
    setFormError(null);
    const problem = reasonProblem(reason);
    setFieldError(problem);
    if (problem) {
      document.getElementById(fieldId)?.focus();
      return;
    }
    setBusy(true);
    try {
      const result = await api<{ message: string }>(`/library/${kind}/${id}/retire`, {
        method: "POST",
        body: { reason: reason.trim() },
      });
      close();
      onDone(result.message);
    } catch (exception) {
      if (exception instanceof ApiError && exception.fieldErrors.reason) {
        setFieldError(exception.fieldErrors.reason);
        document.getElementById(fieldId)?.focus();
      } else {
        setFormError(exception instanceof ApiError ? exception.message : "The delete could not be completed.");
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <Button size={size} variant="destructive" onClick={() => setOpen(true)}>
        Delete
      </Button>
      <Modal
        open={open}
        title={`Delete ${label}?`}
        subtitle={`The ${kind} is retired. It leaves the library, search and drafting, but past agreements keep their record of it. Head of Legal or an admin can restore it from Admin, Retired library items.`}
        width="sm"
        dismissible={!busy}
        onClose={close}
        footer={
          <div className="flex w-full flex-wrap items-center justify-end gap-2">
            {formError ? (
              <span role="alert" className="mr-auto text-xs text-destructive">
                {formError}
              </span>
            ) : null}
            <Button onClick={close} disabled={busy}>
              Cancel
            </Button>
            <Button variant="destructive" disabled={busy} onClick={() => void confirm()}>
              {busy ? "Deleting" : `Delete ${kind}`}
            </Button>
          </div>
        }
      >
        <Field
          label="Reason"
          hint={`Recorded in the audit trail. ${REASON_MIN} to ${REASON_MAX} characters.`}
          error={fieldError}
        >
          <Textarea
            id={fieldId}
            rows={3}
            maxLength={REASON_MAX + 50}
            value={reason}
            aria-invalid={Boolean(fieldError)}
            onChange={(event) => {
              setReason(event.target.value);
              if (fieldError) setFieldError(reasonProblem(event.target.value));
            }}
          />
        </Field>
      </Modal>
    </>
  );
}
