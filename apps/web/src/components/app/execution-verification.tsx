"use client";

import * as React from "react";
import {
  Button,
  Card,
  CardBody,
  CardHeader,
  Field,
  Input,
  Notice,
  Refusal,
  Select,
  Textarea,
} from "@/components/ui";
import { api, postForm } from "@/lib/api";
import { useAction, useApi } from "@/lib/hooks";
import type {
  ExecutionProposal,
  VerificationFields,
  VerificationOut,
} from "@/lib/types-records";
import type { Term } from "@/lib/types";
import { formatDate, formatDateTime } from "@/lib/utils";

const DATE_FIELDS = [
  { name: "signing_date", label: "Signing date", required: true },
  { name: "effective_date", label: "Effective date", required: true },
  { name: "start_date", label: "Start date", required: false },
  { name: "end_date", label: "End date", required: false },
  { name: "renewal_date", label: "Renewal date", required: false },
  { name: "termination_deadline", label: "Termination deadline", required: false },
] as const;

type DateFieldName = (typeof DATE_FIELDS)[number]["name"];

function today(): string {
  return new Date().toISOString().slice(0, 10);
}

export function ExecutionVerification({
  contractId,
  agreementTypes,
  onVerified,
}: Readonly<{
  contractId: string;
  agreementTypes: Term[];
  onVerified: () => void;
}>) {
  const verification = useApi<VerificationOut>(`/contracts/${contractId}/verification`, [
    contractId,
  ]);
  const [fields, setFields] = React.useState<VerificationFields | null>(null);
  const [confirm, setConfirm] = React.useState(false);
  const [quotes, setQuotes] = React.useState<Partial<Record<DateFieldName, string>>>({});
  const [notes, setNotes] = React.useState("");
  const [proposed, setProposed] = React.useState(false);
  const [verified, setVerified] = React.useState<VerificationOut | null>(null);
  const [file, setFile] = React.useState<File | null>(null);
  const [clientErrors, setClientErrors] = React.useState<Record<string, string>>({});

  React.useEffect(() => {
    if (verification.data && fields === null) setFields(verification.data.fields);
  }, [verification.data, fields]);

  const attach = useAction(async () => {
    if (!file) return;
    const body = new FormData();
    body.append("file", file);
    await postForm(`/contracts/${contractId}/signed-file`, body);
    setFile(null);
    verification.reload();
  });

  const propose = useAction(async () => {
    const result = await api<ExecutionProposal>(
      `/contracts/${contractId}/verification/propose`,
      { method: "POST" },
    );
    if (result.status !== "ok") {
      setNotes(result.detail ?? "The proposal failed.");
      return;
    }
    const nextQuotes: Partial<Record<DateFieldName, string>> = {};
    setFields((current) => {
      const base = current ?? ({} as VerificationFields);
      const next: VerificationFields = { ...base };
      for (const { name } of DATE_FIELDS) {
        const value = result[name];
        if (value?.value) {
          next[name] = value.value;
          if (value.quote) nextQuotes[name] = value.quote;
        }
      }
      if (typeof result.notice_period_days === "number") {
        next.notice_period_days = result.notice_period_days;
      }
      return next;
    });
    setQuotes(nextQuotes);
    setNotes(result.notes ?? "");
    setProposed(true);
  });

  const verify = useAction(async () => {
    if (!fields) return;
    const errors = validate(fields, confirm);
    setClientErrors(errors);
    if (Object.keys(errors).length > 0) return;
    const result = await api<VerificationOut>(`/contracts/${contractId}/verify`, {
      method: "POST",
      body: { ...fields, confirm: true },
    });
    setVerified(result);
    onVerified();
  });

  const data = verification.data;
  if (verification.loading && !data) return null;
  if (verified) {
    return (
      <Card>
        <CardHeader title="Verification" />
        <CardBody>
          <Notice tone="good">
            Verified by {verified.verified_by?.name ?? "Legal"} on{" "}
            {formatDateTime(verified.verified_at)}.
          </Notice>
        </CardBody>
      </Card>
    );
  }
  if (!data || data.status !== "verification_required") return null;

  const serverErrors = verify.error?.problem.field_errors ?? {};
  const errorFor = (name: string) => clientErrors[name] ?? serverErrors[name];

  const set = <K extends keyof VerificationFields>(name: K, value: VerificationFields[K]) => {
    setFields((current) => (current ? { ...current, [name]: value } : current));
    setClientErrors((current) => {
      if (!current[name]) return current;
      const next = { ...current };
      delete next[name];
      return next;
    });
  };

  return (
    <Card>
      <CardHeader
        title="Verification"
        subtitle="Legal confirms the signed file and records what it says. The agreement is not executed until that record exists."
      />
      <CardBody className="grid gap-4">
        <ul className="grid gap-2">
          {data.checks.map((check) => (
            <li key={check.key} className="flex items-start gap-2 text-sm">
              <span aria-hidden className={check.ok ? "text-good" : "text-destructive"}>
                {check.ok ? "\u2713" : "\u2717"}
              </span>
              <span>
                <span className="font-medium">{check.label}.</span>{" "}
                <span className="text-muted-foreground">{check.detail}</span>
              </span>
            </li>
          ))}
        </ul>

        {!data.can_verify ? (
          <Notice tone="warn">
            {data.cannot_verify_reason ??
              "Only a Legal Associate or the Head of Legal can verify this execution, and not the person who recorded it."}
          </Notice>
        ) : null}

        <div className="flex flex-wrap items-center gap-3">
          <Button onClick={() => void propose.run()} disabled={propose.busy || !data.can_verify}>
            {propose.busy ? "Reading the signed file" : "Propose from the signed file"}
          </Button>
          {proposed ? (
            <span className="text-xs text-muted-foreground">
              Proposed values are prefilled. Check each one against the file before verifying.
            </span>
          ) : null}
        </div>
        {propose.error ? (
          <Refusal title="The proposal failed" reason={propose.error.message} />
        ) : null}

        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Agreement type" required error={errorFor("agreement_type")}>
            <Select
              value={fields?.agreement_type ?? ""}
              onChange={(event) => set("agreement_type", event.target.value || null)}
            >
              <option value="">Choose the type</option>
              {agreementTypes.map((term) => (
                <option key={term.key} value={term.key}>
                  {term.label}
                </option>
              ))}
            </Select>
          </Field>
          <Field
            label="Agreement sub-type"
            hint="Only where the matter carries one."
            error={errorFor("agreement_subtype")}
          >
            <Input
              value={fields?.agreement_subtype ?? ""}
              onChange={(event) => set("agreement_subtype", event.target.value || null)}
            />
          </Field>
          {DATE_FIELDS.map(({ name, label, required }) => (
            <Field
              key={name}
              label={label}
              required={required}
              error={errorFor(name)}
              hint={quotes[name] ? `From the file: \u201c${quotes[name]}\u201d` : null}
            >
              <Input
                type="date"
                value={fields?.[name] ?? ""}
                onChange={(event) => set(name, event.target.value || null)}
              />
            </Field>
          ))}
          <Field label="Notice period (days)" error={errorFor("notice_period_days")}>
            <Input
              type="number"
              min={0}
              max={3650}
              value={fields?.notice_period_days ?? ""}
              onChange={(event) =>
                set("notice_period_days", event.target.value ? Number(event.target.value) : null)
              }
            />
          </Field>
        </div>

        {notes ? <p className="text-sm text-muted-foreground">{notes}</p> : null}

        <label className="flex items-start gap-2 text-sm">
          <input
            type="checkbox"
            checked={confirm}
            onChange={(event) => setConfirm(event.target.checked)}
          />
          <span>
            I checked these dates and parties against the signed file, and they are what it says.
          </span>
        </label>
        {errorFor("confirm") ? (
          <p className="text-xs text-destructive">{errorFor("confirm")}</p>
        ) : null}

        <div className="flex flex-wrap items-center gap-3">
          <Button
            variant="primary"
            onClick={() => void verify.run()}
            disabled={verify.busy || !data.can_verify}
          >
            {verify.busy ? "Recording" : "Verify the execution"}
          </Button>
          {data.recorded_by ? (
            <span className="text-xs text-muted-foreground">
              Execution recorded by {data.recorded_by.name}.
            </span>
          ) : null}
        </div>
        {verify.error ? (
          <Refusal
            title="That verification was refused"
            reason={verify.error.message}
            reasons={verify.error.reasons}
          />
        ) : null}

        <div className="grid gap-2 border-t pt-4">
          <Field label="Attach the signed file" hint="PDF or DOCX, scanned for unsafe content.">
            <Input
              type="file"
              accept=".pdf,.doc,.docx"
              onChange={(event) => setFile(event.target.files?.[0] ?? null)}
            />
          </Field>
          <div className="flex flex-wrap items-center gap-3">
            <Button onClick={() => void attach.run()} disabled={!file || attach.busy}>
              {attach.busy ? "Uploading" : "Attach the signed file"}
            </Button>
            <span className="text-xs text-muted-foreground">
              The checklist reads the file when one is attached.
            </span>
          </div>
          {attach.error ? (
            <Refusal title="That file was refused" reason={attach.error.message} />
          ) : null}
        </div>
      </CardBody>
    </Card>
  );
}

function validate(fields: VerificationFields, confirm: boolean): Record<string, string> {
  const errors: Record<string, string> = {};
  if (!fields.agreement_type) errors.agreement_type = "Choose the agreement type.";
  if ((fields.agreement_subtype ?? "").length > 128) {
    errors.agreement_subtype = "Keep this to 128 characters.";
  }
  if (!fields.signing_date) errors.signing_date = "The signing date is required.";
  else if (fields.signing_date > today()) errors.signing_date = "The signing date cannot be in the future.";
  if (!fields.effective_date) errors.effective_date = "The effective date is required.";
  else if (fields.signing_date && fields.effective_date < fields.signing_date) {
    errors.effective_date = "The effective date cannot be before the signing date.";
  }
  if (fields.start_date && fields.end_date && fields.end_date < fields.start_date) {
    errors.end_date = "The end date cannot be before the start date.";
  }
  if (fields.effective_date && fields.end_date && fields.end_date < fields.effective_date) {
    errors.end_date = "The end date cannot be before the effective date.";
  }
  if (fields.start_date && fields.renewal_date && fields.renewal_date < fields.start_date) {
    errors.renewal_date = "The renewal date cannot be before the start date.";
  }
  if (fields.end_date && fields.renewal_date && fields.renewal_date > fields.end_date) {
    errors.renewal_date = "The renewal date cannot be after the end date.";
  }
  if (
    fields.end_date &&
    fields.termination_deadline &&
    fields.termination_deadline > fields.end_date
  ) {
    errors.termination_deadline = "The termination deadline cannot be after the end date.";
  }
  if (
    fields.notice_period_days !== null &&
    fields.notice_period_days !== undefined &&
    (fields.notice_period_days < 0 || fields.notice_period_days > 3650)
  ) {
    errors.notice_period_days = "Use a number of days between 0 and 3,650.";
  }
  if (!confirm) errors.confirm = "Confirm that you checked the values against the signed file.";
  return errors;
}
