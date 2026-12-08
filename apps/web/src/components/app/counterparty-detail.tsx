"use client";

import * as React from "react";

import { useRoles } from "@/components/app/session";
import {
  Button,
  Card,
  CardBody,
  CardHeader,
  DataState,
  Field,
  Input,
  Pill,
  Refusal,
  Textarea,
} from "@/components/ui";
import { api } from "@/lib/api";
import { useAction, useApi } from "@/lib/hooks";
import type {
  CounterpartyMasterFields,
  CounterpartySignatory,
  CounterpartyVersion,
  RelationshipSummary,
} from "@/lib/types-master";
import type { CounterpartyRow } from "@/lib/types";
import { formatDate, titleCase } from "@/lib/utils";

type Party = CounterpartyRow & CounterpartyMasterFields;

function VerificationBadge({ row }: Readonly<{ row: Party }>) {
  if (row.verification_status === "verified") {
    return (
      <Pill tone="good">
        {`Verified on ${formatDate(row.verified_on ?? "")} from ${row.verified_source ?? "recorded source"}`}
      </Pill>
    );
  }
  if (row.verification_status === "expired") {
    return <Pill tone="warn">Verification expired</Pill>;
  }
  return <Pill tone="neutral">Not verified</Pill>;
}

function VerifyForm({ row, onDone }: Readonly<{ row: Party; onDone: () => void }>) {
  const [source, setSource] = React.useState("");
  const [verifiedOn, setVerifiedOn] = React.useState("");
  const verify = useAction(async () => {
    await api(`/counterparties/${row.id}/verify`, {
      method: "POST",
      body: { source: source.trim(), verified_on: verifiedOn },
    });
    setSource("");
    setVerifiedOn("");
    onDone();
  });
  const today = new Date().toISOString().slice(0, 10);
  const errorFor = (name: string) =>
    verify.error?.fieldErrors?.[name] ?? null;
  return (
    <div className="space-y-2 rounded-md border p-3">
      <div className="text-sm font-medium">Verify this counterparty</div>
      <div className="grid gap-2 sm:grid-cols-2">
        <Field label="Source" required error={errorFor("source")}>
          <Input
            value={source}
            onChange={(event) => setSource(event.target.value)}
            placeholder="CAC search or certificate of incorporation"
          />
        </Field>
        <Field label="Verified on" required error={errorFor("verified_on")}>
          <Input
            type="date"
            max={today}
            value={verifiedOn}
            onChange={(event) => setVerifiedOn(event.target.value)}
          />
        </Field>
      </div>
      <div className="flex items-center gap-2">
        <Button
          size="sm"
          variant="primary"
          disabled={source.trim().length < 2 || !verifiedOn || verify.busy}
          onClick={() => void verify.run()}
        >
          Mark as verified
        </Button>
        {source.trim().length < 2 || !verifiedOn ? (
          <span className="text-xs text-muted-foreground">
            Give a source and a date to verify.
          </span>
        ) : null}
      </div>
      {verify.error ? (
        <Refusal title="That verification was refused" reason={verify.error.message} />
      ) : null}
    </div>
  );
}

function DetailsEdit({ row, onDone }: Readonly<{ row: Party; onDone: () => void }>) {
  const [shortName, setShortName] = React.useState(row.short_name ?? "");
  const [formerText, setFormerText] = React.useState((row.former_names ?? []).join("\n"));
  const [signatories, setSignatories] = React.useState<CounterpartySignatory[]>(
    () => (row.signatories ?? []).map((s) => ({ ...s })),
  );
  const [reason, setReason] = React.useState("");
  const save = useAction(async () => {
    await api(`/counterparties/${row.id}`, {
      method: "PATCH",
      body: {
        short_name: shortName.trim() || null,
        former_names: formerText.split("\n").map((v) => v.trim()).filter(Boolean),
        signatories,
        reason: reason.trim() || undefined,
      },
    });
    onDone();
  });
  const errorFor = (name: string) => save.error?.fieldErrors?.[name] ?? null;
  const setSignatory = (index: number, field: keyof CounterpartySignatory, value: string) =>
    setSignatories((prev) =>
      prev.map((item, i) => (i === index ? { ...item, [field]: value } : item)),
    );
  return (
    <div className="space-y-3">
      <Field label="Short name" error={errorFor("short_name")}>
        <Input value={shortName} onChange={(event) => setShortName(event.target.value)} />
      </Field>
      <Field
        label="Former names"
        hint="One name per line."
        error={errorFor("former_names")}
      >
        <Textarea rows={2} value={formerText} onChange={(event) => setFormerText(event.target.value)} />
      </Field>
      <div className="space-y-2">
        <div className="text-sm font-medium">Signatories</div>
        {errorFor("signatories") ? (
          <p className="text-sm text-destructive">{errorFor("signatories")}</p>
        ) : null}
        {signatories.length === 0 ? (
          <p className="text-sm text-muted-foreground">No signatories recorded.</p>
        ) : null}
        {signatories.map((person, index) => (
          <div key={index} className="grid gap-2 rounded-md border p-2 sm:grid-cols-3">
            <Field label={`Name ${index + 1}`} required>
              <Input value={person.name} onChange={(event) => setSignatory(index, "name", event.target.value)} />
            </Field>
            <Field label="Title" required>
              <Input value={person.title} onChange={(event) => setSignatory(index, "title", event.target.value)} />
            </Field>
            <Field label="Email">
              <Input value={person.email ?? ""} onChange={(event) => setSignatory(index, "email", event.target.value)} />
            </Field>
            <div>
              <Button
                size="sm"
                variant="destructive"
                onClick={() => setSignatories((prev) => prev.filter((_, i) => i !== index))}
              >
                Remove
              </Button>
            </div>
          </div>
        ))}
        <Button
          size="sm"
          disabled={signatories.length >= 10}
          onClick={() =>
            setSignatories((prev) => [...prev, { name: "", title: "", email: null }])
          }
        >
          Add a signatory
        </Button>
        {signatories.length >= 10 ? (
          <span className="ml-2 text-xs text-muted-foreground">Up to 10 signatories.</span>
        ) : null}
      </div>
      <Field label="Reason for this change" error={errorFor("reason")}>
        <Textarea rows={2} value={reason} onChange={(event) => setReason(event.target.value)} />
      </Field>
      {save.error ? (
        <Refusal title="Those changes were refused" reason={save.error.message} />
      ) : null}
      <Button variant="primary" disabled={save.busy} onClick={() => void save.run()}>
        Save details
      </Button>
    </div>
  );
}

function VersionList({ id }: Readonly<{ id: string }>) {
  const versions = useApi<CounterpartyVersion[]>(`/counterparties/${id}/versions`, [id]);
  const [open, setOpen] = React.useState<string | null>(null);
  return (
    <DataState
      loading={versions.loading}
      errorMessage={versions.error?.message}
      errorTitle="Version history is not available to you"
      isEmpty={(versions.data ?? []).length === 0}
      emptyTitle="No earlier version has been recorded"
    >
      <ul className="space-y-2">
        {(versions.data ?? []).map((row) => (
          <li key={row.id} className="rounded-md border p-2 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium">{`Version ${row.version}`}</span>
              <span className="text-muted-foreground">
                {formatDate(row.created_at)} by {row.changed_by ?? "a Legal user"}
              </span>
            </div>
            {row.reason ? <p className="mt-1 text-muted-foreground">{row.reason}</p> : null}
            <Button size="sm" variant="ghost" onClick={() => setOpen(open === row.id ? null : row.id)}>
              {open === row.id ? "Hide what changed" : "Show what changed"}
            </Button>
            {open === row.id ? (
              <dl className="mt-2 grid gap-1 text-xs sm:grid-cols-[10rem_minmax(0,1fr)]">
                {Object.entries(row.snapshot).map(([key, value]) => (
                  <React.Fragment key={key}>
                    <dt className="font-medium">{titleCase(key)}</dt>
                    <dd className="break-words text-muted-foreground">
                      {value === null || value === undefined || value === ""
                        ? "Not recorded"
                        : typeof value === "object"
                          ? JSON.stringify(value)
                          : String(value)}
                    </dd>
                  </React.Fragment>
                ))}
              </dl>
            ) : null}
          </li>
        ))}
      </ul>
    </DataState>
  );
}

function RelationshipCard({ id }: Readonly<{ id: string }>) {
  const summary = useApi<RelationshipSummary>(`/counterparties/${id}/relationship`, [id]);
  const data = summary.data;
  return (
    <DataState
      loading={summary.loading}
      errorMessage={summary.error?.message}
      errorTitle="The relationship summary is not available to you"
      isEmpty={!data}
    >
      {data ? (
        <div className="space-y-2 text-sm">
          <div>
            <span className="font-medium">Matters by status: </span>
            {Object.keys(data.matters_by_status).length
              ? Object.entries(data.matters_by_status)
                  .map(([status, count]) => `${titleCase(status)} ${count}`)
                  .join(", ")
              : "None"}
          </div>
          <div>
            <span className="font-medium">Contracts: </span>
            {`${data.contracts.active} active, ${data.contracts.expired} expired, ${data.contracts.terminated} terminated`}
          </div>
          <div>
            <span className="font-medium">Active contract value: </span>
            {data.active_contract_value_by_currency
              ? Object.entries(data.active_contract_value_by_currency)
                  .map(([currency, amount]) => `${currency} ${amount}`)
                  .join(", ")
              : "No contract values recorded"}
          </div>
          <div className="text-muted-foreground">
            {data.first_executed_at
              ? `First executed ${formatDate(data.first_executed_at)}, latest executed ${formatDate(data.latest_executed_at ?? "")}.`
              : "No executed contracts in this entity."}
          </div>
        </div>
      ) : null}
    </DataState>
  );
}

export function CounterpartyDetail({
  row,
  onChanged,
}: Readonly<{ row: CounterpartyRow; onChanged: () => void }>) {
  const { has } = useRoles();
  const party = row as Party;
  const isLegal = has("counsel", "head_of_legal");
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card>
        <CardHeader title="Details and verification" />
        <CardBody className="space-y-4">
          <div className="flex flex-wrap items-center gap-2">
            <VerificationBadge row={party} />
            {party.short_name ? (
              <span className="text-sm text-muted-foreground">{`Short name: ${party.short_name}`}</span>
            ) : null}
          </div>
          {isLegal ? <DetailsEdit row={party} onDone={onChanged} /> : null}
          {isLegal ? <VerifyForm row={party} onDone={onChanged} /> : null}
        </CardBody>
      </Card>
      <div className="space-y-4">
        <Card>
          <CardHeader title="Relationship in this entity" />
          <CardBody>
            <RelationshipCard id={row.id} />
          </CardBody>
        </Card>
        {isLegal ? (
          <Card>
            <CardHeader title="Version history" />
            <CardBody>
              <VersionList id={row.id} />
            </CardBody>
          </Card>
        ) : null}
      </div>
    </div>
  );
}
