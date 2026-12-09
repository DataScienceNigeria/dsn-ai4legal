"use client";

import Link from "next/link";
import * as React from "react";

import {
  RECORD_CLASS_OPTIONS,
  RecordClassBadge,
} from "@/components/app/record-class-badge";
import { useSession } from "@/components/app/session";
import { SlaPill, StatusPill, TierPill } from "@/components/app/status";
import {
  Card,
  CardHeader,
  Chips,
  DataTable,
  Empty,
  FilterBar,
  FilterSelect,
  Notice,
  PageTitle,
  Pagination,
  Row,
  Spinner,
  usePaged,
} from "@/components/ui";
import { useApi, useQueryParams } from "@/lib/hooks";
import type { Matter } from "@/lib/types";
import { titleCase } from "@/lib/utils";

/*
  Execution ends the matter. This list holds work in hand and nothing else.

  It used to hold both at once, so a matter nobody could act on sat at the top
  of the working list indefinitely and the count of open matters counted things
  that were finished. A concluded matter is reached from its agreement in the
  archive, by its number, which is where a reader who wants the history of how
  an agreement was reached is already standing.
*/
const CONCLUDED = new Set([
  "executed",
  "active",
  "amended",
  "expired",
  "terminated",
  "archived",
  "closed_without_matter",
]);

/*
  All comes first and is unfiltered. The id was already "all" and the label said
  "Open", which read as a filter beside three others when it was in fact the
  whole list. Concluded matters are not here at all; they are in the archive and
  open from the matter name.
*/
const FILTERS = [
  { id: "all", label: "All" },
  { id: "mine", label: "Mine" },
  { id: "breach", label: "Past target" },
  { id: "waiting", label: "Waiting on someone" },
];

/*
  The filter is in the query string, so a figure on the delivery dashboard can
  link straight to the matters behind it and the reader can send that link on.
*/
const FILTER_IDS = new Set(FILTERS.map((option) => option.id));

function narrowedTo(ownerName: string | null, tier: string | null): string {
  const parts: string[] = [];
  if (ownerName) parts.push(`${ownerName}'s matters`);
  if (tier) parts.push(titleCase(tier));
  return `Showing only ${parts.join(", ") || "part of the list"}`;
}

export default function Matters() {
  const { entity, me } = useSession();
  const params = useQueryParams();
  const requested = params.get("filter") ?? "all";
  const owner = params.get("owner");
  const ownerName = params.get("owner_name");
  const tier = params.get("tier");
  const [filter, setFilter] = React.useState(
    FILTER_IDS.has(requested) ? requested : "all",
  );
  const [recordClass, setRecordClass] = React.useState("all");
  const { data, loading, error } = useApi<Matter[]>("/matters", [entity]);

  const rows = React.useMemo(() => {
    let all = data ?? [];
    if (owner) all = all.filter((m) => m.responsible_lawyer_id === owner);
    if (tier) all = all.filter((m) => m.risk_tier === tier);
    if (recordClass !== "all")
      all = all.filter((m) => (m.record_class ?? "live") === recordClass);
    const open = all.filter((m) => !CONCLUDED.has(m.status));
    if (filter === "mine")
      return open.filter((m) => m.responsible_lawyer_id === me?.id);
    if (filter === "breach") return open.filter((m) => m.sla?.breached);
    if (filter === "waiting")
      return open.filter((m) => m.blocker || m.sla?.running === false);
    return open;
  }, [data, filter, owner, tier, recordClass, me?.id]);

  /*
    Each chip carries how many it would leave. A filter that turns out to be
    empty is worth knowing before pressing it, not after.
  */
  const chips = React.useMemo(() => {
    let scoped = data ?? [];
    if (owner) scoped = scoped.filter((m) => m.responsible_lawyer_id === owner);
    if (tier) scoped = scoped.filter((m) => m.risk_tier === tier);
    if (recordClass !== "all")
      scoped = scoped.filter((m) => (m.record_class ?? "live") === recordClass);
    const open = scoped.filter((m) => !CONCLUDED.has(m.status));
    const sizes: Record<string, number> = {
      all: open.length,
      mine: open.filter((m) => m.responsible_lawyer_id === me?.id).length,
      breach: open.filter((m) => m.sla?.breached).length,
      waiting: open.filter((m) => m.blocker || m.sla?.running === false).length,
    };
    return FILTERS.map((option) => ({
      ...option,
      count: sizes[option.id] ?? 0,
    }));
  }, [data, owner, tier, recordClass, me?.id]);

  const paged = usePaged(rows);

  return (
    <div className="space-y-6">
      <PageTitle
        title="Matters"
        subtitle="Track legal work, its owner, status and next action."
      />

      {owner || tier ? (
        <Notice tone="info" title={narrowedTo(ownerName, tier)}>
          You arrived from the delivery dashboard.{" "}
          <Link href="/workspace/matters">Show everything</Link>.
        </Notice>
      ) : null}

      <FilterBar>
        <Chips
          options={chips}
          active={filter}
          onChange={setFilter}
          label="Narrow the matters"
        />
        <FilterSelect
          label="Record type"
          value={recordClass}
          onChange={setRecordClass}
          options={[
            { id: "all", label: "All" },
            ...RECORD_CLASS_OPTIONS.map(([id, label]) => ({ id, label })),
          ]}
        />
      </FilterBar>

      <Card>
        <CardHeader
          title={`${rows.length} open matters`}
          subtitle={`Entity ${entity}`}
        />
        <DataTable minWidth="63.75rem" label="Open matters">
          <Row
            cols="10.625rem minmax(0,2fr) minmax(0,0.9fr) 4.375rem 8.75rem minmax(0,0.8fr) 6.875rem"
            head
          >
            <div>Matter</div>
            <div>Title</div>
            <div>Counterparty</div>
            <div>Tier</div>
            <div>Status</div>
            <div>Next action</div>
            <div>Service clock</div>
          </Row>

          {loading ? (
            <Spinner />
          ) : error ? (
            <Empty
              title="Matters are not available to you"
              detail={error.message}
            />
          ) : !rows.length ? (
            <Empty title="Nothing matches this filter" />
          ) : (
            paged.pageRows.map((matter) => (
              <Link
                key={matter.id}
                href={`/workspace/matters/${matter.id}`}
                className="block text-foreground no-underline hover:bg-muted/60"
              >
                <Row cols="10.625rem minmax(0,2fr) minmax(0,0.9fr) 4.375rem 8.75rem minmax(0,0.8fr) 6.875rem">
                  <div className="flex items-center gap-1.5 whitespace-nowrap">
                    <span className="font-mono text-2xs text-muted-foreground">
                      {matter.number}
                    </span>
                    {matter.restricted ? (
                      <span
                        title="Restricted matter"
                        aria-label="Restricted matter"
                      >
                        &#128274;
                      </span>
                    ) : null}
                  </div>
                  <div className="flex min-w-0 items-center gap-2">
                    <span className="truncate">{matter.title}</span>
                    <RecordClassBadge value={matter.record_class} />
                  </div>
                  <div className="truncate text-muted-foreground">
                    {matter.counterparty?.legal_name ?? "Not linked"}
                  </div>
                  <div>
                    <TierPill tier={matter.risk_tier} />
                  </div>
                  <div>
                    <StatusPill status={matter.status} />
                  </div>
                  <div className="truncate text-xs text-muted-foreground">
                    {matter.blocker ?? matter.next_action ?? "None recorded"}
                  </div>
                  <div>
                    <SlaPill sla={matter.sla} />
                  </div>
                </Row>
              </Link>
            ))
          )}
        </DataTable>
        {paged.total > paged.pageSize ? (
          <div className="border-t px-4 py-3 sm:px-5">
            <Pagination
              page={paged.page}
              pageSize={paged.pageSize}
              total={paged.total}
              noun="matters"
              onPage={paged.setPage}
            />
          </div>
        ) : null}
      </Card>
    </div>
  );
}
