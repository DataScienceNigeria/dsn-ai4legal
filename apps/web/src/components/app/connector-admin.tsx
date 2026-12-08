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
  Field,
  Input,
  Modal,
  Notice,
  Pill,
  Refusal,
  Row,
  Select,
  Textarea,
} from "@/components/ui";
import { api } from "@/lib/api";
import { useAction, useApi } from "@/lib/hooks";
import type { ConnectorHealth, ConnectorMasterRow } from "@/lib/types-master";
import { formatDate, formatDateTime, titleCase } from "@/lib/utils";

const CONNECTOR_COLS = "minmax(0,1.5fr) 10rem 8.75rem 10rem 8.75rem 10rem";
const EGRESS_COLS = "11.25rem 10rem minmax(0,1fr) 8.125rem 7.5rem";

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
  const health = useApi<ConnectorHealth>("/connectors/health");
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

  const rows = connectors.data ?? [];
  const sent = egress.data ?? [];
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

      <Card>
        <CardHeader title="Connection register" />
        <div role="table" className="table-scroll">
          <div className="min-w-[72rem]">
            <Row cols={CONNECTOR_COLS} head>
              <div>Connector</div>
              <div>Scope and data</div>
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
              emptyTitle="No connector is registered"
            >
              {rows.map((row) => (
                <Row key={row.code} cols={CONNECTOR_COLS}>
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-medium">{row.name}</span>
                      <span className="text-xs text-muted-foreground">{row.code}</span>
                      {row.provider ? <Pill tone="neutral">{row.provider}</Pill> : null}
                    </div>
                    <div className="truncate text-xs text-muted-foreground">{row.purpose}</div>
                    <div className="mt-1 flex flex-wrap gap-1">
                      {(row.permitted_data_classes ?? []).map((value) => (
                        <Pill key={value} tone={value === "restricted" ? "bad" : "neutral"}>
                          {titleCase(value)}
                        </Pill>
                      ))}
                      <button
                        type="button"
                        className="text-xs tabular-nums underline-offset-2 hover:underline"
                        onClick={() => setChosen(chosen === row.code ? "" : row.code)}
                      >
                        {`${row.calls} calls`}
                      </button>
                    </div>
                  </div>
                  <div className="min-w-0 text-xs">
                    <div className="truncate">{(row.scopes ?? []).join(", ") || "No scopes recorded"}</div>
                    <div className="truncate text-muted-foreground">{row.data_scope ?? "No data scope recorded"}</div>
                    <div className="truncate text-muted-foreground">
                      {row.retention ? `Retention: ${row.retention}` : "No retention recorded"}
                    </div>
                  </div>
                  <div className="truncate text-sm">
                    {row.owner ?? <span className="text-muted-foreground">Unowned</span>}
                  </div>
                  <div>
                    {row.review_date ? (
                      row.review_overdue ? (
                        <Pill tone="bad">Review overdue</Pill>
                      ) : (
                        <Pill tone="neutral">{formatDateTime(row.review_date)}</Pill>
                      )
                    ) : (
                      <span className="text-xs text-muted-foreground">Never reviewed</span>
                    )}
                  </div>
                  <div>
                    {row.active ? (
                      <Pill tone="good">Active</Pill>
                    ) : (
                      <span className="text-xs">
                        {row.revoked_at ? `Revoked on ${formatDate(row.revoked_at)}` : "Revoked"}
                      </span>
                    )}
                  </div>
                  <div className="flex flex-wrap gap-1">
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
          </div>
        </div>
      </Card>

      <Card>
        <CardHeader
          title="Recent connection activity"
          actions={
            <Select value={chosen} onChange={(event) => setChosen(event.target.value)}>
              <option value="">All connectors</option>
              {rows.map((row) => (
                <option key={row.code} value={row.code}>
                  {row.name}
                </option>
              ))}
            </Select>
          }
        />
        <div role="table" className="table-scroll">
          <div className="min-w-[56rem]">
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
              emptyTitle="Nothing has travelled this route"
              emptyDetail="Every outbound call writes a line here as it is made."
            >
              {sent.map((row) => (
                <Row key={row.id} cols={EGRESS_COLS}>
                  <div className="text-xs text-muted-foreground">{formatDateTime(row.occurred_at)}</div>
                  <div className="text-sm">{row.connector_code}</div>
                  <div className="min-w-0">
                    <div className="truncate text-sm">{row.purpose}</div>
                    {row.record_reference ? (
                      <div className="truncate text-xs text-muted-foreground">{row.record_reference}</div>
                    ) : null}
                    {row.detail ? (
                      <div className="truncate text-xs text-muted-foreground">{row.detail}</div>
                    ) : null}
                  </div>
                  <div className="text-sm">{titleCase(row.data_class)}</div>
                  <div>
                    <Pill tone={row.result === "success" ? "good" : "bad"}>{titleCase(row.result)}</Pill>
                  </div>
                </Row>
              ))}
            </DataState>
          </div>
        </div>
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
