"use client";

import * as React from "react";
import { useRoles } from "@/components/app/session";
import { Button, Field, Modal, Refusal, Select, Textarea } from "@/components/ui";
import { RECORD_CLASS_OPTIONS } from "@/components/app/record-class-badge";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";

export function RecordClassDialog({
  kind,
  recordId,
  current,
  open,
  onClose,
  onDone,
}: Readonly<{
  kind: "matter" | "counterparty" | "contract" | "document" | "template" | "request";
  recordId: string;
  current?: string | null;
  open: boolean;
  onClose: () => void;
  onDone: () => void;
}>) {
  const [recordClass, setRecordClass] = React.useState(current ?? "live");
  const [reason, setReason] = React.useState("");
  const [errors, setErrors] = React.useState<Record<string, string>>({});

  React.useEffect(() => {
    if (open) {
      setRecordClass(current ?? "live");
      setReason("");
      setErrors({});
    }
  }, [open, current]);

  const save = useAction(async () => {
    const problems: Record<string, string> = {};
    if (recordClass === (current ?? "live")) {
      problems.record_class = "Choose a different record type.";
    }
    if (reason.trim().length < 10 || reason.trim().length > 2000) {
      problems.reason = "Give a reason between 10 and 2000 characters.";
    }
    setErrors(problems);
    if (Object.keys(problems).length > 0) return;
    await api(`/records/${kind}/${recordId}/record-class`, {
      method: "PATCH",
      body: { record_class: recordClass, reason },
    });
    onDone();
    onClose();
  });

  const serverErrors = save.error?.problem.field_errors ?? {};
  const errorFor = (name: string) => errors[name] ?? serverErrors[name];

  return (
    <Modal
      open={open}
      title="Change record type"
      subtitle="Test, demo and training records are kept out of live figures and can be cleaned up later. A live record that people still use cannot be made non-live."
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={save.busy} onClick={() => void save.run()}>
            {save.busy ? "Saving" : "Change the record type"}
          </Button>
        </>
      }
    >
      <div className="grid gap-3">
        <Field label="Record type" required error={errorFor("record_class")}>
          <Select value={recordClass} onChange={(event) => setRecordClass(event.target.value)}>
            {RECORD_CLASS_OPTIONS.map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </Select>
        </Field>
        <Field
          label="Why the record type changes"
          required
          hint="Ten characters or more. Kept in the audit trail."
          error={errorFor("reason")}
        >
          <Textarea value={reason} onChange={(event) => setReason(event.target.value)} />
        </Field>
        {save.error ? (
          <Refusal
            title="That record type change was refused"
            reason={save.error.message}
            reasons={save.error.reasons}
          />
        ) : null}
      </div>
    </Modal>
  );
}

export function RecordClassTrigger({
  kind,
  recordId,
  current,
  onDone,
}: Readonly<{
  kind: "matter" | "counterparty" | "contract" | "document" | "template" | "request";
  recordId: string;
  current?: string | null;
  onDone: () => void;
}>) {
  const { has } = useRoles();
  const [open, setOpen] = React.useState(false);
  if (!has("head_of_legal")) return null;
  return (
    <>
      <Button onClick={() => setOpen(true)}>Change record type</Button>
      <RecordClassDialog
        kind={kind}
        recordId={recordId}
        current={current}
        open={open}
        onClose={() => setOpen(false)}
        onDone={onDone}
      />
    </>
  );
}
