"use client";

import * as React from "react";

import {
  Button,
  Card,
  CardBody,
  CardHeader,
  Confirm,
  DataState,
  Field,
  Input,
  Notice,
  Pill,
  Refusal,
  Select,
} from "@/components/ui";
import { LoadLatest } from "@/components/app/load-latest";
import { api } from "@/lib/api";
import {
  ADDRESS_LIMIT,
  identityProblems,
  NAME_LIMIT,
  REGISTRATION_LIMIT,
} from "@/lib/counterparty";
import { useAction, useApi } from "@/lib/hooks";
import { titleCase } from "@/lib/utils";

type Duplicate = {
  id: string;
  reference: string;
  legal_name: string;
  similarity: number;
  matched_on: string;
};

type Linked = {
  id: string;
  reference: string;
  legal_name: string;
  registration_number: string | null;
  registered_address: string | null;
};

type Match = {
  linked: Linked | null;
  requester_picked: boolean;
  typed_name: string | null;
  suggested_registration: string | null;
  suggested_address: string | null;
  suggested_type: string;
  matches: Duplicate[];
  editable: boolean;
};

type CreateResult = { created: Linked | null; duplicates: Duplicate[] };

const TYPES = ["company", "individual", "government", "ngo", "academic"];

export function CounterpartyMatch({
  requestId,
  revision,
  onLinked,
  onLoadLatest,
}: Readonly<{
  requestId: string;
  revision?: number;
  onLinked?: () => void;
  onLoadLatest?: () => void;
}>) {
  const match = useApi<Match>(`/triage/${requestId}/counterparty`, [requestId]);
  const [creating, setCreating] = React.useState(false);
  const [name, setName] = React.useState("");
  const [registration, setRegistration] = React.useState("");
  const [address, setAddress] = React.useState("");
  const [type, setType] = React.useState("company");
  const [problems, setProblems] = React.useState<Record<string, string>>({});
  const [duplicates, setDuplicates] = React.useState<Duplicate[]>([]);
  const [confirming, setConfirming] = React.useState(false);

  const link = useAction(async (counterpartyId: string) => {
    await api(`/triage/${requestId}/counterparty`, {
      method: "POST",
      body: { counterparty_id: counterpartyId, revision },
    });
    setCreating(false);
    setDuplicates([]);
    match.reload();
    onLinked?.();
  });

  const create = useAction(async (despite: boolean) => {
    const result = await api<CreateResult>("/counterparties", {
      method: "POST",
      body: {
        legal_name: name,
        counterparty_type: type,
        registration_number: registration || undefined,
        registered_address: address || undefined,
        confirm_despite_duplicates: despite,
      },
    });
    setConfirming(false);
    if (result.created) {
      await link.run(result.created.id);
      return;
    }
    setDuplicates(result.duplicates);
  });

  function startCreate(data: Match) {
    setName(data.typed_name ?? "");
    setRegistration(data.suggested_registration ?? "");
    setAddress(data.suggested_address ?? "");
    setType(
      TYPES.includes(data.suggested_type) ? data.suggested_type : "company",
    );
    setProblems({});
    setDuplicates([]);
    setCreating(true);
  }

  function submitCreate() {
    const found = identityProblems({
      legal_name: name,
      registration_number: registration,
      registered_address: address,
    });
    setProblems(found);
    if (Object.keys(found).length === 0) void create.run(false);
  }

  const data = match.data;
  const serverErrors = create.error?.fieldErrors ?? {};
  const fieldError = (key: string) =>
    problems[key] ?? serverErrors[key] ?? null;

  return (
    <Card data-testid="counterparty-match">
      <CardHeader
        title="Counterparty"
        subtitle="Drafting is refused until the matter names a counterparty from the register."
      />
      <CardBody className="space-y-3">
        <DataState
          loading={match.loading && !match.data}
          errorMessage={match.error?.message}
          isEmpty={false}
        >
          {data ? (
            <>
              {data.linked ? (
                <div className="flex flex-wrap items-center gap-2 text-sm">
                  <Pill tone="good">Linked</Pill>
                  <span className="font-medium">{data.linked.legal_name}</span>
                  <span className="text-muted-foreground">
                    {data.linked.reference}
                  </span>
                  {data.requester_picked ? (
                    <span className="text-xs text-muted-foreground">
                      Picked by the requester from the register.
                    </span>
                  ) : null}
                </div>
              ) : (
                <Notice tone="warn" title="Not linked to the register">
                  {data.typed_name
                    ? `The requester typed "${data.typed_name}". Link a likely match or create the record.`
                    : "The requester did not name a counterparty. Create or link one before drafting."}
                </Notice>
              )}

              {!data.linked && data.matches.length ? (
                <ul
                  className="space-y-2"
                  data-testid="counterparty-likely-matches"
                >
                  {data.matches.map((row) => (
                    <li
                      key={row.id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-md border p-2 text-sm"
                    >
                      <span>
                        <span className="font-medium">{row.legal_name}</span>{" "}
                        <span className="text-muted-foreground">
                          {row.reference}, {Math.round(row.similarity * 100)}%
                          alike on {row.matched_on.replace("_", " ")}
                        </span>
                      </span>
                      {data.editable ? (
                        <Button
                          size="sm"
                          loading={link.busy}
                          onClick={() => void link.run(row.id)}
                        >
                          Link this record
                        </Button>
                      ) : null}
                    </li>
                  ))}
                </ul>
              ) : null}

              {!data.linked && data.typed_name && data.matches.length === 0 ? (
                <p className="text-sm text-muted-foreground">
                  No register record looks like this name.
                </p>
              ) : null}

              {data.editable && !creating ? (
                <Button size="sm" onClick={() => startCreate(data)}>
                  {data.linked
                    ? "Create a different record"
                    : "Create a register record"}
                </Button>
              ) : null}

              {creating ? (
                <div className="space-y-3 rounded-md border p-3">
                  <div className="grid gap-3 sm:grid-cols-2">
                    <Field
                      label="Legal name"
                      required
                      error={fieldError("legal_name")}
                    >
                      <Input
                        value={name}
                        maxLength={NAME_LIMIT + 1}
                        aria-invalid={Boolean(fieldError("legal_name"))}
                        onChange={(event) => setName(event.target.value)}
                      />
                    </Field>
                    <Field label="Type" error={fieldError("counterparty_type")}>
                      <Select
                        value={type}
                        onChange={(event) => setType(event.target.value)}
                      >
                        {TYPES.map((value) => (
                          <option key={value} value={value}>
                            {titleCase(value)}
                          </option>
                        ))}
                      </Select>
                    </Field>
                    <Field
                      label="Registration number"
                      error={fieldError("registration_number")}
                    >
                      <Input
                        value={registration}
                        maxLength={REGISTRATION_LIMIT + 1}
                        onChange={(event) =>
                          setRegistration(event.target.value)
                        }
                      />
                    </Field>
                    <Field
                      label="Registered address"
                      error={fieldError("registered_address")}
                    >
                      <Input
                        value={address}
                        maxLength={ADDRESS_LIMIT + 1}
                        onChange={(event) => setAddress(event.target.value)}
                      />
                    </Field>
                  </div>
                  {duplicates.length ? (
                    <Notice
                      tone="warn"
                      title={`${duplicates.length} existing ${duplicates.length === 1 ? "record looks" : "records look"} like this one`}
                    >
                      <ul
                        className="mt-1 space-y-1"
                        data-testid="counterparty-duplicates"
                      >
                        {duplicates.map((row) => (
                          <li
                            key={row.id}
                            className="flex flex-wrap items-center gap-2"
                          >
                            <span>
                              {row.legal_name}, {row.reference},{" "}
                              {Math.round(row.similarity * 100)}% alike
                            </span>
                            <Button
                              size="sm"
                              onClick={() => void link.run(row.id)}
                            >
                              Link this instead
                            </Button>
                          </li>
                        ))}
                      </ul>
                    </Notice>
                  ) : null}
                  {create.error && !Object.keys(serverErrors).length ? (
                    <Refusal
                      title="The record was not created"
                      reason={create.error.message}
                    />
                  ) : null}
                  <div className="flex flex-wrap items-center gap-2">
                    <Button onClick={() => setCreating(false)}>Cancel</Button>
                    {duplicates.length ? (
                      <Button
                        variant="destructive"
                        onClick={() => setConfirming(true)}
                      >
                        Create despite duplicates
                      </Button>
                    ) : (
                      <Button
                        variant="primary"
                        loading={create.busy || link.busy}
                        onClick={submitCreate}
                      >
                        Create and link
                      </Button>
                    )}
                  </div>
                </div>
              ) : null}

              {link.error ? (
                <Refusal
                  title="The counterparty was not linked"
                  reason={link.error.message}
                />
              ) : null}
              <LoadLatest error={link.error} onLoad={onLoadLatest} />

              <Confirm
                open={confirming}
                title="Create a separate register record?"
                destructive
                confirmLabel="Create despite duplicates"
                busy={create.busy}
                detail={`The register already holds ${duplicates.map((row) => row.legal_name).join(", ")}. Create "${name.trim()}" only if it is a separate legal entity. Duplicate records split a party's history.`}
                onCancel={() => setConfirming(false)}
                onConfirm={() => void create.run(true)}
              />
            </>
          ) : null}
        </DataState>
      </CardBody>
    </Card>
  );
}
