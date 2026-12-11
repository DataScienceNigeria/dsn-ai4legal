"use client";

import * as React from "react";

import { useRoles, useSession } from "@/components/app/session";
import { StepUpGate } from "@/components/app/step-up";
import {
  Button,
  Card,
  CardHeader,
  DataState,
  DataTable,
  Field,
  FilterBar,
  FilterSelect,
  Input,
  Modal,
  Mono,
  Notice,
  Pill,
  Refusal,
  Row,
  Select,
  Textarea,
} from "@/components/ui";
import { api } from "@/lib/api";
import { useAction, useApi } from "@/lib/hooks";
import type { UserRow } from "@/lib/types";
import { formatDate, formatDateTime } from "@/lib/utils";

type Engagement = {
  id: string;
  entity: string;
  auditor_id: string;
  auditor_name: string;
  granted_by_name: string;
  reason: string;
  period_from: string;
  period_to: string;
  matter_ids: string[];
  includes_restricted: boolean;
  expires_at: string;
  revoked_at: string | null;
  live: boolean;
};

type MatterOption = {
  id: string;
  number: string;
  title: string;
  restricted: boolean;
};

type Draft = {
  auditor_id: string;
  period_from: string;
  period_to: string;
  matter_ids: string[];
  includes_restricted: boolean;
  expires_at: string;
  reason: string;
};

const MAX_DAYS = 90;
const MAX_MATTERS = 200;
const FIELD_ORDER = [
  "auditor_id",
  "period_from",
  "period_to",
  "matter_ids",
  "includes_restricted",
  "expires_at",
  "reason",
] as const;
const COLS = "minmax(0,1fr) 11rem 9rem minmax(0,1.2fr) 10rem 6rem 7rem";

const STATUS_OPTIONS = [
  { id: "all", label: "All" },
  { id: "live", label: "Live" },
  { id: "expired", label: "Expired" },
  { id: "closed", label: "Closed" },
];

const EMPTY: Draft = {
  auditor_id: "",
  period_from: "",
  period_to: "",
  matter_ids: [],
  includes_restricted: false,
  expires_at: "",
  reason: "",
};

function statusOf(row: Engagement): "live" | "expired" | "closed" {
  if (row.revoked_at) return "closed";
  return row.live ? "live" : "expired";
}

const STATUS_TONE = { live: "good", expired: "neutral", closed: "bad" } as const;

function reasonProblem(value: string): string | null {
  const length = value.trim().length;
  if (length < 10) return "Give a reason of at least 10 characters.";
  if (length > 500) return "Keep the reason to 500 characters or fewer.";
  return null;
}

function draftProblems(draft: Draft, now: Date): Record<string, string> {
  const problems: Record<string, string> = {};
  if (!draft.auditor_id) problems.auditor_id = "Choose the auditor.";
  if (!draft.period_from) problems.period_from = "Give the first day of the period.";
  if (!draft.period_to) problems.period_to = "Give the last day of the period.";
  else if (draft.period_from && draft.period_from > draft.period_to) {
    problems.period_to = "The period cannot end before it starts.";
  }
  if (draft.matter_ids.length > MAX_MATTERS) {
    problems.matter_ids = `Name at most ${MAX_MATTERS} matters.`;
  }
  if (draft.includes_restricted && draft.matter_ids.length === 0) {
    problems.includes_restricted =
      "Name the restricted matters the audit needs. A whole period cannot include them.";
  }
  if (!draft.expires_at) {
    problems.expires_at = "Set when the engagement ends.";
  } else {
    const ends = new Date(draft.expires_at);
    if (Number.isNaN(ends.getTime())) problems.expires_at = "Give a valid date and time.";
    else if (ends <= now) problems.expires_at = "The end date must be in the future.";
    else if (ends.getTime() > now.getTime() + MAX_DAYS * 86_400_000) {
      problems.expires_at = `An audit engagement lasts at most ${MAX_DAYS} days.`;
    }
  }
  const reason = reasonProblem(draft.reason);
  if (reason) problems.reason = reason;
  return problems;
}

function Group({
  label,
  error,
  children,
}: Readonly<{ label: string; error: string | null; children: React.ReactNode }>) {
  return (
    <fieldset>
      <legend className="mb-1.5 text-sm font-medium">{label}</legend>
      {children}
      {error ? (
        <div className="mt-1 flex items-start gap-1 text-xs text-destructive">
          <span aria-hidden>&#9888;</span>
          <span>{error}</span>
        </div>
      ) : null}
    </fieldset>
  );
}

function focusField(id: string) {
  globalThis.document?.getElementById(`engagement-${id}`)?.focus();
}

function MatterPicker({
  matters,
  value,
  onChange,
}: Readonly<{
  matters: MatterOption[];
  value: string[];
  onChange: (next: string[]) => void;
}>) {
  const [search, setSearch] = React.useState("");
  const term = search.trim().toLowerCase();
  const shown = matters.filter(
    (matter) =>
      term === "" ||
      matter.number.toLowerCase().includes(term) ||
      matter.title.toLowerCase().includes(term),
  );
  const chosen = matters.filter((matter) => value.includes(matter.id));

  return (
    <div className="space-y-2">
      <Input
        id="engagement-matter_ids"
        aria-label="Search matters by number or title"
        className="h-9"
        value={search}
        onChange={(event) => setSearch(event.target.value)}
        placeholder="Search by matter number or title"
      />
      {chosen.length ? (
        <div className="flex flex-wrap gap-1.5">
          {chosen.map((matter) => (
            <button
              key={matter.id}
              type="button"
              className="rounded-full border border-primary bg-primary/15 px-2.5 py-0.5 text-xs"
              title={`Remove ${matter.number}`}
              onClick={() => onChange(value.filter((id) => id !== matter.id))}
            >
              {`${matter.number} x`}
            </button>
          ))}
        </div>
      ) : null}
      <div className="max-h-48 overflow-y-auto rounded-md border">
        {shown.length === 0 ? (
          <p className="p-3 text-xs text-muted-foreground">No matter matches.</p>
        ) : (
          shown.slice(0, 100).map((matter) => (
            <label
              key={matter.id}
              htmlFor={`engagement-matter-${matter.id}`}
              className="flex cursor-pointer items-center gap-2 border-b px-3 py-1.5 text-sm last:border-b-0"
            >
              <input
                id={`engagement-matter-${matter.id}`}
                type="checkbox"
                checked={value.includes(matter.id)}
                onChange={() =>
                  onChange(
                    value.includes(matter.id)
                      ? value.filter((id) => id !== matter.id)
                      : [...value, matter.id],
                  )
                }
              />
              <Mono>{matter.number}</Mono>
              <span className="min-w-0 flex-1 truncate">{matter.title}</span>
              {matter.restricted ? <Pill tone="bad">Restricted</Pill> : null}
            </label>
          ))
        )}
      </div>
      <p className="text-xs text-muted-foreground">
        {`${value.length} of at most ${MAX_MATTERS} named. Leave empty to cover every non-restricted matter in the period.`}
      </p>
    </div>
  );
}

function OpenEngagement({ onDone }: Readonly<{ onDone: () => void }>) {
  const { entity } = useSession();
  const [open, setOpen] = React.useState(false);
  const [draft, setDraft] = React.useState<Draft>(EMPTY);
  const [local, setLocal] = React.useState<Record<string, string>>({});
  const [formError, setFormError] = React.useState<string | null>(null);
  const users = useApi<UserRow[]>(open ? "/users" : null, [open]);
  const matters = useApi<MatterOption[]>(open ? "/matters?limit=500" : null, [open, entity]);

  const auditors = (users.data ?? []).filter(
    (user) => user.active && user.roles.includes("auditor") && user.entities.includes(entity),
  );

  const save = useAction(async () => {
    await api("/audit-engagements", {
      method: "POST",
      body: {
        auditor_id: draft.auditor_id,
        entity,
        period_from: draft.period_from,
        period_to: draft.period_to,
        matter_ids: draft.matter_ids,
        includes_restricted: draft.includes_restricted,
        expires_at: new Date(draft.expires_at).toISOString(),
        reason: draft.reason.trim(),
      },
    });
    onDone();
    setOpen(false);
    setDraft(EMPTY);
  });

  const server = save.error?.fieldErrors ?? {};
  const errorFor = (field: string) => local[field] ?? server[field] ?? null;

  React.useEffect(() => {
    if (!save.error) return;
    const first = FIELD_ORDER.find((field) => save.error?.fieldErrors?.[field]);
    if (first) focusField(first);
  }, [save.error]);

  const set = <K extends keyof Draft>(key: K, value: Draft[K]) => {
    setDraft((current) => ({ ...current, [key]: value }));
    setLocal((current) => {
      if (!(key in current)) return current;
      const next = { ...current };
      delete next[key];
      return next;
    });
  };

  function submit() {
    const problems = draftProblems(draft, new Date());
    setLocal(problems);
    if (Object.keys(problems).length) {
      setFormError("Correct the fields marked in red, then open the engagement again.");
      const first = FIELD_ORDER.find((field) => problems[field]);
      if (first) focusField(first);
      return;
    }
    setFormError(null);
    void save.run();
  }

  const shownFormError =
    formError ?? (save.error && Object.keys(server).length === 0 ? save.error.message : null);

  return (
    <>
      <Button
        variant="primary"
        onClick={() => {
          setDraft(EMPTY);
          setLocal({});
          setFormError(null);
          setOpen(true);
        }}
      >
        Open an engagement
      </Button>
      <Modal
        open={open}
        title={`Open an audit engagement for ${entity}`}
        subtitle="The auditor reads matters, agreements and their documents only inside this scope and only until it ends. The audit trail and reports stay readable to them at any time."
        width="lg"
        dismissible={false}
        onClose={() => setOpen(false)}
        footer={
          <div className="flex w-full flex-wrap items-center justify-end gap-3">
            {shownFormError ? (
              <span role="alert" className="mr-auto text-xs text-destructive">
                {shownFormError}
              </span>
            ) : null}
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button variant="primary" loading={save.busy} onClick={submit}>
              Open the engagement
            </Button>
          </div>
        }
      >
        <Field
          label="Auditor"
          required
          error={errorFor("auditor_id")}
          hint={
            users.loading
              ? "Loading people."
              : auditors.length === 0
                ? `Nobody in ${entity} holds the auditor role. An administrator assigns it.`
                : `Active auditors who belong to ${entity}.`
          }
        >
          <Select
            id="engagement-auditor_id"
            value={draft.auditor_id}
            onChange={(event) => set("auditor_id", event.target.value)}
          >
            <option value="">Choose the auditor</option>
            {auditors.map((user) => (
              <option key={user.id} value={user.id}>
                {`${user.name} (${user.work_email})`}
              </option>
            ))}
          </Select>
        </Field>

        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Period from" required error={errorFor("period_from")}>
            <Input
              id="engagement-period_from"
              type="date"
              value={draft.period_from}
              onChange={(event) => set("period_from", event.target.value)}
            />
          </Field>
          <Field label="Period to" required error={errorFor("period_to")}>
            <Input
              id="engagement-period_to"
              type="date"
              value={draft.period_to}
              onChange={(event) => set("period_to", event.target.value)}
            />
          </Field>
        </div>

        <Group label="Named matters" error={errorFor("matter_ids")}>
          {matters.error ? (
            <Refusal title="Matters could not be listed" reason={matters.error.message} />
          ) : (
            <MatterPicker
              matters={matters.data ?? []}
              value={draft.matter_ids}
              onChange={(next) => {
                set("matter_ids", next);
                if (next.length === 0) set("includes_restricted", false);
              }}
            />
          )}
        </Group>

        <Field
          label="Restricted matters"
          error={errorFor("includes_restricted")}
          hint={
            draft.matter_ids.length === 0
              ? "Available only once matters are named. A whole period never includes restricted matters."
              : "Only restricted matters named above come into scope."
          }
        >
          <span className="flex items-center gap-2 text-sm">
            <input
              id="engagement-includes_restricted"
              type="checkbox"
              checked={draft.includes_restricted}
              disabled={draft.matter_ids.length === 0}
              onChange={(event) => set("includes_restricted", event.target.checked)}
            />
            Include the named restricted matters
          </span>
        </Field>

        <Field
          label="Ends at"
          required
          error={errorFor("expires_at")}
          hint={`In the future and at most ${MAX_DAYS} days from now.`}
        >
          <Input
            id="engagement-expires_at"
            type="datetime-local"
            value={draft.expires_at}
            onChange={(event) => set("expires_at", event.target.value)}
          />
        </Field>

        <Field
          label="Reason"
          required
          error={errorFor("reason")}
          hint="Between 10 and 500 characters. Recorded on the audit trail."
        >
          <Textarea
            id="engagement-reason"
            rows={3}
            maxLength={500}
            value={draft.reason}
            onChange={(event) => set("reason", event.target.value)}
          />
        </Field>
      </Modal>
      <StepUpGate action="Opening an audit engagement" state={save} />
    </>
  );
}

function CloseEngagement({
  row,
  onDone,
}: Readonly<{ row: Engagement; onDone: () => void }>) {
  const [open, setOpen] = React.useState(false);
  const [reason, setReason] = React.useState("");
  const [local, setLocal] = React.useState<string | null>(null);

  const close = useAction(async () => {
    await api(`/audit-engagements/${row.id}/revoke`, {
      method: "POST",
      body: { reason: reason.trim() },
    });
    onDone();
    setOpen(false);
  });

  const fieldId = `engagement-close-${row.id}`;
  const error = local ?? close.error?.fieldErrors?.reason ?? null;
  const formError = close.error && !close.error.fieldErrors?.reason ? close.error.message : null;

  function submit() {
    const problem = reasonProblem(reason);
    setLocal(problem);
    if (problem) {
      globalThis.document?.getElementById(fieldId)?.focus();
      return;
    }
    void close.run();
  }

  return (
    <>
      <Button
        size="sm"
        variant="destructive"
        onClick={() => {
          setReason("");
          setLocal(null);
          setOpen(true);
        }}
      >
        Close
      </Button>
      <Modal
        open={open}
        title={`Close the engagement for ${row.auditor_name}?`}
        subtitle="Their access to matters, agreements and documents in this scope ends at once. The audit trail and reports stay readable to them."
        width="sm"
        onClose={() => setOpen(false)}
        footer={
          <div className="flex w-full flex-wrap items-center justify-end gap-3">
            {formError ? (
              <span role="alert" className="mr-auto text-xs text-destructive">
                {formError}
              </span>
            ) : null}
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button variant="destructive" loading={close.busy} onClick={submit}>
              Close the engagement
            </Button>
          </div>
        }
      >
        <Field
          label="Why"
          required
          error={error}
          hint="Between 10 and 500 characters. Recorded on the audit trail."
        >
          <Textarea
            id={fieldId}
            maxLength={500}
            value={reason}
            onChange={(event) => {
              setReason(event.target.value);
              setLocal(null);
            }}
          />
        </Field>
      </Modal>
    </>
  );
}

export function AuditEngagements() {
  const { has } = useRoles();
  const { entity } = useSession();
  const grants = has("head_of_legal");
  const engagements = useApi<Engagement[]>("/audit-engagements", [entity]);
  const [statusFilter, setStatusFilter] = React.useState("all");
  const all = React.useMemo(() => engagements.data ?? [], [engagements.data]);
  const rows = React.useMemo(
    () => all.filter((row) => statusFilter === "all" || statusOf(row) === statusFilter),
    [all, statusFilter],
  );

  return (
    <div className="space-y-4">
      <Notice tone="info" title="Audit engagements">
        {grants
          ? "An auditor reads matters, agreements and documents only inside an engagement you open: one entity, a period, optionally named matters, a reason and an end date of at most 90 days. Restricted matters are in scope only when named and included."
          : "These are the engagements opened for you. Matters, agreements and documents are readable only inside a live engagement. The audit trail and reports are readable at any time."}
      </Notice>

      <FilterBar>
        <div className="text-sm text-muted-foreground">{`${rows.length} of ${all.length} engagements`}</div>
        <FilterSelect
          label="Status"
          value={statusFilter}
          onChange={setStatusFilter}
          options={STATUS_OPTIONS}
        />
      </FilterBar>

      <Card>
        <CardHeader
          title={grants ? "Audit engagements" : "Your audit engagements"}
          actions={grants ? <OpenEngagement onDone={() => engagements.reload()} /> : null}
        />
        <DataTable minWidth="64rem" label="Audit engagements">
          <Row cols={COLS} head>
            <div>Auditor</div>
            <div>Period</div>
            <div>Scope</div>
            <div>Reason</div>
            <div>Ends</div>
            <div>Status</div>
            <div>Action</div>
          </Row>
          <DataState
            loading={engagements.loading}
            errorMessage={engagements.error?.message}
            errorTitle="Audit engagements are not available to you"
            isEmpty={rows.length === 0}
            emptyTitle={all.length ? "No engagement matches this filter" : "No audit engagement has been opened"}
          >
            {rows.map((row) => {
              const status = statusOf(row);
              return (
                <Row key={row.id} cols={COLS}>
                  <div className="min-w-0">
                    <div className="truncate text-sm font-medium" title={row.auditor_name}>
                      {row.auditor_name}
                    </div>
                    <div className="truncate text-xs text-muted-foreground">
                      {`${row.entity}, granted by ${row.granted_by_name}`}
                    </div>
                  </div>
                  <div className="whitespace-nowrap text-xs">
                    {`${formatDate(row.period_from)} to ${formatDate(row.period_to)}`}
                  </div>
                  <div className="text-xs">
                    <div>
                      {row.matter_ids.length
                        ? `${row.matter_ids.length} named matters`
                        : "Whole period"}
                    </div>
                    {row.includes_restricted ? (
                      <div className="text-muted-foreground">Includes restricted</div>
                    ) : null}
                  </div>
                  <div className="truncate text-sm" title={row.reason}>{row.reason}</div>
                  <div className="whitespace-nowrap text-xs text-muted-foreground">
                    {row.revoked_at
                      ? `Closed ${formatDateTime(row.revoked_at)}`
                      : formatDateTime(row.expires_at)}
                  </div>
                  <div>
                    <Pill tone={STATUS_TONE[status]}>
                      {status === "live" ? "Live" : status === "expired" ? "Expired" : "Closed"}
                    </Pill>
                  </div>
                  <div>
                    {grants && status === "live" ? (
                      <CloseEngagement row={row} onDone={() => engagements.reload()} />
                    ) : (
                      <span className="text-xs text-muted-foreground">
                        {status === "live" ? "Head of Legal closes" : "Ended"}
                      </span>
                    )}
                  </div>
                </Row>
              );
            })}
          </DataState>
        </DataTable>
      </Card>
      {grants ? null : (
        <p className="text-xs text-muted-foreground">
          Ask the Head of Legal to open, extend or close an engagement.
        </p>
      )}
    </div>
  );
}
