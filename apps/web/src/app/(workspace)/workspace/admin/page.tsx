"use client";

import * as React from "react";

import { Delegation, EmergencyAccessSection } from "@/components/app/access-admin";
import { AuditEngagements } from "@/components/app/audit-engagements";
import { ConnectorsSection } from "@/components/app/connector-admin";
import { Icon, type IconName } from "@/components/app/icons";
import { DisposalQueueSection, LegalHoldsSection } from "@/components/app/legal-hold-admin";
import { MfaEnrolment } from "@/components/app/mfa-enrolment";
import { RetiredLibrary } from "@/components/app/retired-library";
import { useRoles, useSession } from "@/components/app/session";
import { StepUpGate } from "@/components/app/step-up";
import {
  Actions,
  Button,
  Card,
  CardBody,
  CardHeader,
  Confirm,
  DataState,
  DataTable,
  Field,
  FilterBar,
  FilterSelect,
  Input,
  KeyValue,
  Modal,
  Mono,
  Notice,
  PageTitle,
  Pagination,
  PasswordInput,
  Pill,
  Refusal,
  Row,
  Select,
  Tabs,
  Textarea,
  usePaged,
} from "@/components/ui";
import { api, download, query } from "@/lib/api";
import { useAction, useApi } from "@/lib/hooks";
import type {
  AuditRow,
  DeletionRow,
  ExportRow,
  OrganisationRow,
  QualitySampleRow,
  RetentionRow,
  UserRow,
} from "@/lib/types";
import type { OrganisationSignatoryRow } from "@/lib/types-master";
import { ROLE_LABELS, cn, decisionTone, entityTone, formatDateTime, titleCase } from "@/lib/utils";

type ExportListRow = ExportRow & {
  requested_by_me?: boolean;
  scope?: { matter_number?: string } | null;
  can_download?: boolean;
  expires_at?: string | null;
};

type DeletionListRow = DeletionRow & { requested_by_me?: boolean };

const roleLabel = (role: string) => ROLE_LABELS[role] ?? titleCase(role);

const RETENTION_COLS = "minmax(10rem,1fr) 6.875rem 8.75rem 8.125rem minmax(20rem,1.6fr)";
const EXPORT_COLS = "9.375rem minmax(0,1.4fr) 7.5rem 10rem 11rem";
const DELETION_COLS = "8.75rem minmax(0,1.2fr) 7.5rem 11.25rem 10rem";
const PEOPLE_COLS = "minmax(0,1.3fr) minmax(0,1fr) 5.625rem minmax(0,1fr) 6.5rem 12rem";
const PEOPLE_COLS_WRITE =
  "minmax(0,1.3fr) minmax(0,1fr) 5.625rem minmax(0,1fr) 6.5rem 12rem 15.5rem";
const SAMPLE_COLS = "6rem 13rem minmax(0,1fr) 7.5rem 9.375rem";


const SAMPLE_OUTCOMES = ["sound", "minor_issue", "material_issue"];
const AUDIT_COLS = "10.5rem minmax(0,0.7fr) minmax(0,2fr) 5.625rem";

const ALL_OPTION = { id: "all", label: "All" };

function optionsFrom(values: readonly string[]) {
  return [
    ALL_OPTION,
    ...[...new Set(values)].sort().map((value) => ({ id: value, label: titleCase(value) })),
  ];
}

function Pager({
  paged,
  noun,
}: Readonly<{ paged: ReturnType<typeof usePaged<unknown>>; noun: string }>) {
  if (paged.total <= paged.pageSize) return null;
  return (
    <div className="border-t px-4 py-3 sm:px-5">
      <Pagination
        page={paged.page}
        pageSize={paged.pageSize}
        total={paged.total}
        noun={noun}
        onPage={paged.setPage}
      />
    </div>
  );
}

const RECORD_CLASSES = [
  "matter",
  "contract",
  "document",
  "communication",
  "assessment",
  "audit_event",
];

const WAITING_FOR_OTHER = "Waiting for another Head of Legal or a member of Management";

function SecondApproval({
  status,
  decidedAt,
  busy,
  canDecide,
  mine,
  onDecide,
}: Readonly<{
  status: string;
  decidedAt: string | null;
  busy: boolean;
  canDecide: boolean;
  mine: boolean;
  onDecide: (approve: boolean) => void;
}>) {
  if (status !== "pending") {
    return (
      <span className="whitespace-nowrap text-xs text-muted-foreground">
        {decidedAt === null ? "Not decided" : formatDateTime(decidedAt)}
      </span>
    );
  }
  if (!canDecide || mine) {
    const text = mine ? WAITING_FOR_OTHER : "Awaiting the Head of Legal or Management";
    return (
      <span className="block truncate text-xs text-muted-foreground" title={text}>
        {text}
      </span>
    );
  }
  return (
    <div className="flex gap-2 whitespace-nowrap">
      <Button size="sm" variant="primary" disabled={busy} onClick={() => onDecide(true)}>
        Approve
      </Button>
      <Button size="sm" variant="destructive" disabled={busy} onClick={() => onDecide(false)}>
        Refuse
      </Button>
    </div>
  );
}

function CertificateCell({ reference }: Readonly<{ reference: string | null }>) {
  if (reference === null) {
    return <span className="text-xs text-muted-foreground">Not issued</span>;
  }
  return <Mono>{reference}</Mono>;
}

function Retention() {
  const { has } = useRoles();
  const holds = has("head_of_legal");
  const policies = useApi<RetentionRow[]>("/retention");
  const [reason, setReason] = React.useState<Record<string, string>>({});
  const rows = policies.data ?? [];

  const toggle = useAction(async (recordClass: string, hold: boolean) => {
    await api(`/retention/${recordClass}/hold`, {
      method: "POST",
      body: { hold, reason: hold ? reason[recordClass] : null },
    });
    policies.reload();
  });
  const [holding, setHolding] = React.useState<{ recordClass: string; hold: boolean } | null>(
    null,
  );

  return (
    <div className="space-y-4">
      <Notice tone="info" title="Legal holds">
        {holds
          ? "A legal hold prevents deletion until it is lifted by an authorised person."
          : "A legal hold prevents deletion until it is lifted. Only the Head of Legal places or lifts one."}
      </Notice>

      {toggle.error ? (
        <Refusal title="That hold was not changed" reason={toggle.error.message} />
      ) : null}

      <StepUpGate action="Placing or lifting a legal hold" state={toggle} />
      <Confirm
        open={holding !== null}
        title={
          holding?.hold
            ? `Place a legal hold on ${titleCase(holding.recordClass)}?`
            : `Lift the legal hold on ${titleCase(holding?.recordClass ?? "")}?`
        }
        detail={
          holding?.hold
            ? "Nothing in this record class can be deleted until the hold is lifted."
            : "Records in this class become subject to their retention schedule again, including deletion."
        }
        confirmLabel={holding?.hold ? "Place the hold" : "Lift the hold"}
        destructive={!holding?.hold}
        busy={toggle.busy}
        onCancel={() => setHolding(null)}
        onConfirm={() => {
          const held = holding;
          setHolding(null);
          if (held) void toggle.run(held.recordClass, held.hold);
        }}
      />

      <Card>
        <CardHeader title="Retention schedules" />
        <DataTable minWidth="62rem" label="Retention schedules">
          <Row cols={RETENTION_COLS} head>
            <div>Record class</div>
            <div>Retain</div>
            <div>Second approval</div>
            <div>Legal hold</div>
            <div>Hold</div>
          </Row>
          <DataState
            loading={policies.loading}
            errorMessage={policies.error?.message}
            errorTitle="Retention is not available to you"
            isEmpty={rows.length === 0}
            emptyTitle="No retention policy is configured"
          >
            {rows.map((policy) => (
              <Row key={policy.record_class} cols={RETENTION_COLS}>
                <div className="min-w-0">
                  <div className="truncate text-sm font-medium">
                    {titleCase(policy.record_class)}
                  </div>
                  <div
                    className="truncate text-xs text-muted-foreground"
                    title={policy.description || undefined}
                  >
                    {policy.description || "No description"}
                  </div>
                </div>
                <div className="whitespace-nowrap text-sm">{`${policy.retain_years} years`}</div>
                <div className="whitespace-nowrap text-sm">
                  {policy.deletion_requires_approval ? "Required" : "Not required"}
                </div>
                <div>
                  <Pill tone={policy.legal_hold ? "bad" : "neutral"}>
                    {policy.legal_hold ? "Under hold" : "No hold"}
                  </Pill>
                </div>
                <div className="flex min-w-0 items-center gap-2">
                  {!holds ? (
                    <p
                      className="min-w-0 flex-1 truncate text-xs text-muted-foreground"
                      title={policy.hold_reason ?? undefined}
                    >
                      {policy.legal_hold ? policy.hold_reason : "Head of Legal only"}
                    </p>
                  ) : policy.legal_hold ? (
                    <>
                      <p
                        className="min-w-0 flex-1 truncate text-xs text-muted-foreground"
                        title={policy.hold_reason ?? undefined}
                      >
                        {policy.hold_reason}
                      </p>
                      <Button
                        size="sm"
                        className="shrink-0 whitespace-nowrap"
                        disabled={toggle.busy} loading={toggle.busy}
                        onClick={() => setHolding({ recordClass: policy.record_class, hold: false })}
                      >
                        Lift the hold
                      </Button>
                    </>
                  ) : (
                    <>
                      <Input
                        aria-label={`Reason for a legal hold on ${titleCase(policy.record_class)}`}
                        className="h-8 min-w-0 flex-1"
                        value={reason[policy.record_class] ?? ""}
                        onChange={(event) =>
                          setReason({
                            ...reason,
                            [policy.record_class]: event.target.value,
                          })
                        }
                        placeholder="Why the hold is needed"
                      />
                      <Button
                        size="sm"
                        variant="destructive"
                        className="shrink-0 whitespace-nowrap"
                        disabled={toggle.busy || (reason[policy.record_class] ?? "") === ""} loading={toggle.busy}
                        onClick={() => setHolding({ recordClass: policy.record_class, hold: true })}
                      >
                        Place a legal hold
                      </Button>
                    </>
                  )}
                </div>
              </Row>
            ))}
          </DataState>
        </DataTable>
      </Card>

      {has("counsel", "head_of_legal", "auditor") ? (
        <>
          <LegalHoldsSection />
          <DisposalQueueSection />
        </>
      ) : null}
    </div>
  );
}

function Boundary() {
  const { has } = useRoles();
  const canDecide = has("head_of_legal", "management");
  const canRequestExport = has("head_of_legal", "auditor");
  const canCertify = has("head_of_legal");
  const exports = useApi<ExportListRow[]>("/exports");
  const seesDeletions = has("admin", "head_of_legal", "auditor", "management");
  const deletions = useApi<DeletionListRow[]>(seesDeletions ? "/deletions" : null);
  const [form, setForm] = React.useState({ record_class: RECORD_CLASSES[0], reason: "" });
  const [certificates, setCertificates] = React.useState<Record<string, string>>({});

  const requestExport = useAction(async () => {
    await api("/exports", {
      method: "POST",
      body: { record_class: form.record_class, reason: form.reason, data_classes: ["internal"] },
    });
    setForm({ ...form, reason: "" });
    exports.reload();
  });

  const decideExport = useAction(async (id: string, approve: boolean) => {
    await api(`/exports/${id}/decision`, { method: "POST", body: { approve } });
    exports.reload();
  });

  const decideDeletion = useAction(async (id: string, approve: boolean) => {
    await api(`/deletions/${id}/decision`, { method: "POST", body: { approve } });
    deletions.reload();
  });

  const [deciding, setDeciding] = React.useState<{
    kind: "export" | "deletion";
    id: string;
    approve: boolean;
  } | null>(null);

  const downloadExport = useAction(async (id: string) => {
    const link = await api<{ download_url: string }>(`/exports/${id}/download-link`);
    await download(link.download_url, `export-${id}.zip`);
  });

  const issueCertificate = useAction(async (id: string) => {
    const result = await api<{ certificate_reference: string }>(
      `/deletions/${id}/certificate`,
      { method: "POST" },
    );
    setCertificates((previous) => ({ ...previous, [id]: result.certificate_reference }));
    deletions.reload();
  });

  const error =
    requestExport.error ??
    decideExport.error ??
    decideDeletion.error ??
    issueCertificate.error ??
    downloadExport.error;
  const [classFilter, setClassFilter] = React.useState("all");
  const [statusFilter, setStatusFilter] = React.useState("all");
  const allExports = React.useMemo(() => exports.data ?? [], [exports.data]);
  const allDeletions = React.useMemo(() => deletions.data ?? [], [deletions.data]);
  const keep = React.useCallback(
    (row: { record_class: string; status: string }) =>
      (classFilter === "all" || row.record_class === classFilter) &&
      (statusFilter === "all" || row.status === statusFilter),
    [classFilter, statusFilter],
  );
  const exportRows = React.useMemo(() => allExports.filter(keep), [allExports, keep]);
  const deletionRows = React.useMemo(() => allDeletions.filter(keep), [allDeletions, keep]);
  const exportPage = usePaged(exportRows);
  const deletionPage = usePaged(deletionRows);
  const both = [...allExports, ...allDeletions];

  return (
    <div className="space-y-4">
      <Notice tone="warn" title="Export and deletion">
        {canDecide
          ? "Exports and deletions need a second approval from another Head of Legal or a member of Management. Nobody approves their own request."
          : "Exports and deletions need a second approval from the Head of Legal or Management. This view is read only for your role."}
      </Notice>

      {error ? <Refusal title="That action was refused" reason={error.message} /> : null}

      <StepUpGate action="Approving a bulk export" state={decideExport} />
      <StepUpGate action="Approving a deletion" state={decideDeletion} />
      <StepUpGate action="Downloading a bulk export" state={downloadExport} />
      <Confirm
        open={deciding !== null}
        title={
          deciding?.kind === "export"
            ? deciding.approve
              ? "Approve this bulk export?"
              : "Refuse this bulk export?"
            : deciding?.approve
              ? "Approve this deletion?"
              : "Refuse this deletion?"
        }
        detail={
          deciding?.approve
            ? deciding.kind === "export"
              ? "The records are released for export. This is the second approval."
              : "Deletion cannot be undone once it is carried out."
            : "The request is refused and nothing is released or deleted."
        }
        confirmLabel={deciding?.approve ? "Approve" : "Refuse"}
        destructive={!deciding?.approve || deciding?.kind === "deletion"}
        busy={decideExport.busy || decideDeletion.busy}
        onCancel={() => setDeciding(null)}
        onConfirm={() => {
          const held = deciding;
          setDeciding(null);
          if (!held) return;
          if (held.kind === "export") void decideExport.run(held.id, held.approve);
          else void decideDeletion.run(held.id, held.approve);
        }}
      />

      {canRequestExport ? (
      <Card>
        <CardHeader
          title="Request an export"
          subtitle="Restricted content is not included."
        />
        <CardBody>
          <div className="grid gap-4 sm:grid-cols-[12rem_minmax(0,1fr)]">
            <Field label="Record class">
              <Select
                value={form.record_class}
                onChange={(event) => setForm({ ...form, record_class: event.target.value })}
              >
                {RECORD_CLASSES.map((value) => (
                  <option key={value} value={value}>
                    {titleCase(value)}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Reason" required>
              <Textarea
                rows={2}
                value={form.reason}
                onChange={(event) => setForm({ ...form, reason: event.target.value })}
                placeholder="What the export is for and who asked for it"
              />
            </Field>
          </div>
          <div className="mt-4 flex items-center justify-end gap-3 border-t pt-4">
            <Button
              variant="primary"
              disabled={requestExport.busy || form.reason.trim() === ""} loading={requestExport.busy}
              onClick={() => requestExport.run()}
            >
              {requestExport.busy ? "Requesting" : "Request the export"}
            </Button>
          </div>
        </CardBody>
      </Card>
      ) : null}

      <FilterBar>
        <div className="text-sm text-muted-foreground">
          Narrow both the export and the deletion requests.
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <FilterSelect
            label="Record class"
            value={classFilter}
            onChange={setClassFilter}
            options={optionsFrom(both.map((row) => row.record_class))}
          />
          <FilterSelect
            label="Status"
            value={statusFilter}
            onChange={setStatusFilter}
            options={optionsFrom(both.map((row) => row.status))}
          />
        </div>
      </FilterBar>

      <Card>
        <CardHeader title="Export requests" />
        <DataTable minWidth="51.25rem" label="Export requests">
          <Row cols={EXPORT_COLS} head>
            <div>Record class</div>
            <div>Reason</div>
            <div>Status</div>
            <div>Second approval</div>
            <div>Download</div>
          </Row>
          <DataState
            loading={exports.loading}
            errorMessage={exports.error?.message}
            errorTitle="Exports are not available to you"
            isEmpty={exportRows.length === 0}
            emptyTitle={allExports.length ? "No export matches these filters" : "No export has been requested"}
          >
            {exportPage.pageRows.map((row) => (
              <Row key={row.id} cols={EXPORT_COLS}>
                <div className="min-w-0">
                  <div className="truncate text-sm">
                    {row.record_class === "matter_export" ? "Matter export" : titleCase(row.record_class)}
                  </div>
                  {row.record_class === "matter_export" && row.scope?.matter_number ? (
                    <Mono className="block truncate">{row.scope.matter_number}</Mono>
                  ) : null}
                </div>
                <div className="truncate text-sm" title={row.reason}>{row.reason}</div>
                <div>
                  <Pill tone={decisionTone(row.status)}>{titleCase(row.status)}</Pill>
                </div>
                <div>
                  <SecondApproval
                    status={row.status}
                    decidedAt={row.decided_at}
                    busy={decideExport.busy}
                    canDecide={canDecide}
                    mine={Boolean(row.requested_by_me)}
                    onDecide={(approve) => setDeciding({ kind: "export", id: row.id, approve })}
                  />
                </div>
                <div>
                  {row.can_download ? (
                    <div className="flex min-w-0 items-center gap-2">
                      <Button
                        size="sm"
                        variant="primary"
                        className="shrink-0 whitespace-nowrap"
                        loading={downloadExport.busy}
                        onClick={() => void downloadExport.run(row.id)}
                      >
                        Download
                      </Button>
                      <ExpiryNote expiresAt={row.expires_at ?? null} />
                    </div>
                  ) : (
                    <span
                      className="block truncate text-xs text-muted-foreground"
                      title="Only the requester can download, within the approval window."
                    >
                      Not available
                    </span>
                  )}
                </div>
              </Row>
            ))}
          </DataState>
        </DataTable>
        <Pager paged={exportPage} noun="exports" />
      </Card>

      {seesDeletions ? (
      <Card>
        <CardHeader
          title="Deletion requests"
          subtitle="Approved deletions create a retained certificate."
        />
        <DataTable minWidth="56.25rem" label="Deletion requests">
          <Row cols={DELETION_COLS} head>
            <div>Record class</div>
            <div>Object</div>
            <div>Status</div>
            <div>Certificate</div>
            <div>Action</div>
          </Row>
          <DataState
            loading={deletions.loading}
            errorMessage={deletions.error?.message}
            errorTitle="Deletions are not available to you"
            isEmpty={deletionRows.length === 0}
            emptyTitle={allDeletions.length ? "No deletion matches these filters" : "No deletion has been requested"}
          >
            {deletionPage.pageRows.map((row) => (
              <Row key={row.id} cols={DELETION_COLS}>
                <div className="truncate text-sm">{titleCase(row.record_class)}</div>
                <div className="min-w-0">
                  <div className="truncate text-sm" title={row.object_reference}>{row.object_reference}</div>
                  <div className="truncate text-xs text-muted-foreground" title={row.reason}>{row.reason}</div>
                </div>
                <div>
                  <Pill tone={decisionTone(row.status)}>{titleCase(row.status)}</Pill>
                </div>
                <div>
                  <CertificateCell
                    reference={row.certificate_reference ?? certificates[row.id] ?? null}
                  />
                </div>
                <div className="flex min-w-0 gap-2 whitespace-nowrap">
                  {row.status === "pending" && (!canDecide || row.requested_by_me) ? (
                    <span
                      className="block truncate text-xs text-muted-foreground"
                      title={row.requested_by_me ? WAITING_FOR_OTHER : "Awaiting the Head of Legal or Management"}
                    >
                      {row.requested_by_me ? WAITING_FOR_OTHER : "Awaiting the Head of Legal or Management"}
                    </span>
                  ) : null}
                  {row.status === "pending" && canDecide && !row.requested_by_me ? (
                    <>
                      <Button
                        size="sm"
                        variant="primary"
                        disabled={decideDeletion.busy} loading={decideDeletion.busy}
                        onClick={() => setDeciding({ kind: "deletion", id: row.id, approve: true })}
                      >
                        Approve
                      </Button>
                      <Button
                        size="sm"
                        variant="destructive"
                        disabled={decideDeletion.busy} loading={decideDeletion.busy}
                        onClick={() => setDeciding({ kind: "deletion", id: row.id, approve: false })}
                      >
                        Refuse
                      </Button>
                    </>
                  ) : null}
                  {canCertify && row.status === "approved" && row.certificate_reference === null ? (
                    <Button
                      size="sm"
                      disabled={issueCertificate.busy} loading={issueCertificate.busy}
                      onClick={() => issueCertificate.run(row.id)}
                    >
                      Issue certificate
                    </Button>
                  ) : null}
                </div>
              </Row>
            ))}
          </DataState>
        </DataTable>
        <Pager paged={deletionPage} noun="deletions" />
      </Card>
      ) : null}
    </div>
  );
}

function ExpiryNote({ expiresAt }: Readonly<{ expiresAt: string | null }>) {
  const text = expiresAt ? `Expires ${formatDateTime(expiresAt)}` : "Valid 15 minutes";
  return (
    <span className="min-w-0 truncate text-xs text-muted-foreground" title={text}>
      {text}
    </span>
  );
}

/*
  Registration is a deployment act, not a screen. A connector is code that
  knows how to talk to something, and a row added here would name a route
  nothing can travel. What a register answers is the opposite question, and
  that one belongs on a screen: what routes exist, who owns each, what each may
  carry, when somebody last looked at it, and what has actually gone through.
*/
function Connectors() {
  return <ConnectorsSection />;
}

/*
  Clearing someone else's second factor is the request an attacker would most
  like to make, so it is bounded rather than convenient: administrators only,
  a fresh authentication, a reason that is recorded against both accounts, and
  it enrols nothing in its place. The next privileged act that person attempts
  refuses until they have enrolled a new device.
*/
const IDENTITY_CHECKS = [
  { id: "video_call", label: "Video call" },
  { id: "in_person", label: "In person" },
  { id: "call_back_known_number", label: "Called back on a known number" },
  { id: "line_manager", label: "Confirmed by their line manager" },
];

function textProblem(value: string, what: string): string | null {
  const length = value.trim().length;
  if (length < 10) return `Give ${what} of at least 10 characters.`;
  if (length > 500) return `Keep ${what} to 500 characters or fewer.`;
  return null;
}

function focusById(id: string) {
  globalThis.document?.getElementById(id)?.focus();
}

function ResetSecondFactor({
  user,
  onDone,
}: Readonly<{ user: UserRow; onDone: () => void }>) {
  const { has } = useRoles();
  const { me } = useSession();
  const [open, setOpen] = React.useState(false);
  const [form, setForm] = React.useState({ reason: "", identity_check: "", identity_note: "" });
  const [local, setLocal] = React.useState<Record<string, string>>({});
  const prefix = `mfa-reset-${user.id}`;

  const reset = useAction(async () => {
    await api(`/users/${user.id}/mfa/reset`, {
      method: "POST",
      body: {
        reason: form.reason.trim(),
        identity_check: form.identity_check,
        identity_note: form.identity_note.trim(),
      },
    });
    onDone();
    setOpen(false);
  });

  if (!has("admin") || user.id === me?.id) return null;

  const server = reset.error?.fieldErrors ?? {};
  const errorFor = (field: string) => local[field] ?? server[field] ?? null;
  const formError =
    Object.keys(local).length > 0
      ? "Correct the fields marked in red."
      : reset.error && Object.keys(server).length === 0
        ? reset.error.message
        : null;

  function submit() {
    const problems: Record<string, string> = {};
    const reason = textProblem(form.reason, "a reason");
    if (reason) problems.reason = reason;
    if (!IDENTITY_CHECKS.some((one) => one.id === form.identity_check)) {
      problems.identity_check = "Say how you confirmed it is really them.";
    }
    const note = textProblem(form.identity_note, "a note on the check");
    if (note) problems.identity_note = note;
    setLocal(problems);
    const first = ["reason", "identity_check", "identity_note"].find((field) => problems[field]);
    if (first) {
      focusById(`${prefix}-${first}`);
      return;
    }
    void reset.run();
  }

  const change = (field: keyof typeof form, value: string) => {
    setForm((current) => ({ ...current, [field]: value }));
    setLocal((current) => {
      if (!(field in current)) return current;
      const next = { ...current };
      delete next[field];
      return next;
    });
  };

  return (
    <>
      <IconButton
        icon="shield"
        tone="destructive"
        label={`Reset the second factor for ${user.name}`}
        onClick={() => {
          setForm({ reason: "", identity_check: "", identity_note: "" });
          setLocal({});
          setOpen(true);
        }}
      />
      <Modal
        open={open}
        title={`Reset the second factor for ${user.name}`}
        subtitle="Their authenticator and every recovery code stop working, and every session they hold ends at once, so they are signed out everywhere. They enrol a new device themselves, and until they do, anything needing a step-up refuses."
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
            <Button variant="destructive" loading={reset.busy} onClick={submit}>
              Reset it and sign them out
            </Button>
          </div>
        }
      >
        <Field
          label="Why"
          required
          error={errorFor("reason")}
          hint="Between 10 and 500 characters. Recorded against both accounts."
        >
          <Textarea
            id={`${prefix}-reason`}
            rows={2}
            maxLength={500}
            value={form.reason}
            onChange={(event) => change("reason", event.target.value)}
          />
        </Field>
        <Field label="How you confirmed it is them" required error={errorFor("identity_check")}>
          <Select
            id={`${prefix}-identity_check`}
            value={form.identity_check}
            onChange={(event) => change("identity_check", event.target.value)}
          >
            <option value="">Choose the check you made</option>
            {IDENTITY_CHECKS.map((one) => (
              <option key={one.id} value={one.id}>
                {one.label}
              </option>
            ))}
          </Select>
        </Field>
        <Field
          label="What the check showed"
          required
          error={errorFor("identity_note")}
          hint="Between 10 and 500 characters. For example who you spoke to and when."
        >
          <Textarea
            id={`${prefix}-identity_note`}
            rows={2}
            maxLength={500}
            value={form.identity_note}
            onChange={(event) => change("identity_note", event.target.value)}
          />
        </Field>
      </Modal>
      <StepUpGate action="Resetting someone else's second factor" state={reset} />
    </>
  );
}

/*
  Four actions per person, and each label longer than the button. Icons with a
  tooltip and an accessible name, because the row is what people scan and five
  words of chrome on every row is what stopped them scanning it.
*/
function IconButton({
  icon,
  label,
  tone = "default",
  disabled,
  onClick,
}: Readonly<{
  icon: IconName;
  label: string;
  tone?: "default" | "destructive" | "primary";
  disabled?: boolean;
  onClick: () => void;
}>) {
  return (
    <Button
      size="sm"
      variant={tone === "default" ? "ghost" : tone}
      className="h-8 w-8 border-border px-0"
      title={label}
      aria-label={label}
      disabled={disabled}
      onClick={onClick}
    >
      <Icon name={icon} className="h-4 w-4" />
    </Button>
  );
}

/*
  The five practice areas the platform issues matter numbers under. A
  specialism is one of these, and a matter opening in that area proposes the
  people who hold it before anybody else.
*/
const SPECIALISMS: { code: string; label: string }[] = [
  { code: "com", label: "Commercial" },
  { code: "emp", label: "Employment" },
  { code: "ipr", label: "Intellectual property" },
  { code: "dpr", label: "Data protection" },
  { code: "crp", label: "Corporate" },
];

function SpecialismChoice({
  value,
  onChange,
}: Readonly<{ value: string[]; onChange: (next: string[]) => void }>) {
  return (
    <div className="flex flex-wrap gap-1.5">
      {SPECIALISMS.map((one) => {
        const held = value.includes(one.code);
        return (
          <button
            key={one.code}
            type="button"
            onClick={() =>
              onChange(held ? value.filter((c) => c !== one.code) : [...value, one.code])
            }
            className={cn(
              "rounded-full border px-2.5 py-1 text-xs transition-colors",
              held
                ? "border-primary bg-primary/15 text-foreground"
                : "border-border text-muted-foreground hover:text-foreground",
            )}
          >
            {one.label}
          </button>
        );
      })}
    </div>
  );
}

function specialismLabels(codes: string[]): string {
  return codes
    .map((code) => SPECIALISMS.find((one) => one.code === code)?.label ?? titleCase(code))
    .join(", ");
}

const ASSIGNABLE_ROLES = [
  "requester",
  "counsel",
  "head_of_legal",
  "finance",
  "procurement",
  "management",
  "auditor",
  "consultant",
  "admin",
];

const ENTITIES = ["DSN", "EAI"];

/*
  Entity membership is the hard boundary, so it is offered as the three
  answers there are rather than as a pair of checkboxes somebody can leave
  empty. Reach is the intersection of role and entity, never the wider of
  them: a person left on DSN alone cannot open an EAI matter whatever their
  role says.
*/
function EntityChoice({
  id,
  value,
  disabled,
  onChange,
}: Readonly<{
  id?: string;
  value: string[];
  disabled?: boolean;
  onChange: (next: string[]) => void;
}>) {
  const current = value.length === 2 ? "both" : (value[0] ?? "DSN");
  return (
    <Select
      id={id}
      disabled={disabled}
      value={current}
      onChange={(event) =>
        onChange(event.target.value === "both" ? [...ENTITIES] : [event.target.value])
      }
    >
      <option value="DSN">DSN only</option>
      <option value="EAI">EAI only</option>
      <option value="both">Both entities</option>
    </Select>
  );
}

const LEGAL_ROLES = ["counsel", "head_of_legal"];

const OWN_ROLES_NOTE =
  "You cannot change your own roles. Another administrator makes that change, so every grant is somebody else's decision.";
const LEGAL_ONLY_NOTE =
  "The Head of Legal manages Legal roles only. Ask an administrator to change this person's roles or entities.";

function RoleChoice({
  id,
  value,
  allowed,
  disabled,
  onChange,
}: Readonly<{
  id?: string;
  value: string[];
  allowed: readonly string[];
  disabled?: boolean;
  onChange: (next: string[]) => void;
}>) {
  const shown = ASSIGNABLE_ROLES.filter((role) => allowed.includes(role) || value.includes(role));
  return (
    <div className="flex flex-wrap gap-1.5">
      {shown.map((role, index) => {
        const held = value.includes(role);
        const locked = disabled || !allowed.includes(role);
        return (
          <button
            key={role}
            id={index === 0 ? id : undefined}
            type="button"
            disabled={locked}
            aria-pressed={held}
            onClick={() =>
              onChange(held ? value.filter((one) => one !== role) : [...value, role])
            }
            className={cn(
              "rounded-full border px-2.5 py-1 text-xs transition-colors disabled:cursor-not-allowed disabled:opacity-60",
              held
                ? "border-primary bg-primary/15 text-foreground"
                : "border-border text-muted-foreground hover:text-foreground",
            )}
          >
            {roleLabel(role)}
          </button>
        );
      })}
    </div>
  );
}

const EMAIL_PATTERN = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

function nameProblem(value: string): string | null {
  const length = value.trim().length;
  if (length < 2) return "Give a name of at least 2 characters.";
  if (length > 255) return "Keep the name to 255 characters or fewer.";
  return null;
}

function ceilingProblem(value: string): string | null {
  if (!/^\d+$/.test(value.trim())) return "Give a whole number from 1 to 100.";
  const number = Number(value);
  if (number < 1 || number > 100) return "Give a whole number from 1 to 100.";
  return null;
}

function rolesProblem(roles: string[], allowed: readonly string[]): string | null {
  if (roles.length === 0) return "Give at least one role.";
  const outside = roles.filter((role) => !allowed.includes(role));
  if (outside.length) return `You cannot give ${outside.map(roleLabel).join(", ")}.`;
  return null;
}

function firstProblem(order: readonly string[], problems: Record<string, string>, prefix: string) {
  const first = order.find((field) => problems[field]);
  if (first) focusById(`${prefix}-${first}`);
}

function withoutKey(current: Record<string, string>, key: string) {
  if (!(key in current)) return current;
  const next = { ...current };
  delete next[key];
  return next;
}

function FormError({ message }: Readonly<{ message: string | null }>) {
  if (!message) return null;
  return (
    <span role="alert" className="mr-auto text-xs text-destructive">
      {message}
    </span>
  );
}

const ADD_ORDER = ["name", "work_email", "roles", "entities", "workload_ceiling", "password"] as const;

/*
  Adding somebody used to mean editing the seed file, which in practice meant
  asking whoever had a terminal. The password is set here and never shown
  again: it is hashed on the way in, and the audit records that it was set
  rather than what it was.
*/
function AddPerson({ onDone }: Readonly<{ onDone: () => void }>) {
  const { has } = useRoles();
  const allowed = has("admin") ? ASSIGNABLE_ROLES : LEGAL_ROLES;
  const blank = () => ({
    name: "",
    work_email: "",
    roles: [has("admin") ? "requester" : "counsel"] as string[],
    entities: ["DSN"] as string[],
    specialisms: [] as string[],
    workload_ceiling: "10",
    password: "",
  });
  const [open, setOpen] = React.useState(false);
  const [form, setForm] = React.useState(blank);
  const [local, setLocal] = React.useState<Record<string, string>>({});

  const add = useAction(async () => {
    await api("/users", {
      method: "POST",
      body: {
        name: form.name.trim(),
        work_email: form.work_email.trim(),
        roles: form.roles,
        entities: form.entities,
        specialisms: form.specialisms,
        workload_ceiling: Number(form.workload_ceiling),
        password: form.password,
      },
    });
    onDone();
    setOpen(false);
  });

  const server = add.error?.fieldErrors ?? {};
  const errorFor = (field: string) => local[field] ?? server[field] ?? null;
  const formError =
    Object.keys(local).length > 0
      ? "Correct the fields marked in red."
      : add.error && Object.keys(server).length === 0
        ? add.error.message
        : add.error
          ? "Correct the fields marked in red."
          : null;

  React.useEffect(() => {
    if (add.error) firstProblem(ADD_ORDER, add.error.fieldErrors, "add-person");
  }, [add.error]);

  const set = <K extends keyof ReturnType<typeof blank>>(key: K, value: ReturnType<typeof blank>[K]) => {
    setForm((current) => ({ ...current, [key]: value }));
    setLocal((current) => withoutKey(current, key));
  };

  function submit() {
    const problems: Record<string, string> = {};
    const name = nameProblem(form.name);
    if (name) problems.name = name;
    const email = form.work_email.trim();
    if (!EMAIL_PATTERN.test(email)) problems.work_email = "Give a work email such as name@dsn.example.";
    else if (email.length > 320) problems.work_email = "Keep the email to 320 characters or fewer.";
    const roles = rolesProblem(form.roles, allowed);
    if (roles) problems.roles = roles;
    if (form.entities.length === 0) problems.entities = "Choose at least one entity.";
    const ceiling = ceilingProblem(form.workload_ceiling);
    if (ceiling) problems.workload_ceiling = ceiling;
    if (form.password.length < 12) problems.password = "Use at least 12 characters.";
    else if (form.password.length > 200) problems.password = "Keep the password to 200 characters or fewer.";
    setLocal(problems);
    if (Object.keys(problems).length) {
      firstProblem(ADD_ORDER, problems, "add-person");
      return;
    }
    void add.run();
  }

  return (
    <>
      <Button
        variant="primary"
        onClick={() => {
          setForm(blank());
          setLocal({});
          setOpen(true);
        }}
      >
        Add a person
      </Button>
      <Modal
        open={open}
        title="Add a person"
        subtitle="Roles say what they may do. Entities say where. Reach is the intersection, never the wider of the two."
        onClose={() => setOpen(false)}
        footer={
          <div className="flex w-full flex-wrap items-center justify-end gap-3">
            <FormError message={formError} />
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button variant="primary" loading={add.busy} onClick={submit}>
              {add.busy ? "Adding" : "Add them"}
            </Button>
          </div>
        }
      >
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Name" required error={errorFor("name")}>
            <Input
              id="add-person-name"
              maxLength={255}
              value={form.name}
              onChange={(event) => set("name", event.target.value)}
            />
          </Field>
          <Field label="Work email" required hint="This is also how they sign in." error={errorFor("work_email")}>
            <Input
              id="add-person-work_email"
              type="email"
              maxLength={320}
              value={form.work_email}
              onChange={(event) => set("work_email", event.target.value)}
            />
          </Field>
        </div>

        <Field
          label="Roles"
          required
          error={errorFor("roles")}
          hint={
            has("admin")
              ? null
              : "The Head of Legal adds Legal Associates and Heads of Legal only. An administrator gives any other role."
          }
        >
          <RoleChoice
            id="add-person-roles"
            value={form.roles}
            allowed={allowed}
            onChange={(roles) => set("roles", roles)}
          />
        </Field>

        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Entities" required error={errorFor("entities")}>
            <EntityChoice
              id="add-person-entities"
              value={form.entities}
              onChange={(entities) => set("entities", entities)}
            />
          </Field>
          <Field
            label="Most open matters at once"
            hint="From 1 to 100. The proposal will not put an eleventh matter on somebody set to ten."
            error={errorFor("workload_ceiling")}
          >
            <Input
              id="add-person-workload_ceiling"
              inputMode="numeric"
              value={form.workload_ceiling}
              onChange={(event) => set("workload_ceiling", event.target.value)}
            />
          </Field>
        </div>

        <Field
          label="Practice areas"
          hint="When a matter opens in one of these, the platform proposes them as its owner before anybody else."
        >
          <SpecialismChoice
            value={form.specialisms}
            onChange={(specialisms) => set("specialisms", specialisms)}
          />
        </Field>

        <Field
          label="First password"
          required
          hint="At least 12 characters. You will know it, so they are expected to change it."
          error={errorFor("password")}
        >
          <PasswordInput
            id="add-person-password"
            autoComplete="new-password"
            maxLength={200}
            value={form.password}
            onChange={(event) => set("password", event.target.value)}
          />
        </Field>
      </Modal>
      <StepUpGate action="Adding a person" state={add} />
    </>
  );
}

const EDIT_ORDER = ["name", "roles", "entities", "workload_ceiling", "reason"] as const;

function EditPerson({
  user,
  onDone,
}: Readonly<{ user: UserRow; onDone: () => void }>) {
  const { has } = useRoles();
  const { me } = useSession();
  const actorIsAdmin = has("admin");
  const self = user.id === me?.id;
  const legalOnly = user.roles.length > 0 && user.roles.every((role) => LEGAL_ROLES.includes(role));
  const rolesLocked = self || (!actorIsAdmin && !legalOnly);
  const entitiesLocked = !actorIsAdmin && !legalOnly;
  const allowed = actorIsAdmin ? ASSIGNABLE_ROLES : LEGAL_ROLES;
  const prefix = `edit-person-${user.id}`;

  const [open, setOpen] = React.useState(false);
  const [roles, setRoles] = React.useState(user.roles);
  const [entities, setEntities] = React.useState(user.entities);
  const [name, setName] = React.useState(user.name);
  const [specialisms, setSpecialisms] = React.useState(user.specialisms);
  const [ceiling, setCeiling] = React.useState(String(user.workload_ceiling));
  const [reason, setReason] = React.useState("");
  const [local, setLocal] = React.useState<Record<string, string>>({});

  const save = useAction(async () => {
    await api(`/users/${user.id}`, {
      method: "PATCH",
      body: {
        name: name.trim(),
        ...(rolesLocked ? {} : { roles }),
        ...(entitiesLocked ? {} : { entities }),
        specialisms,
        workload_ceiling: Number(ceiling),
        reason: reason.trim(),
      },
    });
    onDone();
    setOpen(false);
    setReason("");
  });

  const server = save.error?.fieldErrors ?? {};
  const errorFor = (field: string) => local[field] ?? server[field] ?? null;
  const formError =
    Object.keys(local).length > 0
      ? "Correct the fields marked in red."
      : save.error && Object.keys(server).length === 0
        ? save.error.message
        : save.error
          ? "Correct the fields marked in red."
          : null;

  React.useEffect(() => {
    if (save.error) firstProblem(EDIT_ORDER, save.error.fieldErrors, prefix);
  }, [save.error, prefix]);

  const clear = (field: string) => setLocal((current) => withoutKey(current, field));

  function submit() {
    const problems: Record<string, string> = {};
    const nameIssue = nameProblem(name);
    if (nameIssue) problems.name = nameIssue;
    if (!rolesLocked) {
      const changed = [
        ...roles.filter((role) => !user.roles.includes(role)),
        ...user.roles.filter((role) => !roles.includes(role)),
      ];
      if (roles.length === 0) problems.roles = "Give at least one role.";
      else if (changed.some((role) => !allowed.includes(role))) problems.roles = LEGAL_ONLY_NOTE;
    }
    if (!entitiesLocked && entities.length === 0) problems.entities = "Choose at least one entity.";
    const ceilingIssue = ceilingProblem(ceiling);
    if (ceilingIssue) problems.workload_ceiling = ceilingIssue;
    const length = reason.trim().length;
    if (length < 4) problems.reason = "Say why, in at least 4 characters.";
    else if (length > 500) problems.reason = "Keep the reason to 500 characters or fewer.";
    setLocal(problems);
    if (Object.keys(problems).length) {
      firstProblem(EDIT_ORDER, problems, prefix);
      return;
    }
    void save.run();
  }

  return (
    <>
      <IconButton
        icon="rename"
        label={`Edit ${user.name}`}
        onClick={() => {
          setName(user.name);
          setRoles(user.roles);
          setEntities(user.entities);
          setSpecialisms(user.specialisms);
          setCeiling(String(user.workload_ceiling));
          setReason("");
          setLocal({});
          setOpen(true);
        }}
      />
      <Modal
        open={open}
        title={`Edit ${user.name}`}
        subtitle={user.work_email}
        onClose={() => setOpen(false)}
        footer={
          <div className="flex w-full flex-wrap items-center justify-end gap-3">
            <FormError message={formError} />
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button variant="primary" loading={save.busy} onClick={submit}>
              {save.busy ? "Saving" : "Save"}
            </Button>
          </div>
        }
      >
        <Field label="Name" required error={errorFor("name")}>
          <Input
            id={`${prefix}-name`}
            maxLength={255}
            value={name}
            onChange={(event) => {
              setName(event.target.value);
              clear("name");
            }}
          />
        </Field>

        <Field
          label="Roles"
          required={!rolesLocked}
          error={errorFor("roles")}
          hint={
            self
              ? OWN_ROLES_NOTE
              : rolesLocked
                ? LEGAL_ONLY_NOTE
                : actorIsAdmin
                  ? null
                  : "The Head of Legal gives or removes Legal Associate and Head of Legal only."
          }
        >
          <RoleChoice
            id={`${prefix}-roles`}
            value={roles}
            allowed={allowed}
            disabled={rolesLocked}
            onChange={(next) => {
              setRoles(next);
              clear("roles");
            }}
          />
        </Field>

        <div className="grid gap-4 sm:grid-cols-2">
          <Field
            label="Entities"
            required={!entitiesLocked}
            error={errorFor("entities")}
            hint={entitiesLocked ? "Only an administrator changes the entities of somebody outside the Legal team." : null}
          >
            <EntityChoice
              id={`${prefix}-entities`}
              value={entities}
              disabled={entitiesLocked}
              onChange={(next) => {
                setEntities(next);
                clear("entities");
              }}
            />
          </Field>
          <Field label="Most open matters at once" hint="From 1 to 100." error={errorFor("workload_ceiling")}>
            <Input
              id={`${prefix}-workload_ceiling`}
              inputMode="numeric"
              value={ceiling}
              onChange={(event) => {
                setCeiling(event.target.value);
                clear("workload_ceiling");
              }}
            />
          </Field>
        </div>

        <Field
          label="Practice areas"
          hint="A matter opening in one of these proposes them as its owner first."
        >
          <SpecialismChoice value={specialisms} onChange={setSpecialisms} />
        </Field>

        <Field
          label="Why"
          required
          hint="Between 4 and 500 characters. Recorded beside what it was before."
          error={errorFor("reason")}
        >
          <Textarea
            id={`${prefix}-reason`}
            maxLength={500}
            value={reason}
            onChange={(event) => {
              setReason(event.target.value);
              clear("reason");
            }}
          />
        </Field>
      </Modal>
      <StepUpGate action="Changing what somebody reaches" state={save} />
    </>
  );
}

function SetPassword({ user, onDone }: Readonly<{ user: UserRow; onDone: () => void }>) {
  const [open, setOpen] = React.useState(false);
  const [password, setPassword] = React.useState("");
  const [reason, setReason] = React.useState("");

  const save = useAction(async () => {
    await api(`/users/${user.id}/password`, {
      method: "POST",
      body: { password, reason },
    });
    onDone();
    setOpen(false);
    setPassword("");
    setReason("");
  });

  return (
    <>
      <IconButton
        icon="key"
        label={`Set a password for ${user.name}`}
        onClick={() => setOpen(true)}
      />
      <Modal
        open={open}
        title={`Set a password for ${user.name}`}
        subtitle="You will know this password, so it is a reset and not a recovery. They are expected to change it, and the act is on the audit under both names."
        onClose={() => setOpen(false)}
        footer={
          <>
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button
              variant="primary"
              disabled={password.length < 12 || reason.trim().length < 4 || save.busy}
              onClick={() => void save.run()}
            >
              {save.busy ? "Setting" : "Set it"}
            </Button>
          </>
        }
      >
        {save.error ? (
          <Refusal title="It was not set" reason={save.error.message} />
        ) : null}
        <Field label="New password" required hint="At least 12 characters.">
          <PasswordInput
            autoComplete="new-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </Field>
        <Field label="Why" required>
          <Input value={reason} onChange={(event) => setReason(event.target.value)} />
        </Field>
      </Modal>
      <StepUpGate action="Setting somebody's password" state={save} />
    </>
  );
}

/*
  Suspension bites on the next request rather than the next sign-in: the
  active flag is read when a token is turned into a principal, so a session
  already open stops at its next call. Nothing is ever deleted, because the
  record is on decisions, approvals and the audit chain.
*/
function Suspend({ user, onDone }: Readonly<{ user: UserRow; onDone: () => void }>) {
  const { me } = useSession();
  const [open, setOpen] = React.useState(false);

  const change = useAction(async (reason: string) => {
    await api(`/users/${user.id}/status`, {
      method: "POST",
      body: { active: !user.active, reason },
    });
    onDone();
    setOpen(false);
  });

  if (user.id === me?.id) return null;

  return (
    <>
      <IconButton
        icon={user.active ? "suspend" : "reinstate"}
        tone={user.active ? "destructive" : "primary"}
        label={user.active ? `Suspend ${user.name}` : `Reinstate ${user.name}`}
        onClick={() => setOpen(true)}
      />
      <Confirm
        open={open}
        title={user.active ? `Suspend ${user.name}` : `Reinstate ${user.name}`}
        detail={
          user.active
            ? "They stop at their next request, not at their next sign-in. Nothing of theirs is deleted, and their name stays on every decision they made."
            : "They can sign in again with the password they already have."
        }
        confirmLabel={user.active ? "Suspend user" : "Reinstate user"}
        destructive={user.active}
        reasonLabel="Why"
        busy={change.busy}
        error={change.error?.message}
        onCancel={() => setOpen(false)}
        onConfirm={(reason: string) => void change.run(reason)}
      />
      <StepUpGate action="Suspending or reinstating somebody" state={change} />
    </>
  );
}

function People() {
  const { has } = useRoles();
  const { me } = useSession();
  const canWrite = has("admin", "head_of_legal");
  const isAdmin = has("admin");
  const delegates = has("head_of_legal");
  const users = useApi<UserRow[]>("/users");
  const [roleFilter, setRoleFilter] = React.useState("all");
  const [entityFilter, setEntityFilter] = React.useState("all");
  const everyone = React.useMemo(() => users.data ?? [], [users.data]);
  const rows = React.useMemo(
    () =>
      everyone.filter(
        (user) =>
          (roleFilter === "all" || user.roles.includes(roleFilter)) &&
          (entityFilter === "all" || user.entities.includes(entityFilter)),
      ),
    [everyone, roleFilter, entityFilter],
  );
  const paged = usePaged(rows);
  const cols = canWrite ? PEOPLE_COLS_WRITE : PEOPLE_COLS;

  return (
    <div className="space-y-4">
      <Notice tone="info" title="People and access">
        {isAdmin
          ? "Manage accounts, roles, organisation access and practice areas. Nobody changes their own roles."
          : canWrite
            ? "The Head of Legal manages Legal Associate and Head of Legal roles and sets delegations. An administrator changes any other role, passwords and suspensions. Nobody changes their own roles."
            : "Roles, organisation access and practice areas."}
      </Notice>

      <FilterBar>
        <div className="text-sm text-muted-foreground">{`${rows.length} of ${everyone.length} people`}</div>
        <div className="flex flex-wrap items-center gap-3">
          <FilterSelect
            label="Role"
            value={roleFilter}
            onChange={setRoleFilter}
            options={[
              ALL_OPTION,
              ...[...new Set(everyone.flatMap((user) => user.roles))]
                .sort()
                .map((id) => ({ id, label: roleLabel(id) })),
            ]}
          />
          <FilterSelect
            label="Entity"
            value={entityFilter}
            onChange={setEntityFilter}
            options={[ALL_OPTION, ...[...new Set(everyone.flatMap((user) => user.entities))].sort().map((id) => ({ id, label: id }))]}
          />
        </div>
      </FilterBar>

      <Card>
        <CardHeader
          title="People and permissions"
          actions={canWrite ? <AddPerson onDone={() => users.reload()} /> : null}
        />
        <DataTable minWidth={canWrite ? "74rem" : "58rem"} label="People">
          <Row cols={cols} head>
            <div>Name</div>
            <div>Roles</div>
            <div>Entities</div>
            <div>Practice areas</div>
            <div>Open matters</div>
            <div>Second factor</div>
            {canWrite ? <div>Actions</div> : null}
          </Row>
          <DataState
            loading={users.loading}
            errorMessage={users.error?.message}
            errorTitle="People are not available to you"
            isEmpty={rows.length === 0}
            emptyTitle={everyone.length ? "No person matches these filters" : "No person is registered"}
          >
            {paged.pageRows.map((user) => (
              <Row key={user.id} cols={cols}>
                <div className="min-w-0">
                  <div className="flex h-6 min-w-0 items-center gap-2">
                    <span className="truncate text-sm font-medium" title={user.name}>{user.name}</span>
                    {user.active ? null : <Pill tone="bad" className="shrink-0">Suspended</Pill>}
                  </div>
                  <div className="truncate text-xs text-muted-foreground" title={user.work_email}>
                    {user.work_email}
                  </div>
                </div>
                <RolePills roles={user.roles} />
                <div className="flex flex-nowrap gap-1">
                  {user.entities.map((entity) => (
                    <span
                      key={entity}
                      className={cn(
                        "rounded-full px-2 py-0.5 text-xs",
                        entityTone(entity).chip,
                      )}
                    >
                      {entity}
                    </span>
                  ))}
                </div>
                <div
                  className="truncate text-xs text-muted-foreground"
                  title={user.specialisms.length > 0 ? specialismLabels(user.specialisms) : undefined}
                >
                  {user.specialisms.length > 0
                    ? specialismLabels(user.specialisms)
                    : "None recorded"}
                </div>
                <div className="text-sm" title="Open matters against the workload ceiling">
                  <Pill tone={user.workload >= user.workload_ceiling ? "warn" : "neutral"}>
                    {`${user.workload} of ${user.workload_ceiling}`}
                  </Pill>
                </div>
                <div className="flex flex-nowrap items-center gap-1.5">
                  <Pill tone={user.mfa_enrolled ? "good" : "neutral"}>
                    {user.mfa_enrolled ? "Enrolled" : "Not enrolled"}
                  </Pill>
                  {user.password_must_change ? (
                    <span title="Password not yet changed">
                      <Pill tone="warn">Temp password</Pill>
                    </span>
                  ) : null}
                </div>
                {canWrite ? (
                  <div className="flex items-center gap-1.5 whitespace-nowrap">
                    <EditPerson user={user} onDone={() => users.reload()} />
                    {isAdmin ? <SetPassword user={user} onDone={() => users.reload()} /> : null}
                    <ResetSecondFactor user={user} onDone={() => users.reload()} />
                    {isAdmin ? <Suspend user={user} onDone={() => users.reload()} /> : null}
                    {delegates ? (
                      <Delegation
                        user={user}
                        people={everyone.filter((person) => person.id !== me?.id)}
                        onDone={() => users.reload()}
                      />
                    ) : null}
                  </div>
                ) : null}
              </Row>
            ))}
          </DataState>
        </DataTable>
        <Pager paged={paged} noun="people" />
      </Card>
    </div>
  );
}

function RolePills({ roles }: Readonly<{ roles: string[] }>) {
  const [first, ...rest] = roles;
  return (
    <div className="flex min-w-0 flex-nowrap items-center gap-1" title={roles.map(roleLabel).join(", ")}>
      {first ? <Pill tone="neutral">{roleLabel(first)}</Pill> : null}
      {rest.length ? <Pill tone="neutral">{`+${rest.length}`}</Pill> : null}
    </div>
  );
}

function fieldText(value: unknown): string {
  if (value === null || value === undefined) return "nothing";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

/*
  What changed, rather than two objects side by side. A reader looking at an
  audit row is asking one question, what is different, and answering it with
  the whole before and the whole after makes them do the diff themselves on
  the row where it matters most.
*/
function Changes({
  before,
  after,
}: Readonly<{
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
}>) {
  const keys = Array.from(
    new Set([...Object.keys(before ?? {}), ...Object.keys(after ?? {})]),
  ).filter((key) => fieldText(before?.[key]) !== fieldText(after?.[key]));

  if (keys.length === 0) {
    return <p className="text-xs text-muted-foreground">No field-level state was recorded.</p>;
  }

  return (
    <div className="space-y-1.5">
      {keys.map((key) => (
        <div key={key} className="grid gap-1 sm:grid-cols-[10rem_minmax(0,1fr)]">
          <div className="text-xs font-medium">{titleCase(key)}</div>
          <div className="min-w-0 text-xs">
            {before && key in before ? (
              <span className="break-words text-muted-foreground line-through">
                {fieldText(before[key])}
              </span>
            ) : null}
            {before && key in before ? <span className="px-1.5 text-muted-foreground">to</span> : null}
            <span className="break-words">{fieldText(after?.[key])}</span>
          </div>
        </div>
      ))}
    </div>
  );
}

/*
  The row holds fourteen columns and the table has room for five. The rest are
  the ones that answer what changed, from where, and whether this row can be
  trusted, so they open underneath rather than living in a file nobody opens.
*/
function AuditDetail({ event }: Readonly<{ event: AuditRow }>) {
  return (
    <div className="border-b bg-muted/30 px-4 py-3">
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
        <div>
          <div className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            What changed
          </div>
          <Changes before={event.before_state} after={event.after_state} />
          {event.detail ? (
            <p className="mt-2 text-xs leading-relaxed text-muted-foreground">{event.detail}</p>
          ) : null}
        </div>
        <div className="space-y-1.5 text-xs">
          <div className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            Where it came from, and where it sits
          </div>
          <KeyValue
            rows={[
              ["Address", event.ip_address ?? "Not recorded"],
              ["Session", event.session_id ?? "Not recorded"],
              ["Entity", event.entity ?? "None"],
              ["Position", `#${event.sequence}`],
              ["Action", actionLabel(event.action)],
              ["Object", `${event.object_type}${event.object_id ? ` ${event.object_id}` : ""}`],
            ]}
          />
          <div>
            <div className="text-muted-foreground">Digest</div>
            <Mono className="block break-all">{event.digest}</Mono>
          </div>
          <div>
            <div className="text-muted-foreground">Follows</div>
            <Mono className="block break-all">{event.previous_digest ?? "Nothing, this is the first row"}</Mono>
          </div>
        </div>
      </div>
    </div>
  );
}

function isoDay(offsetDays: number): string {
  const day = new Date();
  day.setDate(day.getDate() + offsetDays);
  return day.toISOString().slice(0, 10);
}

/*
  The ranges people actually ask for. A date pair answers anything else, and
  All is first and the default so the first question a reader has of a trail,
  is the thing I am looking for in here at all, is answerable before they have
  narrowed anything.
*/
const AUDIT_RANGES = [
  { id: "all", label: "All" },
  { id: "today", label: "Today" },
  { id: "7", label: "Last 7 days" },
  { id: "30", label: "Last 30 days" },
  { id: "custom", label: "Between" },
];

const AUDIT_RESULTS = [
  { id: "all", label: "All" },
  { id: "success", label: "Success" },
  { id: "failure", label: "Failure" },
];

const ACTION_LABELS: Record<string, string> = {
  access_refused: "Access refused",
  approval_attempt_failed: "Approval attempt failed",
  signature_attempt_failed: "Signature attempt failed",
  export_attempt_failed: "Export attempt failed",
  deletion_attempt_failed: "Deletion attempt failed",
};

const actionLabel = (action: string) => ACTION_LABELS[action] ?? action.replaceAll("_", " ");

function Audit() {
  const { has } = useRoles();
  const [search, setSearch] = React.useState("");
  const [opened, setOpened] = React.useState<string | null>(null);
  const [range, setRange] = React.useState("all");
  const [from, setFrom] = React.useState("");
  const [to, setTo] = React.useState("");

  const bounds = React.useMemo(() => {
    if (range === "today") return { from_date: isoDay(0), to_date: isoDay(0) };
    if (range === "7") return { from_date: isoDay(-6), to_date: isoDay(0) };
    if (range === "30") return { from_date: isoDay(-29), to_date: isoDay(0) };
    if (range === "custom") {
      return { from_date: from || undefined, to_date: to || undefined };
    }
    return {};
  }, [range, from, to]);

  const [resultFilter, setResultFilter] = React.useState("all");
  const filter = query({
    q: search.trim() || undefined,
    ...bounds,
    result: resultFilter === "all" ? undefined : resultFilter,
  });
  const events = useApi<AuditRow[]>(`/audit/events${filter}`, [filter]);
  const verify = useApi<{ reconciled: boolean; message: string }>(
    has("admin", "auditor") ? "/audit/verify" : null,
  );
  const rows = React.useMemo(() => events.data ?? [], [events.data]);
  const paged = usePaged(rows);

  /*
    The export carries the same filter as the screen, so what you take away is
    what you were looking at. It also carries the chain columns the table has
    no room for, which is what makes the file checkable rather than a list of
    assertions. Exporting is itself an audited act.
  */
  const save = useAction(async () => {
    const stamp = new Date().toISOString().slice(0, 10);
    await download(`/audit/events.csv${filter}`, `audit-${stamp}.csv`);
  });

  return (
    <div className="space-y-4">
      {verify.data ? (
        <Notice
          tone={verify.data.reconciled ? "good" : "warn"}
          title="The audit trail is append-only and administrators cannot alter it"
        >
          {verify.data.message} Every row carries the digest of the one before it, so a row
          removed or edited breaks the chain from that point on and this check says where.
        </Notice>
      ) : null}

      <FilterBar>
        <Input
          aria-label="Search the audit trail"
          className="h-8 md:max-w-sm md:flex-1"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          placeholder="Search actor, action, object or detail"
        />
        <div className="flex flex-wrap items-center gap-3">
          <FilterSelect label="When" value={range} onChange={setRange} options={AUDIT_RANGES} />
          {range === "custom" ? (
            <>
              <Input
                type="date"
                aria-label="From"
                className="h-8 w-auto"
                value={from}
                onChange={(event) => setFrom(event.target.value)}
              />
              <Input
                type="date"
                aria-label="To"
                className="h-8 w-auto"
                value={to}
                onChange={(event) => setTo(event.target.value)}
              />
            </>
          ) : null}
          <FilterSelect
            label="Result"
            value={resultFilter}
            onChange={setResultFilter}
            options={AUDIT_RESULTS}
          />
          <Button size="sm" className="whitespace-nowrap" disabled={save.busy} loading={save.busy} onClick={() => void save.run()}>
            <Icon name="archive" className="h-4 w-4" />
            {save.busy ? "Preparing" : "Export CSV"}
          </Button>
        </div>
      </FilterBar>

      <Card>
        {save.error ? (
          <CardBody className="border-b">
            <Refusal title="The export was refused" reason={save.error.message} />
          </CardBody>
        ) : null}
        <DataTable minWidth="56.25rem" label="Audit trail">
          <Row cols={AUDIT_COLS} head>
            <div>When</div>
            <div>Actor</div>
            <div>Event</div>
            <div>Result</div>
          </Row>
          <DataState
            loading={events.loading}
            errorMessage={events.error?.message}
            errorTitle="The audit trail is not available to you"
            isEmpty={rows.length === 0}
            emptyTitle="No event matches"
          >
            {paged.pageRows.map((event) => (
              <React.Fragment key={event.id}>
                <Row cols={AUDIT_COLS}>
                  <button
                    type="button"
                    className="whitespace-nowrap text-left text-xs text-muted-foreground underline-offset-2 hover:underline"
                    title="Open the full record"
                    onClick={() => setOpened(opened === event.id ? null : event.id)}
                  >
                    {formatDateTime(event.occurred_at)}
                  </button>
                  <div className="truncate text-sm" title={event.actor_label}>{event.actor_label}</div>
                  <div className="min-w-0">
                    <div className="truncate text-sm" title={event.description || undefined}>
                      {event.description || actionLabel(event.action)}
                    </div>
                    <div className="truncate text-xs text-muted-foreground" title={event.detail ?? undefined}>
                      {event.detail || event.object_type.replaceAll("_", " ")}
                    </div>
                  </div>
                  <div>
                    <Pill tone={event.result === "success" ? "neutral" : "bad"}>
                      {titleCase(event.result)}
                    </Pill>
                  </div>
                </Row>
                {opened === event.id ? <AuditDetail event={event} /> : null}
              </React.Fragment>
            ))}
          </DataState>
        </DataTable>
        <Pager paged={paged} noun="events" />
      </Card>
    </div>
  );
}

/*
  What an agreement names us by, held once per entity instead of typed into
  each document. Two people typing a registered address from memory is two
  versions of it in the archive, and the one that reaches an executed contract
  is whichever was typed last.
*/
const ORGANISATION_FIELDS: { name: keyof OrganisationRow; label: string; hint?: string }[] = [
  { name: "legal_name", label: "Legal name", hint: "Enter the organisation's registered name." },
  { name: "trading_name", label: "Trading name", hint: "Only where it differs from the legal name." },
  { name: "registration_number", label: "Registration number" },
  { name: "tax_identification_number", label: "Tax identification number" },
  { name: "registered_address", label: "Registered address", hint: "Enter the address as it should appear in an agreement." },
  { name: "default_jurisdiction", label: "Governing law", hint: "Used where a template leaves the jurisdiction blank." },
  { name: "contact_email", label: "Contact email" },
  { name: "contact_phone", label: "Contact phone" },
  { name: "website", label: "Website" },
  { name: "signatory_name", label: "Default signatory" },
  { name: "signatory_title", label: "Signatory title" },
];

function OrganisationCard({
  record,
  onSaved,
}: Readonly<{ record: OrganisationRow; onSaved: () => void }>) {
  const { isHeadOfLegal } = useRoles();
  const master = record as OrganisationRow & {
    short_name?: string | null;
    former_names?: string[];
  };
  const initialShortName = master.short_name ?? "";
  const initialFormerNames = (master.former_names ?? []).join("\n");
  const [draft, setDraft] = React.useState<Record<string, string>>({});
  const [shortName, setShortName] = React.useState(initialShortName);
  const [formerText, setFormerText] = React.useState(initialFormerNames);

  const save = useAction(async () => {
    await api(`/organisations/${record.entity_code}`, {
      method: "PATCH",
      body: {
        ...draft,
        short_name: shortName.trim() || null,
        former_names: formerText.split("\n").map((v) => v.trim()).filter(Boolean),
      },
    });
    setDraft({});
    onSaved();
  });

  const [confirmingSave, setConfirmingSave] = React.useState(false);

  const value = (name: keyof OrganisationRow) =>
    draft[name] ?? (record[name] as string | null) ?? "";

  const changed =
    Object.keys(draft).length > 0 ||
    shortName !== initialShortName ||
    formerText !== initialFormerNames;
  const tone = entityTone(record.entity_code);
  const renaming =
    typeof draft.legal_name === "string" &&
    draft.legal_name.trim() !== "" &&
    draft.legal_name.trim() !== record.legal_name;

  return (
    /*
      Titled by the entity code in the organisation's own fixed hue, blue for
      DSN and green for EqualyzAI, rather than in --brand. --brand is whichever
      organisation you are currently in, so it would paint whatever is on
      screen the same colour and say nothing about which record this is.
    */
    <Card className={tone.edge}>
      <CardHeader
        title={
          <span className="flex flex-wrap items-center gap-2.5">
            <span className={cn("rounded-md px-2 py-0.5 font-mono text-sm", tone.chip)}>
              {record.entity_code}
            </span>
            <span>{record.legal_name}</span>
          </span>
        }
        subtitle="These details are used in agreements and official records."
        actions={
          record.incomplete.length ? (
            <Pill tone="warn">{record.incomplete.length} still to fill</Pill>
          ) : (
            <Pill tone="good">Complete</Pill>
          )
        }
      />
      <CardBody className="space-y-4">
        {renaming ? (
          <Notice tone="bad" title={`This renames ${record.entity_code}`}>
            {`${record.legal_name} becomes ${draft.legal_name}. The legal name is what every
            future agreement calls ${record.entity_code}, and it is a different organisation
            from the other card on this page. Check you are editing the one you meant.`}
          </Notice>
        ) : null}
        {record.incomplete.length ? (
          <Notice tone="warn" title="Generation will ask for these on every document">
            {record.incomplete.join(", ")}. A template that names one of them refuses until the
            record answers it, so filling them here is one edit rather than a question every time.
          </Notice>
        ) : null}

        <div className="grid gap-3 sm:grid-cols-2">
          {ORGANISATION_FIELDS.map((field) => (
            <Field key={field.name} label={field.label} hint={field.hint}>
              <Input
                readOnly={!isHeadOfLegal}
                value={value(field.name)}
                onChange={(event) =>
                  setDraft((previous) => ({ ...previous, [field.name]: event.target.value }))
                }
              />
            </Field>
          ))}
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Short name" error={save.error?.fieldErrors?.short_name}>
            <Input
              readOnly={!isHeadOfLegal}
              value={shortName}
              onChange={(event) => setShortName(event.target.value)}
            />
          </Field>
          <Field
            label="Former names"
            hint="One name per line."
            error={save.error?.fieldErrors?.former_names}
          >
            <Textarea
              rows={2}
              readOnly={!isHeadOfLegal}
              value={formerText}
              onChange={(event) => setFormerText(event.target.value)}
            />
          </Field>
        </div>

        <StepUpGate action="Changing an organisation's particulars" state={save} />
        <Confirm
          open={confirmingSave}
          title={`Save ${record.entity_code}'s details?`}
          detail="These details are copied into the agreements the platform generates. The change is audited with both versions."
          confirmLabel="Save the details"
          busy={save.busy}
          onCancel={() => setConfirmingSave(false)}
          onConfirm={() => {
            setConfirmingSave(false);
            void save.run();
          }}
        />
        {save.error ? (
          <Refusal
            title="That change was refused"
            reason={save.error.message}
            reasons={Object.values(save.error.fieldErrors ?? {})}
          />
        ) : null}

        {isHeadOfLegal ? null : (
          <p className="text-xs text-muted-foreground">
            Read only. Only the Head of Legal changes an organisation&apos;s details.
          </p>
        )}
        {isHeadOfLegal ? (
        <Actions>
          <Button
            variant="primary"
            disabled={!changed || save.busy}
            title={changed ? undefined : "Change a field to save."}
            onClick={() => setConfirmingSave(true)}
          >
            {save.busy ? "Saving" : "Save organisation details"}
          </Button>
          {changed ? (
            <Button
              variant="destructive"
              onClick={() => {
                setDraft({});
                setShortName(initialShortName);
                setFormerText(initialFormerNames);
              }}
            >
              Discard changes
            </Button>
          ) : null}
        </Actions>
        ) : null}

        {isHeadOfLegal ? <OrganisationSignatories entityCode={record.entity_code} /> : null}
      </CardBody>
    </Card>
  );
}

function OrganisationSignatories({ entityCode }: Readonly<{ entityCode: string }>) {
  const { has } = useRoles();
  const signatories = useApi<OrganisationSignatoryRow[]>(
    `/organisations/${entityCode}/signatories`,
    [entityCode],
  );
  const [editingId, setEditingId] = React.useState<string | null>(null);
  const [adding, setAdding] = React.useState(false);
  const [form, setForm] = React.useState({ name: "", title: "", email: "", limit: "" });

  const body = () => ({
    name: form.name.trim(),
    title: form.title.trim(),
    email: form.email.trim() || null,
    authority_limit_ngn: form.limit.trim() === "" ? null : Number(form.limit),
  });

  const save = useAction(async () => {
    if (editingId) {
      await api(`/organisations/signatories/${editingId}`, { method: "PATCH", body: body() });
    } else {
      await api(`/organisations/${entityCode}/signatories`, { method: "POST", body: body() });
    }
    setEditingId(null);
    setAdding(false);
    setForm({ name: "", title: "", email: "", limit: "" });
    signatories.reload();
  });

  const deactivate = useAction(async (id: string) => {
    await api(`/organisations/signatories/${id}`, { method: "DELETE" });
    signatories.reload();
  });

  if (!has("head_of_legal")) return null;
  const rows = signatories.data ?? [];
  const showForm = adding || editingId !== null;
  const errorFor = (name: string) => save.error?.fieldErrors?.[name] ?? null;

  return (
    <div className="space-y-3 border-t pt-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-sm font-medium">Signatories</div>
        <Button
          size="sm"
          onClick={() => {
            setEditingId(null);
            setAdding(true);
            setForm({ name: "", title: "", email: "", limit: "" });
          }}
        >
          Add a signatory
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">
        The first active signatory is copied into agreements as the default signatory.
      </p>
      <StepUpGate action="Changing an organisation signatory" state={save} />
      <StepUpGate action="Deactivating an organisation signatory" state={deactivate} />
      {save.error ? <Refusal title="That signatory was not saved" reason={save.error.message} /> : null}
      {deactivate.error ? (
        <Refusal title="That signatory was not deactivated" reason={deactivate.error.message} />
      ) : null}
      <DataState
        loading={signatories.loading}
        errorMessage={signatories.error?.message}
        errorTitle="Signatories are not available to you"
        isEmpty={rows.length === 0}
        emptyTitle="No signatories recorded for this entity"
      >
        <ul className="space-y-2">
          {rows.map((row) => (
            <li key={row.id} className="flex flex-wrap items-center gap-2 rounded-md border p-2 text-sm">
              <span className="font-medium">{row.name}</span>
              <span className="text-muted-foreground">{row.title}</span>
              {row.email ? <span className="text-muted-foreground">{row.email}</span> : null}
              {row.authority_limit_ngn !== null ? (
                <span className="text-muted-foreground">{`Limit NGN ${row.authority_limit_ngn}`}</span>
              ) : null}
              <Pill tone={row.active ? "good" : "neutral"}>{row.active ? "Active" : "Inactive"}</Pill>
              <span className="ml-auto flex gap-1">
                <Button
                  size="sm"
                  onClick={() => {
                    setAdding(false);
                    setEditingId(row.id);
                    setForm({
                      name: row.name,
                      title: row.title,
                      email: row.email ?? "",
                      limit: row.authority_limit_ngn !== null ? String(row.authority_limit_ngn) : "",
                    });
                  }}
                >
                  Edit
                </Button>
                {row.active ? (
                  <Button size="sm" variant="destructive" loading={deactivate.busy} onClick={() => void deactivate.run(row.id)}>
                    Deactivate
                  </Button>
                ) : null}
              </span>
            </li>
          ))}
        </ul>
      </DataState>
      {showForm ? (
        <div className="space-y-3 rounded-md border p-3">
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Name" required error={errorFor("name")}>
              <Input value={form.name} onChange={(event) => setForm((p) => ({ ...p, name: event.target.value }))} />
            </Field>
            <Field label="Title" required error={errorFor("title")}>
              <Input value={form.title} onChange={(event) => setForm((p) => ({ ...p, title: event.target.value }))} />
            </Field>
            <Field label="Email" error={errorFor("email")}>
              <Input value={form.email} onChange={(event) => setForm((p) => ({ ...p, email: event.target.value }))} />
            </Field>
            <Field label="Authority limit (NGN)" hint="Leave empty for no limit." error={errorFor("authority_limit_ngn")}>
              <Input inputMode="decimal" value={form.limit} onChange={(event) => setForm((p) => ({ ...p, limit: event.target.value }))} />
            </Field>
          </div>
          <div className="flex gap-2">
            <Button variant="primary" disabled={save.busy} onClick={() => void save.run()}>
              {editingId ? "Save signatory" : "Add signatory"}
            </Button>
            <Button
              onClick={() => {
                setAdding(false);
                setEditingId(null);
              }}
            >
              Cancel
            </Button>
          </div>
        </div>
      ) : null}
    </div>
  );
}

/*
  One organisation, the one you are working in. Both were shown side by side,
  which is the only screen in the workspace that did, and two near-identical
  names in two identical cards is how the wrong record came to be renamed. The
  entity switch reaches the other, exactly as it does everywhere else.
*/
function Organisations() {
  const { entity } = useSession();
  const record = useApi<OrganisationRow>("/organisations", [entity]);
  const other = entity === "DSN" ? "EqualyzAI" : "Data Science Nigeria";

  return (
    <div className="space-y-4">
      <DataState
        loading={record.loading}
        errorMessage={record.error?.message}
        isEmpty={!record.data}
        emptyTitle="No organisation is configured for this entity"
      >
        {record.data ? (
          <OrganisationCard record={record.data} onSaved={record.reload} />
        ) : null}
      </DataState>
      <p className="text-xs text-muted-foreground">
        {`Switch organisation to see ${other}'s details.`}
      </p>
    </div>
  );
}

function QualitySamples() {
  const samples = useApi<QualitySampleRow[]>("/quality-sample");
  const [reviewing, setReviewing] = React.useState<QualitySampleRow | null>(null);
  const [outcome, setOutcome] = React.useState("sound");
  const [notes, setNotes] = React.useState("");

  const review = useAction(async (id: string) => {
    await api(`/quality-sample/${id}/review${query({ outcome, notes })}`, { method: "POST" });
    samples.reload();
    setReviewing(null);
    setNotes("");
  });

  const [periodFilter, setPeriodFilter] = React.useState("all");
  const [outcomeFilter, setOutcomeFilter] = React.useState("all");
  const allSamples = React.useMemo(() => samples.data ?? [], [samples.data]);
  const rows = React.useMemo(
    () =>
      allSamples.filter(
        (row) =>
          (periodFilter === "all" || row.period === periodFilter) &&
          (outcomeFilter === "all" || (row.outcome ?? "unread") === outcomeFilter),
      ),
    [allSamples, periodFilter, outcomeFilter],
  );
  const paged = usePaged(rows);
  const outstanding = allSamples.filter((row) => !row.reviewed).length;

  return (
    <div className="space-y-4">
      {outstanding ? (
        <Notice tone="warn" title={`${outstanding} sampled documents are unread`}>
          An automation that nobody checks is an automation nobody can defend. Each of these was
          issued without review, and the sample is how that stays justifiable.
        </Notice>
      ) : (
        <Notice tone="good" title="Monthly quality review">
          Review documents selected for quality checks.
        </Notice>
      )}

      {review.error ? (
        <Refusal title="That review was refused" reason={review.error.message} reasons={review.error.reasons} />
      ) : null}

      <FilterBar>
        <div className="text-sm text-muted-foreground">{`${rows.length} of ${allSamples.length} documents`}</div>
        <div className="flex flex-wrap items-center gap-3">
          <FilterSelect
            label="Period"
            value={periodFilter}
            onChange={setPeriodFilter}
            options={[ALL_OPTION, ...[...new Set(allSamples.map((row) => row.period))].sort().reverse().map((id) => ({ id, label: id }))]}
          />
          <FilterSelect
            label="Outcome"
            value={outcomeFilter}
            onChange={setOutcomeFilter}
            options={optionsFrom(allSamples.map((row) => row.outcome ?? "unread"))}
          />
        </div>
      </FilterBar>

      <Card>
        <CardHeader title="Documents selected for review" subtitle="Documents issued by tier 1 automation" />
        <DataTable minWidth="56.25rem" label="Quality sample">
          <Row cols={SAMPLE_COLS} head>
            <div>Period</div>
            <div>Reference</div>
            <div>Why it was pulled</div>
            <div>Outcome</div>
            <div>Action</div>
          </Row>
          <DataState
            loading={samples.loading}
            errorMessage={samples.error?.message}
            isEmpty={rows.length === 0}
            emptyTitle={allSamples.length ? "No document matches these filters" : "No documents have been selected for this period."}
          >
            {paged.pageRows.map((row) => (
              <Row key={row.id} cols={SAMPLE_COLS}>
                <div className="whitespace-nowrap text-sm">{row.period}</div>
                <Mono className="block truncate whitespace-nowrap" title={row.object_reference}>{row.object_reference}</Mono>
                <div className="min-w-0 truncate text-sm text-muted-foreground" title={row.reason}>{row.reason}</div>
                <div>
                  {row.outcome ? (
                    <Pill tone={row.outcome === "sound" ? "good" : "warn"}>
                      {titleCase(row.outcome)}
                    </Pill>
                  ) : (
                    <Pill tone="neutral">Unread</Pill>
                  )}
                </div>
                <div>
                  {row.reviewed ? (
                    <span className="block truncate text-xs text-muted-foreground" title={row.notes ?? undefined}>{row.notes ?? "Read"}</span>
                  ) : (
                    <Button size="sm" className="whitespace-nowrap" onClick={() => setReviewing(row)}>
                      Review
                    </Button>
                  )}
                </div>
              </Row>
            ))}
          </DataState>
        </DataTable>
        <Pager paged={paged} noun="documents" />
      </Card>

      <Modal
        open={reviewing !== null}
        title={reviewing ? `Review ${reviewing.object_reference}` : ""}
        subtitle="Sound, a minor issue, or a material issue. A material issue is a reason to reconsider the tier 1 rule itself."
        width="sm"
        onClose={() => setReviewing(null)}
        footer={
          <>
            <Button onClick={() => setReviewing(null)}>Cancel</Button>
            <Button variant="primary" disabled={review.busy} loading={review.busy} onClick={() => void review.run(reviewing!.id)}>
              Record the review
            </Button>
          </>
        }
      >
        <Field label="Outcome" required>
          <Select value={outcome} onChange={(event) => setOutcome(event.target.value)}>
            {SAMPLE_OUTCOMES.map((value) => (
              <option key={value} value={value}>
                {titleCase(value)}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Notes">
          <Textarea value={notes} onChange={(event) => setNotes(event.target.value)} />
        </Field>
      </Modal>
    </div>
  );
}

export default function Administration() {
  const { has } = useRoles();
  const admin = has("admin");
  const headOfLegal = has("head_of_legal");
  const auditor = has("auditor");
  const counsel = has("counsel");
  const management = has("management");
  const runsPlatform = admin || headOfLegal;

  const tabs = [
    ...(runsPlatform || auditor || counsel ? [{ id: "retention", label: "Retention and holds" }] : []),
    ...(runsPlatform || auditor || counsel || management
      ? [{ id: "boundary", label: "Export and deletion" }]
      : []),
    ...(runsPlatform ? [{ id: "connectors", label: "Connectors" }] : []),
    ...(runsPlatform || counsel ? [{ id: "people", label: "People" }] : []),
    ...(runsPlatform ? [{ id: "organisation", label: "Organisation" }] : []),
    ...(runsPlatform || auditor || counsel ? [{ id: "security", label: "Your security" }] : []),
    ...(headOfLegal || counsel || auditor ? [{ id: "quality", label: "Quality sample" }] : []),
    ...(runsPlatform ? [{ id: "cleanup", label: "Test data" }] : []),
    ...(headOfLegal ? [{ id: "retired", label: "Retired library" }] : []),
    ...(headOfLegal ? [{ id: "emergency", label: "Emergency access" }] : []),
    ...(headOfLegal || auditor ? [{ id: "engagements", label: "Audit engagements" }] : []),
    ...(runsPlatform || auditor ? [{ id: "audit", label: "Audit" }] : []),
  ];
  const [chosen, setTab] = React.useState<string | null>(null);
  const tab = chosen && tabs.some((one) => one.id === chosen) ? chosen : (tabs[0]?.id ?? "");

  return (
    <div className="space-y-6">
      <PageTitle
        title="Administration"
        subtitle={
          tabs.length === 1 && tab === "boundary"
            ? "Approve or refuse export and deletion requests."
            : "Manage people, organisation details, integrations, retention and audit records."
        }
      />

      {tabs.length === 0 ? (
        <Refusal
          title="Administration is not available to you"
          reason="Your roles do not include any part of this page."
        />
      ) : (
        <Tabs tabs={tabs} active={tab} onChange={setTab} />
      )}

      {tab === "retention" ? <Retention /> : null}
      {tab === "boundary" ? <Boundary /> : null}
      {tab === "connectors" ? <Connectors /> : null}
      {tab === "people" ? <People /> : null}
      {tab === "organisation" ? <Organisations /> : null}
      {tab === "security" ? <MfaEnrolment /> : null}
      {tab === "quality" ? <QualitySamples /> : null}
      {tab === "cleanup" ? <TestDataCleanup /> : null}
      {tab === "retired" ? <RetiredLibrary /> : null}
      {tab === "emergency" ? <EmergencyAccessSection /> : null}
      {tab === "engagements" ? <AuditEngagements /> : null}
      {tab === "audit" ? <Audit /> : null}
    </div>
  );
}

type CleanupPreview = {
  matters: {
    number: string;
    title: string;
    record_class: string;
    documents: number;
    contracts: number;
  }[];
  blocked: { number: string; reason: string }[];
  storage_objects: number;
};

const CLEANUP_CLASSES = ["test", "demo", "training"];

function TestDataCleanup() {
  const [classes, setClasses] = React.useState<string[]>(["test"]);
  const [days, setDays] = React.useState("0");
  const [preview, setPreview] = React.useState<CleanupPreview | null>(null);
  const [reason, setReason] = React.useState("");
  const [errors, setErrors] = React.useState<Record<string, string>>({});

  const toggle = (value: string) => {
    setClasses((current) =>
      current.includes(value) ? current.filter((item) => item !== value) : [...current, value],
    );
    setPreview(null);
  };

  const look = useAction(async () => {
    const result = await api<CleanupPreview>("/admin/cleanup/preview", {
      method: "POST",
      body: { record_classes: classes, older_than_days: Number(days) },
    });
    setPreview(result);
  });

  const run = useAction(async () => {
    const problems: Record<string, string> = {};
    if (!preview) problems.preview = "Preview the records first.";
    if (reason.trim().length < 10 || reason.trim().length > 2000) {
      problems.reason = "Give a reason between 10 and 2000 characters.";
    }
    setErrors(problems);
    if (Object.keys(problems).length > 0 || !preview) return;
    await api("/admin/cleanup/run", {
      method: "POST",
      body: {
        record_classes: classes,
        older_than_days: Number(days),
        confirm_count: preview.matters.length,
        reason,
      },
    });
    setPreview(null);
    setReason("");
    look.run();
  });

  return (
    <Card>
      <CardHeader
        title="Clean up test data"
        subtitle="Archives matters that are not live records. Anything a live record still uses is blocked and kept."
      />
      <CardBody className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Record types" hint="Only matters in these classes are considered.">
            <div className="flex flex-wrap gap-3 pt-1">
              {CLEANUP_CLASSES.map((value) => (
                <label key={value} className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={classes.includes(value)}
                    onChange={() => toggle(value)}
                  />
                  <span className="capitalize">{value}</span>
                </label>
              ))}
            </div>
          </Field>
          <Field label="Older than (days)" hint="0 means every record in the chosen classes.">
            <Input
              type="number"
              min={0}
              max={3650}
              value={days}
              onChange={(event) => {
                setDays(event.target.value);
                setPreview(null);
              }}
            />
          </Field>
        </div>

        <Actions>
          <Button
            disabled={classes.length === 0 || look.busy}
            onClick={() => void look.run()}
          >
            {look.busy ? "Checking" : "Preview"}
          </Button>
        </Actions>
        {errors.preview ? <p className="text-xs text-destructive">{errors.preview}</p> : null}
        {look.error ? (
          <Refusal title="That preview was refused" reason={look.error.message} />
        ) : null}

        {preview ? (
          <div className="space-y-3">
            <Notice tone={preview.matters.length > 0 ? "warn" : "neutral"}>
              {preview.matters.length} matters can be archived,{" "}
              {preview.blocked.length} are blocked, and {preview.storage_objects} stored files
              belong to them.
            </Notice>
            {preview.matters.length > 0 ? (
              <ul className="space-y-1 text-sm">
                {preview.matters.map((row) => (
                  <li key={row.number} className="flex flex-wrap items-center gap-2">
                    <Mono>{row.number}</Mono>
                    <span>{row.title}</span>
                    <Pill tone="warn">{row.record_class}</Pill>
                    <span className="text-xs text-muted-foreground">
                      {row.documents} documents, {row.contracts} agreements
                    </span>
                  </li>
                ))}
              </ul>
            ) : null}
            {preview.blocked.length > 0 ? (
              <div className="space-y-1">
                <p className="text-sm font-medium">Blocked and kept</p>
                <ul className="space-y-1 text-sm">
                  {preview.blocked.map((row) => (
                    <li key={row.number}>
                      <Mono>{row.number}</Mono>{" "}
                      <span className="text-muted-foreground">{row.reason}</span>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}

            <Field
              label="Why this cleanup runs"
              required
              hint="Ten characters or more. Kept in the audit trail."
              error={errors.reason}
            >
              <Textarea value={reason} onChange={(event) => setReason(event.target.value)} />
            </Field>
            <StepUpGate action="Cleaning up test data" state={run} />
            <Actions>
              <Button
                variant="destructive"
                disabled={preview.matters.length === 0 || run.busy}
                onClick={() => void run.run()}
              >
                {run.busy
                  ? "Cleaning up"
                  : `Delete these ${preview.matters.length} matters`}
              </Button>
            </Actions>
            {run.error ? (
              <Refusal
                title="That cleanup was refused"
                reason={run.error.message}
                reasons={run.error.reasons}
              />
            ) : null}
          </div>
        ) : null}
      </CardBody>
    </Card>
  );
}
