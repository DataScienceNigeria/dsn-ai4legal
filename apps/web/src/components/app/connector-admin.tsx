"use client";

import * as React from "react";

import { useRoles } from "@/components/app/session";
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
import type { ConnectorHealth, ConnectorMasterRow } from "@/lib/types-master";
import { formatDate, formatDateTime, titleCase } from "@/lib/utils";

const CONNECTOR_COLS = "minmax(0,1.7fr) minmax(0,1.2fr) 9rem 5.5rem 8.75rem 9.5rem 6rem 10.5rem";
const EGRESS_COLS = "10.5rem 10rem minmax(0,1fr) 8.125rem 7.5rem";

const CONNECTOR_STATES = [
  { id: "all", label: "All" },
  { id: "active", label: "Active" },
  { id: "revoked", label: "Revoked" },
];

type EgressRow = {
  id: string;
  occurred_at: string;
  connector_code: string;
  purpose: string;
  record_reference: string | null;
  data_class: string;
  result: string;
  detail: string | null;
};

function linesToList(text: string): string[] {
  return text.split("\n").map((v) => v.trim()).filter(Boolean);
}

export function ConnectorsSection() {
  const { has } = useRoles();
  const connectors = useApi<ConnectorMasterRow[]>("/connectors");
  const health = useApi<ConnectorHealth>(has("admin") ? "/connectors/health" : null);
  const [chosen, setChosen] = React.useState("");
  const egress = useApi<EgressRow[]>(
    `/connectors/egress${chosen ? `?connector=${encodeURIComponent(chosen)}` : ""}`,
    [chosen],
  );
  const [editing, setEditing] = React.useState<ConnectorMasterRow | null>(null);
  const [draft, setDraft] = React.useState<Record<string, string>>({});
  const [scopesText, setScopesText] = React.useState("");
  const [subText, setSubText] = React.useState("");
  const [revoking, setRevoking] = React.useState<ConnectorMasterRow | null>(null);
  const [reason, setReason] = React.useState("");

  const [stateFilter, setStateFilter] = React.useState("all");
  const [resultFilter, setResultFilter] = React.useState("all");
  const allRows = React.useMemo(() => connectors.data ?? [], [connectors.data]);
  const rows = React.useMemo(
    () =>
      allRows.filter(
        (row) => stateFilter === "all" || (stateFilter === "active") === row.active,
      ),
    [allRows, stateFilter],
  );
  const allSent = React.useMemo(() => egress.data ?? [], [egress.data]);
  const sent = React.useMemo(
    () => allSent.filter((row) => resultFilter === "all" || row.result === resultFilter),
    [allSent, resultFilter],
  );
  const registerPage = usePaged(rows);
  const sentPage = usePaged(sent);
  const canEdit = has("admin");
  const canRevoke = has("admin", "head_of_legal");

  const save = useAction(async () => {
    if (!editing) return;
    const body: Record<string, unknown> = {
      purpose: draft.purpose ?? editing.purpose,
      provider: (draft.provider ?? editing.provider ?? "") || null,
      data_scope: (draft.data_scope ?? editing.data_scope ?? "") || null,
      retention: (draft.retention ?? editing.retention ?? "") || null,
      scopes: linesToList(scopesText),
      sub_processors: linesToList(subText),
      environment: draft.environment ?? editing.environment,
    };
    if (draft.review_date) body.review_date = new Date(draft.review_date).toISOString();
    if (draft.owner_id) body.owner_id = draft.owner_id;
    await api(`/connectors/${editing.code}`, { method: "PATCH", body });
    setEditing(null);
    connectors.reload();
    health.reload();
  });

  const revoke = useAction(async () => {
    if (!revoking) return;
    await api(`/connectors/${revoking.code}/revoke`, {
      method: "POST",
      body: { reason: reason.trim() },
    });
    setRevoking(null);
    setReason("");
    connectors.reload();
  });

  const restore = useAction(async (row: ConnectorMasterRow) => {
    await api(`/connectors/${row.code}/restore`, {
      method: "POST",
      body: { reason: "Connector reviewed and restored from the register." },
    });
    connectors.reload();
  });

  function startEdit(row: ConnectorMasterRow) {
    setEditing(row);
    setDraft({
      purpose: row.purpose,
      provider: row.provider ?? "",
      data_scope: row.data_scope ?? "",
      retention: row.retention ?? "",
      environment: row.environment,
      review_date: row.review_date ? row.review_date.slice(0, 10) : "",
      owner_id: row.owner_id ?? "",
    });
    setScopesText((row.scopes ?? []).join("\n"));
    setSubText((row.sub_processors ?? []).join("\n"));
  }

  const fieldError = (name: string) => save.error?.fieldErrors?.[name] ?? null;
  const healthProblems = health.data?.problems ?? [];

  return (
    <div className="space-y-4">
      <Notice tone="info" title="Connected services">
        Review approved connections and the data each connection may access or send.
      </Notice>

      <StepUpGate action="Changing a connector" state={save} />
      <StepUpGate action="Revoking a connector" state={revoke} />
      <StepUpGate action="Restoring a connector" state={restore} />
      {save.error ? <Refusal title="That connector was not saved" reason={save.error.message} /> : null}
      {revoke.error ? <Refusal title="That connector was not revoked" reason={revoke.error.message} /> : null}
      {restore.error ? <Refusal title="That connector was not restored" reason={restore.error.message} /> : null}

      <Card>
        <CardHeader
          title="Production readiness"
          subtitle={
            health.data
              ? `Environment: ${health.data.environment}. Problems that would apply in production.`
              : "Checking production settings."
          }
        />
        <CardBody>
          {health.loading ? (
            <p className="text-sm text-muted-foreground">Checking.</p>
          ) : healthProblems.length ? (
            <ul className="list-disc space-y-1 pl-5 text-sm">
              {healthProblems.map((problem) => (
                <li key={problem}>{problem}</li>
              ))}
            </ul>
          ) : (
            <p className="text-sm">No problems found.</p>
          )}
        </CardBody>
      </Card>

      <FilterBar>
        <div className="text-sm text-muted-foreground">{`${rows.length} of ${allRows.length} connectors`}</div>
        <FilterSelect label="Status" value={stateFilter} onChange={setStateFilter} options={CONNECTOR_STATES} />
      </FilterBar>

      <Card>
        <CardHeader title="Connection register" />
        <DataTable minWidth="80rem" label="Connection register">
          <Row cols={CONNECTOR_COLS} head>
            <div>Connector</div>
            <div>Scope and data</div>
            <div>Data classes</div>
            <div>Calls</div>
            <div>Owner</div>
            <div>Review</div>
            <div>Status</div>
            <div>Actions</div>
          </Row>
          <DataState
            loading={connectors.loading}
            errorMessage={connectors.error?.message}
            errorTitle="Connectors are not available to you"
            isEmpty={rows.length === 0}
            emptyTitle={allRows.length ? "No connector matches this filter" : "No connector is registered"}
          >
            {registerPage.pageRows.map((row) => (
              <Row key={row.code} cols={CONNECTOR_COLS}>
                <div className="min-w-0">
                  <div className="flex h-6 min-w-0 items-center gap-2">
                    <span className="truncate text-sm font-medium" title={row.name}>{row.name}</span>
                    {row.provider ? (
                      <span className="flex min-w-0 max-w-[55%] shrink-[4]" title={row.provider}>
                        <Pill tone="neutral" className="min-w-0 max-w-full">
                          <span className="truncate">{row.provider}</span>
                        </Pill>
                      </span>
                    ) : null}
                  </div>
                  <div className="truncate text-xs text-muted-foreground" title={`${row.code}: ${row.purpose}`}>
                    <span className="font-mono">{row.code}</span>
                    {` ${row.purpose}`}
                  </div>
                </div>
                <ScopeCell row={row} />
                <DataClasses values={row.permitted_data_classes ?? []} />
                <button
                  type="button"
                  className="whitespace-nowrap text-left text-xs tabular-nums underline-offset-2 hover:underline"
                  title="Show this connector's activity"
                  onClick={() => setChosen(chosen === row.code ? "" : row.code)}
                >
                  {`${row.calls} calls`}
                </button>
                <div className="truncate text-sm" title={row.owner ?? undefined}>
                  {row.owner ?? <span className="text-muted-foreground">Unowned</span>}
                </div>
                <div>
                  {row.review_date ? (
                    row.review_overdue ? (
                      <Pill tone="bad">Review overdue</Pill>
                    ) : (
                      <Pill tone="neutral">{formatDate(row.review_date)}</Pill>
                    )
                  ) : (
                    <span className="whitespace-nowrap text-xs text-muted-foreground">Never reviewed</span>
                  )}
                </div>
                <div>
                  {row.active ? (
                    <Pill tone="good">Active</Pill>
                  ) : (
                    <span title={row.revoked_at ? `Revoked on ${formatDate(row.revoked_at)}` : undefined}>
                      <Pill tone="bad">Revoked</Pill>
                    </span>
                  )}
                </div>
                <div className="flex flex-nowrap gap-1 whitespace-nowrap">
                  {canEdit ? (
                    <Button size="sm" onClick={() => startEdit(row)}>Edit</Button>
                  ) : null}
                  {canRevoke && row.active ? (
                    <Button size="sm" variant="destructive" onClick={() => { setRevoking(row); setReason(""); }}>
                      Revoke
                    </Button>
                  ) : null}
                  {canEdit && !row.active ? (
                    <Button size="sm" onClick={() => void restore.run(row)}>Restore</Button>
                  ) : null}
                </div>
              </Row>
            ))}
          </DataState>
        </DataTable>
        <Pager paged={registerPage} noun="connectors" />
      </Card>

      <FilterBar>
        <div className="text-sm text-muted-foreground">{`${sent.length} of ${allSent.length} calls`}</div>
        <div className="flex flex-wrap items-center gap-3">
          <FilterSelect
            label="Connector"
            value={chosen || "all"}
            onChange={(value) => setChosen(value === "all" ? "" : value)}
            options={[{ id: "all", label: "All" }, ...allRows.map((row) => ({ id: row.code, label: row.name }))]}
          />
          <FilterSelect
            label="Result"
            value={resultFilter}
            onChange={setResultFilter}
            options={[
              { id: "all", label: "All" },
              ...[...new Set(allSent.map((row) => row.result))].sort().map((id) => ({ id, label: titleCase(id) })),
            ]}
          />
        </div>
      </FilterBar>

      <Card>
        <CardHeader title="Recent connection activity" />
        <DataTable minWidth="56rem" label="Connection activity">
          <Row cols={EGRESS_COLS} head>
            <div>When</div>
            <div>Connector</div>
            <div>Purpose</div>
            <div>Class</div>
            <div>Result</div>
          </Row>
          <DataState
            loading={egress.loading}
            errorMessage={egress.error?.message}
            errorTitle="The egress log is not available to you"
            isEmpty={sent.length === 0}
            emptyTitle={allSent.length ? "No call matches this filter" : "Nothing has travelled this route"}
            emptyDetail="Every outbound call writes a line here as it is made."
          >
            {sentPage.pageRows.map((row) => (
              <Row key={row.id} cols={EGRESS_COLS}>
                <div className="whitespace-nowrap text-xs text-muted-foreground">{formatDateTime(row.occurred_at)}</div>
                <div className="truncate font-mono text-xs" title={row.connector_code}>{row.connector_code}</div>
                <div className="min-w-0">
                  <div className="truncate text-sm" title={row.purpose}>{row.purpose}</div>
                  <div
                    className="truncate text-xs text-muted-foreground"
                    title={[row.record_reference, row.detail].filter(Boolean).join(": ") || undefined}
                  >
                    {[row.record_reference, row.detail].filter(Boolean).join(": ") || "No record reference"}
                  </div>
                </div>
                <div className="truncate text-sm">{titleCase(row.data_class)}</div>
                <div>
                  <Pill tone={row.result === "success" ? "good" : "bad"}>{titleCase(row.result)}</Pill>
                </div>
              </Row>
            ))}
          </DataState>
        </DataTable>
        <Pager paged={sentPage} noun="calls" />
      </Card>

      <Modal
        open={editing !== null}
        title={editing ? `Edit ${editing.name}` : "Edit connector"}
        subtitle="Tokens stay in server settings. This register records the route, its scope and its review date."
        onClose={() => setEditing(null)}
        footer={
          <>
            <Button onClick={() => setEditing(null)}>Cancel</Button>
            <Button variant="primary" disabled={save.busy} onClick={() => void save.run()}>
              Save connector
            </Button>
          </>
        }
      >
        <div className="space-y-3">
          <Field label="Purpose" required error={fieldError("purpose")}>
            <Textarea rows={2} value={draft.purpose ?? ""} onChange={(event) => setDraft((p) => ({ ...p, purpose: event.target.value }))} />
          </Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Provider" error={fieldError("provider")}>
              <Input value={draft.provider ?? ""} onChange={(event) => setDraft((p) => ({ ...p, provider: event.target.value }))} />
            </Field>
            <Field label="Environment" error={fieldError("environment")}>
              <Select value={draft.environment ?? "all"} onChange={(event) => setDraft((p) => ({ ...p, environment: event.target.value }))}>
                <option value="all">All</option>
                <option value="development">Development</option>
                <option value="production">Production</option>
              </Select>
            </Field>
          </div>
          <Field label="Data scope" error={fieldError("data_scope")}>
            <Textarea rows={2} value={draft.data_scope ?? ""} onChange={(event) => setDraft((p) => ({ ...p, data_scope: event.target.value }))} />
          </Field>
          <Field label="Retention" error={fieldError("retention")}>
            <Textarea rows={2} value={draft.retention ?? ""} onChange={(event) => setDraft((p) => ({ ...p, retention: event.target.value }))} />
          </Field>
          <Field label="Scopes" hint="One per line." error={fieldError("scopes")}>
            <Textarea rows={2} value={scopesText} onChange={(event) => setScopesText(event.target.value)} />
          </Field>
          <Field label="Sub-processors" hint="One per line." error={fieldError("sub_processors")}>
            <Textarea rows={2} value={subText} onChange={(event) => setSubText(event.target.value)} />
          </Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Owner user id" error={fieldError("owner_id")}>
              <Input value={draft.owner_id ?? ""} onChange={(event) => setDraft((p) => ({ ...p, owner_id: event.target.value }))} />
            </Field>
            <Field label="Review date">
              <Input type="date" value={draft.review_date ?? ""} onChange={(event) => setDraft((p) => ({ ...p, review_date: event.target.value }))} />
            </Field>
          </div>
        </div>
      </Modal>

      <Modal
        open={revoking !== null}
        title={revoking ? `Revoke ${revoking.name}?` : "Revoke connector"}
        subtitle="The connector is switched off at once. Calls through it are refused."
        onClose={() => setRevoking(null)}
        footer={
          <>
            <Button onClick={() => setRevoking(null)}>Cancel</Button>
            <Button variant="destructive" disabled={reason.trim().length < 10 || revoke.busy} onClick={() => void revoke.run()}>
              Revoke
            </Button>
          </>
        }
      >
        <Field label="Reason" required error={revoke.error?.fieldErrors?.reason}>
          <Textarea rows={3} value={reason} onChange={(event) => setReason(event.target.value)} />
        </Field>
        {reason.trim().length < 10 ? (
          <p className="mt-2 text-xs text-muted-foreground">Give a reason of at least 10 characters.</p>
        ) : null}
      </Modal>
    </div>
  );
}

function DataClasses({ values }: Readonly<{ values: string[] }>) {
  if (!values.length) return <span className="text-xs text-muted-foreground">None</span>;
  const shown = values.includes("restricted") ? "restricted" : values[values.length - 1];
  return (
    <div className="flex min-w-0 flex-nowrap items-center gap-1" title={values.map(titleCase).join(", ")}>
      <Pill tone={shown === "restricted" ? "bad" : "neutral"}>{titleCase(shown)}</Pill>
      {values.length > 1 ? <Pill tone="neutral">{`+${values.length - 1}`}</Pill> : null}
    </div>
  );
}

function ScopeCell({ row }: Readonly<{ row: ConnectorMasterRow }>) {
  const scopes = (row.scopes ?? []).join(", ") || "No scopes recorded";
  const detail = [
    row.data_scope ?? "No data scope recorded",
    row.retention ? `Retention: ${row.retention}` : "No retention recorded",
  ].join(". ");
  return (
    <div className="min-w-0 text-xs">
      <div className="truncate" title={scopes}>{scopes}</div>
      <div className="truncate text-muted-foreground" title={detail}>{detail}</div>
    </div>
  );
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
