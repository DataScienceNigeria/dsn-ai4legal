"use client";

import * as React from "react";

import { useRoles } from "@/components/app/session";
import { Button, Card, CardHeader, DataState, DataTable, FilterBar, FilterSelect, Notice, Pagination, Pill, Refusal, Row, usePaged } from "@/components/ui";
import { api } from "@/lib/api";
import { useAction, useApi } from "@/lib/hooks";
import { formatDateTime, titleCase } from "@/lib/utils";

type RetiredRow = {
  kind: "clause" | "template" | "playbook";
  id: string;
  label: string;
  retired_at: string;
  retired_by: string | null;
  reason: string | null;
};

const KINDS = [
  { id: "all", label: "All" },
  { id: "clause", label: "Clauses" },
  { id: "template", label: "Templates" },
  { id: "playbook", label: "Playbooks" },
];

const COLS = "7rem minmax(0,1.3fr) minmax(0,1.2fr) 12rem 6rem";

export function RetiredLibrary() {
  const { has } = useRoles();
  const allowed = has("head_of_legal", "admin");
  const canRestore = has("head_of_legal");
  const rows = useApi<RetiredRow[]>(allowed ? "/library/retired" : null);
  const [kind, setKind] = React.useState("all");
  const [notice, setNotice] = React.useState<string | null>(null);

  const restore = useAction(async (row: RetiredRow) => {
    const result = await api<{ message: string }>(`/library/${row.kind}/${row.id}/restore`, { method: "POST" });
    setNotice(result.message);
    rows.reload();
    return result;
  });

  const listed = (rows.data ?? []).filter((row) => kind === "all" || row.kind === kind);
  const paged = usePaged(listed);

  if (!allowed) {
    return <Refusal title="Retired library items" reason="Only the Head of Legal or an administrator can see and restore these." />;
  }


  return (
    <div className="space-y-4">
      {notice ? (
        <Notice tone="good" title="Restored">
          {notice}
        </Notice>
      ) : null}
      {restore.error ? <Refusal title="That restore was refused" reason={restore.error.message} /> : null}
      <FilterBar>
        <div className="text-sm text-muted-foreground">{`${listed.length} of ${rows.data?.length ?? 0} items`}</div>
        <FilterSelect label="Type" value={kind} onChange={setKind} options={KINDS} />
      </FilterBar>
      <Card>
        <CardHeader
          title="Retired library items"
          subtitle="Clauses, templates and playbooks deleted from the library. Past agreements still trace to them, and every delete and restore is in the audit trail."
        />
        <DataState
          loading={rows.loading}
          errorMessage={rows.error?.message}
          errorTitle="The retired items could not be loaded"
          isEmpty={!listed.length}
          emptyTitle={kind === "all" ? "Nothing has been retired" : `No retired ${KINDS.find((k) => k.id === kind)?.label.toLowerCase()}`}
        >
          <DataTable minWidth="50rem" label="Retired library items">
            <Row cols={COLS} head>
              <div>Type</div>
              <div>Item</div>
              <div>Reason</div>
              <div>Retired</div>
              <div />
            </Row>
            {paged.pageRows.map((row) => (
              <Row key={`${row.kind}-${row.id}`} cols={COLS}>
                <div>
                  <Pill tone="neutral">{titleCase(row.kind)}</Pill>
                </div>
                <div className="min-w-0 truncate text-sm font-medium" title={row.label}>
                  {row.label}
                </div>
                <div className="min-w-0 truncate text-sm text-muted-foreground" title={row.reason ?? undefined}>
                  {row.reason ?? ""}
                </div>
                <div className="min-w-0 text-xs">
                  <div className="whitespace-nowrap">{formatDateTime(row.retired_at)}</div>
                  <div className="truncate text-muted-foreground" title={row.retired_by ?? undefined}>
                    {row.retired_by ?? "Unknown"}
                  </div>
                </div>
                <div className="flex justify-end">
                  {canRestore ? (
                    <Button size="sm" className="whitespace-nowrap" disabled={restore.busy} onClick={() => void restore.run(row)}>
                      Restore
                    </Button>
                  ) : (
                    <span className="whitespace-nowrap text-xs text-muted-foreground" title="Only the Head of Legal can restore">
                      Head of Legal
                    </span>
                  )}
                </div>
              </Row>
            ))}
          </DataTable>
          {paged.total > paged.pageSize ? (
            <div className="border-t px-4 py-3 sm:px-5">
              <Pagination
                page={paged.page}
                pageSize={paged.pageSize}
                total={paged.total}
                noun="items"
                onPage={paged.setPage}
              />
            </div>
          ) : null}
        </DataState>
      </Card>
    </div>
  );
}
