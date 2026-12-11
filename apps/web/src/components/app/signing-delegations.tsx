"use client";

import * as React from "react";

import { useRoles, useSession } from "@/components/app/session";
import { StepUpGate } from "@/components/app/step-up";
import {
  Button,
  Card,
  CardBody,
  CardHeader,
  Field,
  Input,
  Modal,
  Pill,
  Refusal,
  Select,
  Textarea,
} from "@/components/ui";
import { api, download } from "@/lib/api";
import { useAction, useApi } from "@/lib/hooks";
import type { DocumentRecord, UserRow } from "@/lib/types";
import { formatDateTime } from "@/lib/utils";

type SigningDelegation = {
  id: string;
  matter_id: string;
  document_id: string;
  document_name: string;
  document_hash: string;
  delegate_id: string;
  delegate_name: string;
  granted_by_name: string;
  reason: string;
  expires_at: string;
  revoked_at: string | null;
  live: boolean;
  covers_current_version: boolean;
};

const MAX_DAYS = 30;
const SIGNING_ROLES = ["head_of_legal", "management"];

function reasonProblem(reason: string): string | null {
  const length = reason.trim().length;
  if (length < 10) return "Give a reason of at least 10 characters.";
  if (length > 500) return "Keep the reason to 500 characters.";
  return null;
}

function localInput(date: Date): string {
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function expiryProblem(value: string): string | null {
  if (!value) return "Choose when the delegation ends.";
  const end = new Date(value);
  if (Number.isNaN(end.getTime())) return "Choose a valid date and time.";
  const now = Date.now();
  if (end.getTime() <= now) return "The end date must be in the future.";
  if (end.getTime() > now + MAX_DAYS * 24 * 60 * 60 * 1000)
    return `A signing delegation lasts at most ${MAX_DAYS} days.`;
  return null;
}

function focusFirst(container: HTMLElement | null, keys: string[]) {
  for (const key of keys) {
    const target = container?.querySelector<HTMLElement>(`[data-field="${key}"]`);
    if (target) {
      target.focus();
      return;
    }
  }
}

function stateOf(row: SigningDelegation): { label: string; tone: "good" | "warn" | "bad" | "neutral" } {
  if (row.revoked_at) return { label: "Revoked", tone: "neutral" };
  if (!row.live) return { label: "Expired", tone: "neutral" };
  if (!row.covers_current_version) return { label: "Document changed, covers nothing", tone: "warn" };
  return { label: "Live", tone: "good" };
}

function GrantDialog({
  matterId,
  entity,
  documents,
  open,
  onClose,
  onDone,
}: Readonly<{
  matterId: string;
  entity: string;
  documents: DocumentRecord[];
  open: boolean;
  onClose: () => void;
  onDone: () => void;
}>) {
  const { me } = useSession();
  const users = useApi<UserRow[]>(open ? "/users" : null, [open]);
  const [documentId, setDocumentId] = React.useState("");
  const [delegateId, setDelegateId] = React.useState("");
  const [expires, setExpires] = React.useState("");
  const [reason, setReason] = React.useState("");
  const [errors, setErrors] = React.useState<Record<string, string>>({});
  const form = React.useRef<HTMLDivElement>(null);

  const grant = useAction(async () => {
    await api(`/matters/${matterId}/signing-delegations`, {
      method: "POST",
      body: {
        document_id: documentId,
        delegate_id: delegateId,
        expires_at: new Date(expires).toISOString(),
        reason: reason.trim(),
      },
    });
    setDocumentId("");
    setDelegateId("");
    setExpires("");
    setReason("");
    setErrors({});
    onDone();
    onClose();
  });

  const server = grant.error?.fieldErrors ?? {};
  const errorFor = (key: string) => errors[key] || server[key] || null;
  const order = ["document_id", "delegate_id", "expires_at", "reason"];

  const people = (users.data ?? []).filter(
    (person) =>
      person.active &&
      person.id !== me?.id &&
      person.entities.includes(entity) &&
      person.roles.some((role) => SIGNING_ROLES.includes(role)),
  );
  const ours = documents.filter((document) => document.document_type !== "counterparty");

  const submit = () => {
    const found: Record<string, string> = {};
    if (!documentId) found.document_id = "Choose the approved document.";
    if (!delegateId) found.delegate_id = "Choose who may sign.";
    else if (delegateId === me?.id)
      found.delegate_id = "You cannot delegate signing authority to yourself.";
    const expiry = expiryProblem(expires);
    if (expiry) found.expires_at = expiry;
    const why = reasonProblem(reason);
    if (why) found.reason = why;
    setErrors(found);
    const first = order.filter((key) => found[key]);
    if (first.length) {
      focusFirst(form.current, first);
      return;
    }
    void grant.run();
  };

  const clear = (key: string) =>
    setErrors((previous) => {
      const next = { ...previous };
      delete next[key];
      return next;
    });

  const formLevel = grant.error && !Object.keys(server).length ? grant.error : null;

  return (
    <Modal
      open={open}
      title="Delegate signing authority"
      subtitle="A temporary permission for one approved version of one document. The person can read and sign that version and nothing else on the matter. If the document changes, the delegation covers nothing."
      onClose={onClose}
      footer={
        <div className="flex w-full flex-wrap items-center justify-end gap-2">
          {Object.keys(server).length ? (
            <span className="mr-auto text-sm text-destructive">{grant.error?.message}</span>
          ) : null}
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" loading={grant.busy} disabled={grant.busy} onClick={submit}>
            Delegate
          </Button>
        </div>
      }
    >
      <div ref={form} className="space-y-4">
        <Field
          label="Document"
          required
          error={errorFor("document_id")}
          hint="It must be fully approved. The delegation is bound to the version approved now."
        >
          <Select
            data-field="document_id"
            value={documentId}
            onChange={(event) => {
              setDocumentId(event.target.value);
              clear("document_id");
            }}
          >
            <option value="">Choose the document</option>
            {ours.map((document) => (
              <option key={document.id} value={document.id}>
                {document.name}, v{document.version}
              </option>
            ))}
          </Select>
        </Field>
        <Field
          label="Who may sign"
          required
          error={errorFor("delegate_id")}
          hint={
            users.data && people.length === 0
              ? `Nobody else in ${entity} holds the Head of Legal or Management role.`
              : "Another Head of Legal or a member of Management in this entity."
          }
        >
          <Select
            data-field="delegate_id"
            value={delegateId}
            onChange={(event) => {
              setDelegateId(event.target.value);
              clear("delegate_id");
            }}
          >
            <option value="">Choose a person</option>
            {people.map((person) => (
              <option key={person.id} value={person.id}>
                {person.name}
              </option>
            ))}
          </Select>
        </Field>
        <Field
          label="Ends"
          required
          error={errorFor("expires_at")}
          hint={`In your local time. At most ${MAX_DAYS} days from now.`}
        >
          <Input
            data-field="expires_at"
            type="datetime-local"
            min={localInput(new Date())}
            max={localInput(new Date(Date.now() + MAX_DAYS * 24 * 60 * 60 * 1000))}
            value={expires}
            onChange={(event) => {
              setExpires(event.target.value);
              clear("expires_at");
            }}
          />
        </Field>
        <Field
          label="Reason"
          required
          error={errorFor("reason")}
          hint="Between 10 and 500 characters. Recorded in the audit trail."
        >
          <Textarea
            data-field="reason"
            value={reason}
            maxLength={500}
            onChange={(event) => {
              setReason(event.target.value);
              clear("reason");
            }}
          />
        </Field>
        {formLevel ? (
          <Refusal
            title="That delegation was refused"
            reason={formLevel.message}
            reasons={formLevel.reasons}
          />
        ) : null}
      </div>
      <StepUpGate action="Delegating signing authority" state={grant} />
    </Modal>
  );
}

function RevokeDialog({
  row,
  onClose,
  onDone,
}: Readonly<{ row: SigningDelegation | null; onClose: () => void; onDone: () => void }>) {
  const [reason, setReason] = React.useState("");
  const [error, setError] = React.useState<string | null>(null);
  const field = React.useRef<HTMLTextAreaElement>(null);

  const revoke = useAction(async (id: string) => {
    await api(`/signing-delegations/${id}/revoke`, {
      method: "POST",
      body: { reason: reason.trim() },
    });
    setReason("");
    onDone();
    onClose();
  });

  const serverReason = revoke.error?.fieldErrors.reason;

  const submit = () => {
    if (!row) return;
    const problem = reasonProblem(reason);
    setError(problem);
    if (problem) {
      field.current?.focus();
      return;
    }
    void revoke.run(row.id);
  };

  return (
    <Modal
      open={row !== null}
      title="Revoke this signing delegation"
      subtitle={row ? `${row.delegate_name} can no longer sign ${row.document_name}.` : undefined}
      width="sm"
      onClose={onClose}
      footer={
        <div className="flex w-full flex-wrap items-center justify-end gap-2">
          {revoke.error && !serverReason ? (
            <span className="mr-auto text-sm text-destructive">{revoke.error.message}</span>
          ) : null}
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="destructive" loading={revoke.busy} disabled={revoke.busy} onClick={submit}>
            Revoke
          </Button>
        </div>
      }
    >
      <Field
        label="Reason"
        required
        error={error ?? serverReason}
        hint="Between 10 and 500 characters."
      >
        <Textarea
          ref={field}
          value={reason}
          maxLength={500}
          onChange={(event) => {
            setReason(event.target.value);
            setError(null);
          }}
        />
      </Field>
    </Modal>
  );
}

export function SigningDelegations({
  matterId,
  entity,
  documents,
}: Readonly<{ matterId: string; entity: string; documents: DocumentRecord[] }>) {
  const { has, readOnly } = useRoles();
  const sees = has("counsel", "head_of_legal", "auditor");
  const canGrant = has("head_of_legal") && !readOnly;
  const rows = useApi<SigningDelegation[]>(
    sees ? `/matters/${matterId}/signing-delegations` : null,
    [matterId, sees],
  );
  const [granting, setGranting] = React.useState(false);
  const [revoking, setRevoking] = React.useState<SigningDelegation | null>(null);

  if (!sees) return null;
  const list = rows.data ?? [];
  if (!canGrant && list.length === 0) return null;

  return (
    <Card>
      <CardHeader
        title="Signing delegations"
        subtitle="Who else may sign for us on this matter, for which version, and until when."
        actions={
          canGrant ? (
            <Button size="sm" onClick={() => setGranting(true)}>
              Delegate signing
            </Button>
          ) : null
        }
      />
      <CardBody className="space-y-3">
        {rows.error ? <Refusal title="The delegations could not be read" reason={rows.error.message} /> : null}
        {list.length === 0 && !rows.loading ? (
          <p className="text-sm text-muted-foreground">
            Nobody holds a signing delegation on this matter. Our side signs through the Head of
            Legal or a member of Management.
          </p>
        ) : null}
        {list.map((row) => {
          const shown = stateOf(row);
          return (
            <div key={row.id} className="space-y-1 rounded-md border p-3 text-sm">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{row.delegate_name}</span>
                <span className="text-muted-foreground">may sign {row.document_name}</span>
                <Pill tone={shown.tone}>{shown.label}</Pill>
                {canGrant && row.live ? (
                  <Button
                    size="sm"
                    variant="destructive"
                    className="ml-auto"
                    onClick={() => setRevoking(row)}
                  >
                    Revoke
                  </Button>
                ) : null}
              </div>
              <p className="text-xs text-muted-foreground">
                {`Granted by ${row.granted_by_name}. ${row.revoked_at ? `Revoked ${formatDateTime(row.revoked_at)}.` : `Ends ${formatDateTime(row.expires_at)}.`}`}
              </p>
              <p className="text-xs text-muted-foreground">{row.reason}</p>
            </div>
          );
        })}
      </CardBody>
      {canGrant ? (
        <>
          <GrantDialog
            matterId={matterId}
            entity={entity}
            documents={documents}
            open={granting}
            onClose={() => setGranting(false)}
            onDone={rows.reload}
          />
          <RevokeDialog row={revoking} onClose={() => setRevoking(null)} onDone={rows.reload} />
        </>
      ) : null}
    </Card>
  );
}

export function ContractsToSign() {
  const { entity } = useSession();
  const rows = useApi<SigningDelegation[]>("/signing-delegations/mine", [entity]);
  const save = useAction(async (row: SigningDelegation) => {
    await download(`/documents/${row.document_id}/download`, row.document_name);
  });

  const list = rows.data ?? [];
  if (list.length === 0) return null;

  return (
    <Card>
      <CardHeader
        title="Contracts to sign"
        subtitle="Documents the Head of Legal has delegated to you to sign. You can read exactly these versions and nothing else on their matters."
      />
      <CardBody className="space-y-2">
        {list.map((row) => (
          <div key={row.id} className="flex flex-wrap items-center gap-2 rounded-md border p-3 text-sm">
            <div className="min-w-0 flex-1">
              <div className="truncate font-medium">{row.document_name}</div>
              <div className="text-xs text-muted-foreground">
                {`Delegated by ${row.granted_by_name}. Ends ${formatDateTime(row.expires_at)}.`}
              </div>
            </div>
            {row.covers_current_version ? (
              <Button
                size="sm"
                variant="primary"
                loading={save.busy}
                disabled={save.busy}
                onClick={() => void save.run(row)}
              >
                Download
              </Button>
            ) : (
              <span className="text-xs text-muted-foreground">
                The document changed after it was delegated, so this delegation covers nothing.
              </span>
            )}
          </div>
        ))}
        {save.error ? <Refusal title="That download was refused" reason={save.error.message} /> : null}
      </CardBody>
    </Card>
  );
}
