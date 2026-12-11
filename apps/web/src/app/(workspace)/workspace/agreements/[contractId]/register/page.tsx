"use client";

import * as React from "react";

import { AgreementHeader } from "@/components/app/agreement-header";
import { ExecutionVerification } from "@/components/app/execution-verification";
import { useRoles, useSession } from "@/components/app/session";
import {
  Button,
  Card,
  CardBody,
  CardHeader,
  Field,
  Input,
  Mono,
  Notice,
  Refusal,
  Select,
  Spinner,
  Textarea,
} from "@/components/ui";
import { api } from "@/lib/api";
import { useAction, useApi, useRouteParams } from "@/lib/hooks";
import type { Contract, UserRow, Vocabulary } from "@/lib/types";
import { formatDate } from "@/lib/utils";

/*
  The register entry, section 14 of the guide.

  These columns existed and had nowhere to be edited, which is the same as not
  existing. The two that matter are the owner and the department: an agreement
  with no named owner and no recorded department is one nobody can be asked
  about, and that is the whole reason the register lived in a spreadsheet.

  Ending an agreement is not here. It goes through closure, which checks that
  the data came back.
*/
const IMPORT_LABELS: Record<string, string> = {
  import_pending: "Imported, awaiting Head of Legal approval",
  import_refused: "Import refused",
};

function ImportDecision({
  contractId,
  importedByMe,
  onDecided,
}: Readonly<{ contractId: string; importedByMe: boolean; onDecided: () => void }>) {
  const [reason, setReason] = React.useState("");
  const [error, setError] = React.useState<string | null>(null);
  const field = React.useRef<HTMLTextAreaElement>(null);

  const decide = useAction(async (approve: boolean) => {
    await api(`/contracts/${contractId}/import-decision`, {
      method: "POST",
      body: { approve, reason: reason.trim() },
    });
    setReason("");
    onDecided();
  });

  function submit(approve: boolean) {
    const length = reason.trim().length;
    const problem =
      length < 10
        ? "Give a reason of at least 10 characters."
        : length > 500
          ? "Keep the reason to 500 characters."
          : null;
    setError(problem);
    if (problem) {
      field.current?.focus();
      return;
    }
    void decide.run(approve);
  }

  if (importedByMe) {
    return (
      <p className="text-sm text-muted-foreground">
        You imported this agreement, so another Head of Legal approves it.
      </p>
    );
  }

  const serverReason = decide.error?.fieldErrors.reason;
  return (
    <div className="space-y-3">
      <Field
        label="Reason"
        required
        hint="Recorded with the decision. Between 10 and 500 characters."
        error={error ?? serverReason}
      >
        <Textarea
          ref={field}
          value={reason}
          maxLength={500}
          onChange={(event) => {
            setReason(event.target.value);
            setError(null);
          }}
          className="min-h-[4rem] leading-relaxed"
        />
      </Field>
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="primary" loading={decide.busy} disabled={decide.busy} onClick={() => submit(true)}>
          Approve the import
        </Button>
        <Button variant="destructive" disabled={decide.busy} onClick={() => submit(false)}>
          Refuse the import
        </Button>
        {decide.error && !serverReason ? (
          <span className="text-sm text-destructive">{decide.error.message}</span>
        ) : null}
      </div>
    </div>
  );
}

export default function RegisterEntry() {
  const { contractId } = useRouteParams<{ contractId: string }>();
  const { has } = useRoles();
  const { me } = useSession();

  const contract = useApi<Contract>(`/contracts/${contractId}`, [contractId]);
  const users = useApi<UserRow[]>("/users");
  const vocabulary = useApi<Vocabulary>("/lifecycle/vocabulary");

  const [form, setForm] = React.useState<Record<string, string>>({});
  const [saved, setSaved] = React.useState(false);

  React.useEffect(() => {
    const record = contract.data;
    if (!record) return;
    setForm({
      user_department: record.user_department ?? "",
      contract_owner_id: record.contract_owner_name ? "" : "",
      payment_terms: record.payment_terms ?? "",
      key_deliverables: record.key_deliverables ?? "",
      termination_deadline: record.termination_deadline ?? "",
      remarks: record.remarks ?? "",
      status: record.status,
    });
  }, [contract.data]);

  const save = useAction(async () => {
    await api(`/contracts/${contractId}/register`, {
      method: "PATCH",
      body: {
        user_department: form.user_department || null,
        contract_owner_id: form.contract_owner_id || null,
        payment_terms: form.payment_terms || null,
        key_deliverables: form.key_deliverables || null,
        termination_deadline: form.termination_deadline || null,
        remarks: form.remarks || null,
        status: form.status || null,
      },
    });
    setSaved(true);
    contract.reload();
  });

  function set(name: string, value: string) {
    setSaved(false);
    setForm((previous) => ({ ...previous, [name]: value }));
  }

  if (contract.loading) return <Spinner />;
  if (contract.error || !contract.data) {
    return <Refusal title="That agreement is not available to you" reason={contract.error?.message} />;
  }

  const record = contract.data;
  const live = ["executed", "active", "in_closure"];
  const importLabel = IMPORT_LABELS[record.status];
  const canEdit = has("counsel", "head_of_legal") && !importLabel;
  const recordedBy = (record as Contract & { recorded_by_id?: string | null }).recorded_by_id;

  return (
    <div className="space-y-5">
      <AgreementHeader
        contractId={contractId}
        title="Register entry"
        subtitle="How the organisation finds and runs this agreement, as against what the parties agreed."
      />

      <Card>
        <CardHeader
          title="Versions used"
          subtitle="What this agreement was drafted and reviewed against, kept with it."
        />
        <CardBody className="grid gap-2 text-sm sm:grid-cols-3">
          <div>
            <p className="text-xs text-muted-foreground">Template version</p>
            <Mono>{record.template_version_ref ?? "Not recorded"}</Mono>
          </div>
          <div>
            <p className="text-xs text-muted-foreground">Playbook version</p>
            <Mono>{record.playbook_version_ref ?? "Not recorded"}</Mono>
          </div>
          <div>
            <p className="text-xs text-muted-foreground">Clause versions</p>
            {(record.clause_versions ?? []).length === 0 ? (
              <span>Not recorded</span>
            ) : (
              <ul className="space-y-0.5">
                {(record.clause_versions ?? []).map((reference) => (
                  <li key={reference}>
                    <Mono>{reference}</Mono>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </CardBody>
      </Card>

      {record.status === "import_pending" ? (
        <Card>
          <CardHeader
            title="Imported, waiting for Head of Legal approval"
            subtitle="A historical import enters the register only once the Head of Legal approves it. Until then the register entry cannot be edited."
          />
          <CardBody>
            {has("head_of_legal") ? (
              <ImportDecision
                contractId={contractId}
                importedByMe={Boolean(me && recordedBy && recordedBy === me.id)}
                onDecided={() => contract.reload()}
              />
            ) : (
              <p className="text-sm text-muted-foreground">
                Nothing to do here until the Head of Legal decides.
              </p>
            )}
          </CardBody>
        </Card>
      ) : null}
      {record.status === "import_refused" ? (
        <Notice tone="bad" title="Import refused">
          The Head of Legal refused this historical import, so it is not part of the register.
        </Notice>
      ) : null}

      {record.status === "verification_required" ? (
        <ExecutionVerification
          contractId={contractId}
          agreementTypes={vocabulary.data?.agreement_types ?? []}
          onVerified={() => contract.reload()}
        />
      ) : null}

      {saved ? (
        <Notice tone="good" title="Recorded">
          The register entry for {record.reference} was updated.
        </Notice>
      ) : null}
      {save.error ? (
        <Refusal
          title="That was not recorded"
          reason={save.error.message}
          reasons={save.error.reasons}
        />
      ) : null}

      <Card>
        <CardHeader
          title="Who owns it"
          subtitle="An agreement with no named owner and no recorded department is one nobody can be asked about."
        />
        <CardBody className="grid gap-4 sm:grid-cols-2">
          <Field label="User department" hint="The team that runs it day to day.">
            <Input
              value={form.user_department ?? ""}
              readOnly={!canEdit}
              onChange={(event) => set("user_department", event.target.value)}
              placeholder="Engineering"
            />
          </Field>
          <Field
            label="Contract owner"
            hint={
              record.contract_owner_name
                ? `Currently ${record.contract_owner_name}.`
                : "Nobody is named yet."
            }
          >
            <Select
              value={form.contract_owner_id ?? ""}
              disabled={!canEdit}
              onChange={(event) => set("contract_owner_id", event.target.value)}
            >
              <option value="">Leave as it is</option>
              {(users.data ?? [])
                .filter((person) => person.active)
                .map((person) => (
                  <option key={person.id} value={person.id}>
                    {person.name}
                  </option>
                ))}
            </Select>
          </Field>
        </CardBody>
      </Card>

      <Card>
        <CardHeader title="What it requires" />
        <CardBody className="space-y-4">
          <Field label="Key deliverables">
            <Textarea
              value={form.key_deliverables ?? ""}
              readOnly={!canEdit}
              onChange={(event) => set("key_deliverables", event.target.value)}
              className="min-h-[5rem] leading-relaxed"
            />
          </Field>
          <Field label="Payment terms">
            <Textarea
              value={form.payment_terms ?? ""}
              readOnly={!canEdit}
              onChange={(event) => set("payment_terms", event.target.value)}
              className="min-h-[4rem] leading-relaxed"
            />
          </Field>
        </CardBody>
      </Card>

      <Card>
        <CardHeader title="Dates and status" />
        <CardBody className="grid gap-4 sm:grid-cols-2">
          <Field
            label="Termination deadline"
            hint="The last day notice can be given. Derived from the end date and the notice period, and overridable, because a contract naming a date in words beats the arithmetic."
          >
            <Input
              type="date"
              value={form.termination_deadline ?? ""}
              readOnly={!canEdit}
              onChange={(event) => set("termination_deadline", event.target.value)}
            />
          </Field>
          <Field
            label="Status"
            hint="Ending an agreement goes through closure, which checks that the data came back."
          >
            <Select
              value={form.status ?? ""}
              disabled={!canEdit}
              onChange={(event) => set("status", event.target.value)}
            >
              {importLabel ? <option value={record.status}>{importLabel}</option> : null}
              {(vocabulary.data?.contract_statuses ?? [])
                .filter((term) => live.includes(term.key))
                .map((term) => (
                  <option key={term.key} value={term.key}>
                    {term.label}
                  </option>
                ))}
            </Select>
          </Field>
          <div className="sm:col-span-2">
            <Field label="Remarks">
              <Textarea
                value={form.remarks ?? ""}
                readOnly={!canEdit}
                onChange={(event) => set("remarks", event.target.value)}
                className="min-h-[4rem] leading-relaxed"
              />
            </Field>
          </div>
        </CardBody>
      </Card>

      <div className="flex flex-wrap items-center gap-3">
        {canEdit ? (
          <Button variant="primary" disabled={save.busy} loading={save.busy} onClick={() => void save.run()}>
            Record it
          </Button>
        ) : (
          <span className="text-sm text-muted-foreground">
            {importLabel
              ? "The register entry can be edited once the import is approved."
              : "Legal keeps the register."}
          </span>
        )}
        {record.effective_date ? (
          <span className="text-xs text-muted-foreground">
            {`Effective ${formatDate(record.effective_date)}`}
          </span>
        ) : null}
      </div>
    </div>
  );
}
