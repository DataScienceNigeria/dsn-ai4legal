"use client";

import * as React from "react";

import { StepUpGate } from "@/components/app/step-up";
import {
  Button,
  Card,
  CardBody,
  CardHeader,
  DataState,
  DataTable,
  Field,
  FilterBar,
  FilterSelect,
  Input,
  Modal,
  Notice,
  Pagination,
  Pill,
  Refusal,
  Row,
  Select,
  Textarea,
  usePaged,
} from "@/components/ui";
import { api } from "@/lib/api";
import { useAction, useApi } from "@/lib/hooks";
import type { EmergencyAccessRow, UserRow } from "@/lib/types";
import { formatDateTime } from "@/lib/utils";

export const MAX_DELEGATION_DAYS = 90;
export const EMERGENCY_MAX_HOURS = 24;
export const EMERGENCY_REASON_MIN = 20;
export const EMERGENCY_REASON_MAX = 2000;
const REFERENCE_MAX = 40;

const GRANT_COLS = "10rem minmax(0,1fr) minmax(0,1.6fr) 10.5rem 9rem";

const GRANT_STATES = [
  { id: "all", label: "All" },
  { id: "live", label: "Live" },
  { id: "revoked", label: "Revoked" },
  { id: "expired", label: "Expired" },
];

function grantState(row: EmergencyAccessRow): string {
  if (row.live) return "live";
  return row.revoked_at ? "revoked" : "expired";
}

function toLocalInput(value: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  const offset = date.getTimezoneOffset() * 60000;
  return new Date(date.getTime() - offset).toISOString().slice(0, 16);
}

export function delegationErrors(
  delegateId: string,
  until: string,
  now: Date = new Date(),
): Record<string, string> {
  const errors: Record<string, string> = {};
  if (!delegateId) {
    if (until) errors.delegate_id = "Choose who acts for this person, or clear the end date.";
    return errors;
  }
  if (!until) {
    errors.delegate_until = "Set the date the delegation ends.";
    return errors;
  }
  const end = new Date(until);
  if (Number.isNaN(end.getTime())) {
    errors.delegate_until = "Enter a valid date and time.";
  } else if (end <= now) {
    errors.delegate_until = "The end date must be in the future.";
  } else if (end.getTime() > now.getTime() + MAX_DELEGATION_DAYS * 86400000) {
    errors.delegate_until = `A delegation can run for at most ${MAX_DELEGATION_DAYS} days from today.`;
  }
  return errors;
}

export function Delegation({
  user,
  people,
  onDone,
}: Readonly<{ user: UserRow; people: UserRow[]; onDone: () => void }>) {
  const [open, setOpen] = React.useState(false);
  const [delegateId, setDelegateId] = React.useState(user.delegate_id ?? "");
  const [until, setUntil] = React.useState(toLocalInput(user.delegate_until));
  const [reason, setReason] = React.useState("");
  const [tried, setTried] = React.useState(false);

  const candidates = people.filter(
    (person) =>
      person.id !== user.id &&
      person.active &&
      person.entities.some((entity) => user.entities.includes(entity)),
  );
  const local = delegationErrors(delegateId, until);
  if (reason.trim().length < 4) local.reason = "Say why, in at least 4 characters.";
  else if (reason.trim().length > 500) local.reason = "Keep the reason to 500 characters or fewer.";

  const save = useAction(async () => {
    await api(`/users/${user.id}/delegation`, {
      method: "PUT",
      body: {
        delegate_id: delegateId || null,
        delegate_until: delegateId && until ? new Date(until).toISOString() : null,
        reason: reason.trim(),
      },
    });
    onDone();
    setOpen(false);
    setReason("");
    setTried(false);
  });

  const server = save.error?.fieldErrors ?? {};
  const shown = (field: string) => server[field] ?? (tried ? local[field] : undefined);

  function submit() {
    setTried(true);
    if (Object.keys(local).length > 0) {
      const first = ["delegate_id", "delegate_until", "reason"].find((field) => local[field]);
      if (first) document.getElementById(`delegation-${user.id}-${first}`)?.focus();
      return;
    }
    void save.run();
  }

  const status = user.delegate_id
    ? user.delegation_active
      ? `Until ${formatDateTime(user.delegate_until)}`
      : "Ended"
    : null;

  return (
    <>
      <Button size="sm" onClick={() => setOpen(true)} title={`Delegation for ${user.name}`}>
        Delegate
      </Button>
      {status ? (
        <Pill tone={user.delegation_active ? "neutral" : "warn"}>{status}</Pill>
      ) : null}
      <Modal
        open={open}
        title={`Delegation for ${user.name}`}
        subtitle={`The delegate can decide ${user.name}'s approvals until the end date, at most ${MAX_DELEGATION_DAYS} days ahead. After that the delegation is ignored everywhere.`}
        onClose={() => setOpen(false)}
        footer={
          <div className="flex w-full flex-col items-end gap-2">
            {save.error && Object.keys(server).length === 0 ? (
              <Refusal title="It was not saved" reason={save.error.message} />
            ) : null}
            <div className="flex gap-2">
              <Button onClick={() => setOpen(false)}>Cancel</Button>
              <Button variant="primary" disabled={save.busy} onClick={submit}>
                {save.busy ? "Saving" : "Save"}
              </Button>
            </div>
          </div>
        }
      >
        <Field
          label="Delegate"
          hint="Leave empty to end the delegation now."
          error={shown("delegate_id")}
        >
          <Select
            id={`delegation-${user.id}-delegate_id`}
            value={delegateId}
            onChange={(event) => setDelegateId(event.target.value)}
          >
            <option value="">No delegate</option>
            {candidates.map((person) => (
              <option key={person.id} value={person.id}>
                {person.name}
              </option>
            ))}
          </Select>
        </Field>
        <Field
          label="Ends"
          required={Boolean(delegateId)}
          hint={`Required with a delegate. At most ${MAX_DELEGATION_DAYS} days from today.`}
          error={shown("delegate_until")}
        >
          <Input
            id={`delegation-${user.id}-delegate_until`}
            type="datetime-local"
            value={until}
            disabled={!delegateId}
            onChange={(event) => setUntil(event.target.value)}
          />
        </Field>
        <Field label="Why" required error={shown("reason")}>
          <Input
            id={`delegation-${user.id}-reason`}
            value={reason}
            maxLength={500}
            onChange={(event) => setReason(event.target.value)}
          />
        </Field>
      </Modal>
      <StepUpGate action="Changing a delegation" state={save} />
    </>
  );
}

export function emergencyErrors(
  reference: string,
  hours: string,
  reason: string,
): Record<string, string> {
  const errors: Record<string, string> = {};
  const trimmed = reference.trim();
  if (!trimmed) errors.matter_reference = "Enter the matter reference.";
  else if (trimmed.length > REFERENCE_MAX)
    errors.matter_reference = `A matter reference is at most ${REFERENCE_MAX} characters.`;
  const count = Number(hours);
  if (!hours) errors.hours = "Choose how many hours the access lasts.";
  else if (!Number.isInteger(count) || count < 1 || count > EMERGENCY_MAX_HOURS)
    errors.hours = `Emergency access lasts between 1 and ${EMERGENCY_MAX_HOURS} hours.`;
  const length = reason.trim().length;
  if (length < EMERGENCY_REASON_MIN)
    errors.reason = `Give a reason of at least ${EMERGENCY_REASON_MIN} characters.`;
  else if (length > EMERGENCY_REASON_MAX)
    errors.reason = `Keep the reason to ${EMERGENCY_REASON_MAX} characters or fewer.`;
  return errors;
}

const FIELD_ORDER = ["matter_reference", "user_id", "hours", "reason"];

export function EmergencyAccessSection() {
  const grants = useApi<EmergencyAccessRow[]>("/emergency-access");
  const [state, setState] = React.useState("all");
  const allGrants = React.useMemo(() => grants.data ?? [], [grants.data]);
  const shownGrants = React.useMemo(
    () => allGrants.filter((row) => state === "all" || grantState(row) === state),
    [allGrants, state],
  );
  const paged = usePaged(shownGrants);
  const people = useApi<UserRow[]>("/users");
  const [reference, setReference] = React.useState("");
  const [holder, setHolder] = React.useState("");
  const [hours, setHours] = React.useState("4");
  const [reason, setReason] = React.useState("");
  const [tried, setTried] = React.useState(false);

  const legal = (people.data ?? []).filter(
    (person) =>
      person.active && person.roles.some((role) => role === "counsel" || role === "head_of_legal"),
  );
  const local = emergencyErrors(reference, hours, reason);

  const grant = useAction(async () => {
    await api("/emergency-access", {
      method: "POST",
      body: {
        matter_reference: reference.trim(),
        user_id: holder || null,
        hours: Number(hours),
        reason: reason.trim(),
      },
    });
    setReference("");
    setReason("");
    setTried(false);
    grants.reload();
  });

  const server = grant.error?.fieldErrors ?? {};
  const shown = (field: string) => server[field] ?? (tried ? local[field] : undefined);

  function submit() {
    setTried(true);
    const first = FIELD_ORDER.find((field) => local[field]);
    if (first) {
      document.getElementById(`emergency-${first}`)?.focus();
      return;
    }
    void grant.run();
  }

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader
          title="Emergency access"
          subtitle={`Open a restricted matter you are not named on, for yourself or one Legal colleague, for at most ${EMERGENCY_MAX_HOURS} hours. The grant is audited, and you and the matter's lawyer are notified.`}
        />
        <CardBody className="space-y-4">
          <div className="grid gap-4 md:grid-cols-2">
            <Field
              label="Matter reference"
              required
              hint="For example DSN-MAT-2026-0042."
              error={shown("matter_reference")}
            >
              <Input
                id="emergency-matter_reference"
                value={reference}
                maxLength={REFERENCE_MAX}
                onChange={(event) => setReference(event.target.value)}
              />
            </Field>
            <Field label="Who gets access" error={shown("user_id")}>
              <Select
                id="emergency-user_id"
                value={holder}
                onChange={(event) => setHolder(event.target.value)}
              >
                <option value="">Me</option>
                {legal.map((person) => (
                  <option key={person.id} value={person.id}>
                    {person.name}
                  </option>
                ))}
              </Select>
            </Field>
            <Field
              label="Hours"
              required
              hint={`1 to ${EMERGENCY_MAX_HOURS}.`}
              error={shown("hours")}
            >
              <Input
                id="emergency-hours"
                type="number"
                min={1}
                max={EMERGENCY_MAX_HOURS}
                value={hours}
                onChange={(event) => setHours(event.target.value)}
              />
            </Field>
          </div>
          <Field
            label="Reason"
            required
            hint={`${EMERGENCY_REASON_MIN} to ${EMERGENCY_REASON_MAX} characters. It is on the audit trail and in the notification.`}
            error={shown("reason")}
          >
            <Textarea
              id="emergency-reason"
              value={reason}
              maxLength={EMERGENCY_REASON_MAX}
              onChange={(event) => setReason(event.target.value)}
            />
          </Field>
          <div className="flex flex-wrap items-center justify-end gap-3">
            {grant.error && Object.keys(server).length === 0 ? (
              <Refusal title="Access was not granted" reason={grant.error.message} />
            ) : null}
            <Button variant="primary" disabled={grant.busy} onClick={submit}>
              {grant.busy ? "Granting" : "Grant emergency access"}
            </Button>
          </div>
        </CardBody>
      </Card>
      <StepUpGate action="Using emergency access" state={grant} />

      <FilterBar>
        <div className="text-sm text-muted-foreground">{`${shownGrants.length} of ${allGrants.length} grants`}</div>
        <FilterSelect label="Status" value={state} onChange={setState} options={GRANT_STATES} />
      </FilterBar>

      <Card>
        <CardHeader title="Grants" subtitle="Live grants can be revoked before they expire." />
        <DataTable minWidth="56rem" label="Emergency access grants">
          <Row cols={GRANT_COLS} head>
            <div>Matter</div>
            <div>Holder</div>
            <div>Reason</div>
            <div>Ends</div>
            <div>Status</div>
          </Row>
          <DataState
            loading={grants.loading}
            errorMessage={grants.error?.message}
            isEmpty={shownGrants.length === 0}
            emptyTitle={allGrants.length ? "No grant matches this filter" : "No emergency access has been granted"}
          >
            {paged.pageRows.map((row) => (
              <GrantRow key={row.id} row={row} onDone={() => grants.reload()} />
            ))}
          </DataState>
        </DataTable>
        {paged.total > paged.pageSize ? (
          <div className="border-t px-4 py-3 sm:px-5">
            <Pagination
              page={paged.page}
              pageSize={paged.pageSize}
              total={paged.total}
              noun="grants"
              onPage={paged.setPage}
            />
          </div>
        ) : null}
      </Card>
    </div>
  );
}

function GrantRow({ row, onDone }: Readonly<{ row: EmergencyAccessRow; onDone: () => void }>) {
  const [open, setOpen] = React.useState(false);
  const [reason, setReason] = React.useState("");
  const [tried, setTried] = React.useState(false);
  const length = reason.trim().length;
  const local =
    length < EMERGENCY_REASON_MIN || length > EMERGENCY_REASON_MAX
      ? `Give a reason between ${EMERGENCY_REASON_MIN} and ${EMERGENCY_REASON_MAX} characters.`
      : null;

  const revoke = useAction(async () => {
    await api(`/emergency-access/${row.id}/revoke`, {
      method: "POST",
      body: { reason: reason.trim() },
    });
    setOpen(false);
    onDone();
  });

  return (
    <Row cols={GRANT_COLS}>
      <div className="truncate whitespace-nowrap font-mono text-xs" title={row.matter_reference ?? row.matter_id}>
        {row.matter_reference ?? row.matter_id}
      </div>
      <div className="min-w-0">
        <div className="truncate text-sm" title={row.user_name ?? undefined}>{row.user_name}</div>
        <div className="truncate text-xs text-muted-foreground">Granted by {row.granted_by}</div>
      </div>
      <div className="min-w-0 truncate text-xs text-muted-foreground" title={row.reason}>{row.reason}</div>
      <div className="whitespace-nowrap text-xs">{formatDateTime(row.expires_at)}</div>
      <div className="flex flex-nowrap items-center gap-1.5 whitespace-nowrap">
        {row.live ? (
          <>
            <Pill tone="warn">Live</Pill>
            <Button size="sm" onClick={() => setOpen(true)}>
              Revoke
            </Button>
          </>
        ) : (
          <Pill tone="neutral">{row.revoked_at ? "Revoked" : "Expired"}</Pill>
        )}
      </div>
      <Modal
        open={open}
        title={`Revoke emergency access to ${row.matter_reference ?? "this matter"}`}
        onClose={() => setOpen(false)}
        footer={
          <div className="flex w-full flex-col items-end gap-2">
            {revoke.error && !revoke.error.fieldErrors.reason ? (
              <Refusal title="It was not revoked" reason={revoke.error.message} />
            ) : null}
            <div className="flex gap-2">
              <Button onClick={() => setOpen(false)}>Cancel</Button>
              <Button
                variant="primary"
                disabled={revoke.busy}
                onClick={() => {
                  setTried(true);
                  if (!local) void revoke.run();
                }}
              >
                {revoke.busy ? "Revoking" : "Revoke"}
              </Button>
            </div>
          </div>
        }
      >
        <Notice tone="info">The holder loses access to the matter at once.</Notice>
        <Field
          label="Reason"
          required
          error={revoke.error?.fieldErrors.reason ?? (tried ? local : null)}
        >
          <Textarea
            value={reason}
            maxLength={EMERGENCY_REASON_MAX}
            onChange={(event) => setReason(event.target.value)}
          />
        </Field>
      </Modal>
    </Row>
  );
}
