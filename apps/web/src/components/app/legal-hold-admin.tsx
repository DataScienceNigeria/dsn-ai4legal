"use client";

import * as React from "react";

import { useRoles, useSession } from "@/components/app/session";
import { StepUpGate } from "@/components/app/step-up";
import {
  Button,
  Card,
  CardBody,
  CardHeader,
  Chips,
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
import type { CounterpartyRow } from "@/lib/types";
import type { DisposalRow, LegalHoldRow } from "@/lib/types-master";
import { formatDate, titleCase } from "@/lib/utils";

const HOLD_COLS = "minmax(0,1.2fr) 6.5rem 10rem minmax(0,1.4fr) 17rem";
const DISPOSAL_COLS = "minmax(0,1.2fr) 6.5rem 8rem 8rem minmax(20rem,1.6fr)";

function typeOptions(values: readonly string[]) {
  return [
    { id: "all", label: "All" },
    ...[...new Set(values)].sort().map((id) => ({ id, label: titleCase(id) })),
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

type SearchHit = { id: string; label: string };

function useReferenceSearch(entity: string) {
  const [query, setQuery] = React.useState("");
  const [objectType, setObjectType] = React.useState("matter");
  const [selected, setSelected] = React.useState<SearchHit | null>(null);
  const [hits, setHits] = React.useState<SearchHit[]>([]);

  const search = useAction(async () => {
    const term = query.trim();
    if (term.length < 2) {
      setHits([]);
      return;
    }
    if (objectType === "matter") {
      const rows = await api<Array<{ id: string; number: string; title: string }>>(
        "/matters?limit=100",
      ).catch(() => []);
      const needle = term.toLowerCase();
      setHits(
        (rows ?? [])
          .filter((r) => `${r.number} ${r.title}`.toLowerCase().includes(needle))
          .slice(0, 5)
          .map((r) => ({ id: r.id, label: `${r.number} ${r.title}` })),
      );
      return;
    }
    if (objectType === "contract") {
      const rows = await api<Array<{ id: string; reference: string }>>(
        `/contracts?q=${encodeURIComponent(term)}`,
      ).catch(() => []);
      setHits((rows ?? []).slice(0, 5).map((r) => ({ id: r.id, label: r.reference })));
      return;
    }
    const rows = await api<CounterpartyRow[]>(
      `/counterparties?search=${encodeURIComponent(term)}`,
    );
    setHits((rows ?? []).slice(0, 5).map((r) => ({ id: r.id, label: `${r.legal_name} ${r.reference}` })));
  });

  void entity;
  return { query, setQuery, objectType, setObjectType, selected, setSelected, hits, setHits, search };
}

export function LegalHoldsSection() {
  const { has } = useRoles();
  const [status, setStatus] = React.useState("all");
  const [reason, setReason] = React.useState("");
  const [releaseReasons, setReleaseReasons] = React.useState<Record<string, string>>({});
  const searchState = useReferenceSearch("active");
  const holds = useApi<LegalHoldRow[]>(`/holds?status=${status}`, [status]);

  const place = useAction(async () => {
    if (!searchState.selected) return;
    await api("/holds", {
      method: "POST",
      body: {
        object_type: searchState.objectType,
        object_id: searchState.selected.id,
        reason: reason.trim(),
      },
    });
    setReason("");
    searchState.setSelected(null);
    holds.reload();
  });

  const release = useAction(async (id: string) => {
    await api(`/holds/${id}/release`, {
      method: "POST",
      body: { reason: (releaseReasons[id] ?? "").trim() },
    });
    holds.reload();
  });

  const [holdType, setHoldType] = React.useState("all");
  const allHolds = React.useMemo(() => holds.data ?? [], [holds.data]);
  const rows = React.useMemo(
    () => allHolds.filter((row) => holdType === "all" || row.object_type === holdType),
    [allHolds, holdType],
  );
  const paged = usePaged(rows);

  if (!has("counsel", "head_of_legal", "auditor")) return null;

  return (
    <div className="space-y-4">
      <Notice tone="info" title="Legal holds">
        A hold on a matter covers its documents, approvals, contracts and audit events. A hold on a
        contract also covers its counterparty hold. Only the Head of Legal places or releases a hold.
      </Notice>
      <StepUpGate action="Releasing a legal hold" state={release} />
      {place.error ? <Refusal title="That hold was refused" reason={place.error.message} /> : null}
      {release.error ? <Refusal title="That release was refused" reason={release.error.message} /> : null}

      {has("head_of_legal") ? (
        <Card>
          <CardHeader title="Place a hold" />
          <CardBody className="space-y-3">
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Record type" required>
                <Select
                  value={searchState.objectType}
                  onChange={(event) => {
                    searchState.setObjectType(event.target.value);
                    searchState.setSelected(null);
                    searchState.setHits([]);
                  }}
                >
                  <option value="matter">Matter</option>
                  <option value="contract">Contract</option>
                  <option value="counterparty">Counterparty</option>
                </Select>
              </Field>
              <Field label="Search" hint="Matter number, contract reference or counterparty name.">
                <div className="flex gap-2">
                  <Input
                    value={searchState.query}
                    onChange={(event) => searchState.setQuery(event.target.value)}
                    placeholder="Type at least 2 characters"
                  />
                  <Button size="sm" loading={searchState.search.busy} onClick={() => void searchState.search.run()}>
                    Search
                  </Button>
                </div>
              </Field>
            </div>
            {searchState.hits.length ? (
              <ul className="space-y-1">
                {searchState.hits.map((hit) => (
                  <li key={hit.id}>
                    <Button
                      size="sm"
                      variant={searchState.selected?.id === hit.id ? "primary" : "ghost"}
                      onClick={() => searchState.setSelected(hit)}
                    >
                      {hit.label}
                    </Button>
                  </li>
                ))}
              </ul>
            ) : null}
            {searchState.selected ? (
              <p className="text-sm">{`Selected: ${searchState.selected.label}`}</p>
            ) : (
              <p className="text-sm text-muted-foreground">Choose a record before placing the hold.</p>
            )}
            <Field label="Reason" required error={place.error?.fieldErrors?.reason}>
              <Textarea rows={2} value={reason} onChange={(event) => setReason(event.target.value)} />
            </Field>
            <Button
              variant="destructive"
              disabled={!searchState.selected || reason.trim().length < 10 || place.busy}
              onClick={() => void place.run()}
            >
              Place the hold
            </Button>
          </CardBody>
        </Card>
      ) : null}

      <FilterBar>
        <Chips
          options={[
            { id: "all", label: "All" },
            { id: "active", label: "Active" },
            { id: "released", label: "Released" },
          ]}
          active={status}
          onChange={setStatus}
          label="Legal hold status"
        />
        <FilterSelect label="Record type" value={holdType} onChange={setHoldType} options={typeOptions(allHolds.map((row) => row.object_type))} />
      </FilterBar>

      <Card>
        <CardHeader title="Legal holds" />
        <DataTable minWidth="62rem" label="Legal holds">
          <Row cols={HOLD_COLS} head>
            <div>Record</div>
            <div>Status</div>
            <div>Placed</div>
            <div>Reason</div>
            <div>Release</div>
          </Row>
          <DataState
            loading={holds.loading}
            errorMessage={holds.error?.message}
            errorTitle="Legal holds are not available to you"
            isEmpty={rows.length === 0}
            emptyTitle="No legal holds match these filters"
          >
            {paged.pageRows.map((row) => {
              const releaseReason = (releaseReasons[row.id] ?? "").trim();
              return (
                <Row key={row.id} cols={HOLD_COLS}>
                  <div className="min-w-0">
                    <div className="truncate text-sm font-medium" title={row.object_reference ?? row.object_id}>
                      {row.object_reference ?? row.object_id}
                    </div>
                    <div className="truncate text-xs text-muted-foreground">{titleCase(row.object_type)}</div>
                  </div>
                  <div>
                    <Pill tone={row.status === "active" ? "bad" : "neutral"}>
                      {titleCase(row.status)}
                    </Pill>
                  </div>
                  <div className="min-w-0 text-sm">
                    <div className="whitespace-nowrap">{formatDate(row.issued_at)}</div>
                    <div className="truncate text-xs text-muted-foreground" title={row.issued_by ?? undefined}>
                      {row.issued_by ?? "Unknown"}
                    </div>
                  </div>
                  <div
                    className="min-w-0 truncate text-sm"
                    title={row.status === "active" ? row.reason : row.release_reason ?? row.reason}
                  >
                    {row.status === "active" ? row.reason : row.release_reason ?? row.reason}
                  </div>
                  <div className="min-w-0">
                    {row.status === "active" && has("head_of_legal") ? (
                      <div className="flex min-w-0 items-center gap-2">
                        <Input
                          className="h-8 min-w-0 flex-1"
                          title="At least 10 characters"
                          value={releaseReasons[row.id] ?? ""}
                          onChange={(event) =>
                            setReleaseReasons((prev) => ({ ...prev, [row.id]: event.target.value }))
                          }
                          placeholder="Release reason"
                          aria-label="Release reason"
                        />
                        <Button
                          size="sm"
                          className="shrink-0 whitespace-nowrap"
                          disabled={releaseReason.length < 10 || release.busy}
                          onClick={() => void release.run(row.id)}
                        >
                          Release
                        </Button>
                      </div>
                    ) : (
                      <span className="whitespace-nowrap text-xs text-muted-foreground">
                        {row.released_at ? `Released ${formatDate(row.released_at)}` : ""}
                      </span>
                    )}
                  </div>
                </Row>
              );
            })}
          </DataState>
        </DataTable>
        <Pager paged={paged} noun="holds" />
      </Card>
    </div>
  );
}

export function DisposalQueueSection() {
  const { has } = useRoles();
  const { me } = useSession();
  const [status, setStatus] = React.useState("all");
  const [reasons, setReasons] = React.useState<Record<string, string>>({});
  const [confirmingDispose, setConfirmingDispose] = React.useState<DisposalRow | null>(null);
  const disposals = useApi<DisposalRow[]>(`/disposals?status=${status}`, [status]);

  const compute = useAction(async () => {
    await api("/disposals/compute", { method: "POST" });
    disposals.reload();
  });
  const decide = useAction(async (id: string, decision: string) => {
    await api(`/disposals/${id}/decision`, {
      method: "POST",
      body: { decision, reason: (reasons[id] ?? "").trim() },
    });
    disposals.reload();
  });
  const dispose = useAction(async (id: string) => {
    await api(`/disposals/${id}/dispose`, { method: "POST" });
    setConfirmingDispose(null);
    disposals.reload();
  });

  const [category, setCategory] = React.useState("all");
  const allDisposals = React.useMemo(() => disposals.data ?? [], [disposals.data]);
  const rows = React.useMemo(
    () => allDisposals.filter((row) => category === "all" || row.category === category),
    [allDisposals, category],
  );
  const paged = usePaged(rows);

  if (!has("counsel", "head_of_legal", "auditor")) return null;
  const isHead = has("head_of_legal");

  return (
    <div className="space-y-4">
      <Notice tone="info" title="Disposal queue">
        Items are proposed by retention dates. Legal approves each one. No database record is deleted.
        Stored files are deleted only when the disposal file switch is on.
      </Notice>
      <FilterBar>
        <Chips
          options={[
            { id: "all", label: "All" },
            { id: "proposed", label: "Proposed" },
            { id: "approved", label: "Approved" },
            { id: "rejected", label: "Rejected" },
            { id: "disposed", label: "Disposed" },
          ]}
          active={status}
          onChange={setStatus}
          label="Disposal status"
        />
        <div className="flex flex-wrap items-center gap-3">
          <FilterSelect label="Category" value={category} onChange={setCategory} options={typeOptions(allDisposals.map((row) => row.category))} />
          {isHead ? (
            <Button
              size="sm"
              variant="primary"
              className="whitespace-nowrap"
              title="Adds proposed items that are due."
              loading={compute.busy}
              onClick={() => void compute.run()}
            >
              Compute from retention dates
            </Button>
          ) : null}
        </div>
      </FilterBar>
      <StepUpGate action="Deciding a disposal" state={decide} />
      <StepUpGate action="Disposing of a record" state={dispose} />
      {compute.error ? <Refusal title="That computation was refused" reason={compute.error.message} /> : null}
      {decide.error ? <Refusal title="That decision was refused" reason={decide.error.message} /> : null}
      {dispose.error ? <Refusal title="That disposal was refused" reason={dispose.error.message} /> : null}

      <Modal
        open={confirmingDispose !== null}
        title="Dispose of this record?"
        subtitle="The item is marked disposed. No database record is deleted."
        onClose={() => setConfirmingDispose(null)}
        footer={
          <>
            <Button onClick={() => setConfirmingDispose(null)}>Cancel</Button>
            <Button
              variant="destructive"
              disabled={dispose.busy}
              onClick={() => confirmingDispose && void dispose.run(confirmingDispose.id)}
            >
              Mark disposed
            </Button>
          </>
        }
      >
        <p className="text-sm">
          {confirmingDispose
            ? `${confirmingDispose.object_reference ?? confirmingDispose.object_id}. Stored files will be deleted only if the disposal file switch is on. Check the server setting before confirming.`
            : ""}
        </p>
      </Modal>

      <Card>
        <CardHeader title="Disposal queue" />
        <DataTable minWidth="68rem" label="Disposal queue">
          <Row cols={DISPOSAL_COLS} head>
            <div>Record</div>
            <div>Status</div>
            <div>Disposal due</div>
            <div>Category</div>
            <div>Decision</div>
          </Row>
          <DataState
            loading={disposals.loading}
            errorMessage={disposals.error?.message}
            errorTitle="The disposal queue is not available to you"
            isEmpty={rows.length === 0}
            emptyTitle="No disposal items match these filters"
          >
            {paged.pageRows.map((row) => {
              const reason = (reasons[row.id] ?? "").trim();
              const evidenceFiles = Array.isArray(row.evidence?.file_keys)
                ? (row.evidence.file_keys as string[])
                : [];
              return (
                <Row key={row.id} cols={DISPOSAL_COLS}>
                  <div className="min-w-0">
                    <div className="truncate text-sm font-medium" title={row.object_reference ?? row.object_id}>
                      {row.object_reference ?? row.object_id}
                    </div>
                    <div className="truncate text-xs text-muted-foreground">{titleCase(row.object_type)}</div>
                  </div>
                  <div>
                    <Pill tone={row.status === "disposed" ? "good" : row.status === "proposed" ? "warn" : "neutral"}>
                      {titleCase(row.status)}
                    </Pill>
                  </div>
                  <div className="whitespace-nowrap text-sm">{row.disposal_due ? formatDate(row.disposal_due) : "Not set"}</div>
                  <div className="truncate text-sm">{titleCase(row.category)}</div>
                  <div className="flex min-w-0 items-center gap-2">
                    {row.status === "proposed" && isHead ? (
                      <>
                        <Input
                          className="h-8 min-w-0 flex-1"
                          title="Give a reason of at least 10 characters."
                          value={reasons[row.id] ?? ""}
                          onChange={(event) =>
                            setReasons((prev) => ({ ...prev, [row.id]: event.target.value }))
                          }
                          placeholder="Decision reason"
                          aria-label="Decision reason"
                        />
                        <div className="flex shrink-0 gap-1 whitespace-nowrap">
                          <Button size="sm" variant="primary" disabled={reason.length < 10 || decide.busy} onClick={() => void decide.run(row.id, "approved")}>
                            Approve
                          </Button>
                          <Button size="sm" variant="destructive" disabled={reason.length < 10 || decide.busy} onClick={() => void decide.run(row.id, "rejected")}>
                            Reject
                          </Button>
                        </div>
                      </>
                    ) : row.status === "approved" && isHead && row.decided_by_id !== me?.id ? (
                      <Button size="sm" variant="destructive" onClick={() => setConfirmingDispose(row)}>
                        Dispose
                      </Button>
                    ) : row.status === "approved" && isHead ? (
                      <DecisionNote text="You approved this, so another Head of Legal or a member of Management carries it out." />
                    ) : (
                      <DecisionNote
                        text={
                          row.decision_reason ??
                          (row.evidence
                            ? `Files deleted: ${String(row.evidence.files_deleted ?? "no")}. ${evidenceFiles.length} file(s).`
                            : "No decision recorded")
                        }
                      />
                    )}
                  </div>
                </Row>
              );
            })}
          </DataState>
        </DataTable>
        <Pager paged={paged} noun="items" />
      </Card>
    </div>
  );
}

function DecisionNote({ text }: Readonly<{ text: string }>) {
  return (
    <span className="min-w-0 truncate text-xs text-muted-foreground" title={text}>
      {text}
    </span>
  );
}
