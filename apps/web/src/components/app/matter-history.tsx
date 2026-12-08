"use client";

import * as React from "react";

import { Icon } from "@/components/app/icons";
import { Button, Chips, DataState, Mono, Pill } from "@/components/ui";
import { api } from "@/lib/api";
import type { AuditHistoryItem, AuditHistoryPage } from "@/lib/types-audit";
import { ROLE_LABELS } from "@/lib/utils";

const FILTERS = [
  { id: "all", label: "All" },
  { id: "approvals", label: "Approvals" },
  { id: "documents", label: "Documents" },
  { id: "access", label: "Access" },
  { id: "status", label: "Status" },
];

function lagosTime(value: string | null): string {
  if (!value) return "Not recorded";
  return new Date(value).toLocaleString("en-GB", {
    timeZone: "Africa/Lagos",
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function ResultBadge({ result }: Readonly<{ result: string }>) {
  if (result === "failure") {
    return (
      <Pill tone="bad">
        <Icon name="stop" className="mr-1 h-3 w-3" />
        Failed
      </Pill>
    );
  }
  return (
    <Pill tone="good">
      <Icon name="check" className="mr-1 h-3 w-3" />
      Succeeded
    </Pill>
  );
}

function HistoryRow({ item }: Readonly<{ item: AuditHistoryItem }>) {
  const [open, setOpen] = React.useState(false);
  const role = item.actor_role ? (ROLE_LABELS[item.actor_role] ?? item.actor_role) : null;
  return (
    <li className="border-b px-4 py-3 last:border-b-0">
      <div className="flex flex-wrap items-start gap-2">
        <p className="min-w-0 flex-1 text-sm leading-relaxed">
          {item.description || "An event was recorded."}
        </p>
        <ResultBadge result={item.result} />
      </div>
      <p className="mt-1 text-xs text-muted-foreground">
        {item.actor_label}
        {role ? `, ${role}` : ""} · {lagosTime(item.occurred_at)}
        {item.related_version ? ` · ${item.related_version}` : ""}
      </p>
      {item.reason ? (
        <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
          Reason: {item.reason}
        </p>
      ) : null}
      {item.technical ? (
        <div className="mt-2">
          <Button size="sm" variant="ghost" onClick={() => setOpen(!open)}>
            {open ? "Hide technical details" : "Technical details"}
          </Button>
          {open ? (
            <dl className="mt-2 space-y-1 text-xs">
              <div className="flex gap-2">
                <dt className="w-28 shrink-0 text-muted-foreground">Action</dt>
                <dd>{item.technical.action}</dd>
              </div>
              <div className="flex gap-2">
                <dt className="w-28 shrink-0 text-muted-foreground">Object</dt>
                <dd>
                  {item.technical.object_type}
                  {item.technical.object_id ? ` ${item.technical.object_id}` : ""}
                </dd>
              </div>
              <div className="flex gap-2">
                <dt className="w-28 shrink-0 text-muted-foreground">Digest</dt>
                <dd>
                  <Mono className="break-all">{item.technical.digest}</Mono>
                </dd>
              </div>
            </dl>
          ) : null}
        </div>
      ) : null}
    </li>
  );
}

export function MatterHistory({ matterId }: Readonly<{ matterId: string }>) {
  const [kind, setKind] = React.useState("all");
  const [items, setItems] = React.useState<AuditHistoryItem[]>([]);
  const [nextBefore, setNextBefore] = React.useState<number | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [loadingOlder, setLoadingOlder] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  const load = React.useCallback(
    async (nextKind: string, before: number | null, append: boolean) => {
      if (append) {
        setLoadingOlder(true);
      } else {
        setLoading(true);
      }
      setError(null);
      try {
        const query = `/matters/${matterId}/history?kind=${nextKind}&limit=100${
          before !== null ? `&before=${before}` : ""
        }`;
        const page = await api<AuditHistoryPage>(query);
        setItems((current) => (append ? [...current, ...page.items] : page.items));
        setNextBefore(page.next_before);
      } catch (caught) {
        setError(caught instanceof Error ? caught.message : "The history could not be read.");
      } finally {
        setLoading(false);
        setLoadingOlder(false);
      }
    },
    [matterId],
  );

  React.useEffect(() => {
    void load(kind, null, false);
  }, [kind, load]);

  return (
    <section aria-label="Matter history" className="space-y-3">
      <Chips
        label="History filter"
        options={FILTERS}
        active={kind}
        onChange={(id) => setKind(id)}
      />
      <DataState
        loading={loading}
        errorMessage={error ?? undefined}
        errorTitle="The history is not available to you"
        isEmpty={items.length === 0}
        emptyTitle="No history matches"
      >
        <ol>
          {items.map((item) => (
            <HistoryRow key={item.id} item={item} />
          ))}
        </ol>
      </DataState>
      {nextBefore !== null ? (
        <Button
          disabled={loadingOlder}
          loading={loadingOlder}
          onClick={() => void load(kind, nextBefore, true)}
        >
          {loadingOlder ? "Loading older events" : "Load older"}
        </Button>
      ) : null}
      {nextBefore !== null ? (
        <span className="ml-2 text-xs text-muted-foreground">
          Older events are not loaded yet.
        </span>
      ) : null}
    </section>
  );
}
