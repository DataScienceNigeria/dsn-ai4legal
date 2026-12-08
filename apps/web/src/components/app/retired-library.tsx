"use client";

import * as React from "react";

import { useRoles } from "@/components/app/session";
import { Button, Card, CardHeader, DataState, Notice, Pill, Refusal, Row, Select } from "@/components/ui";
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

const COLS = "6.5rem minmax(0,1fr) minmax(0,1.2fr) 10rem 7rem";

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

  if (!allowed) {
    return <Refusal title="Retired library items" reason="Only the Head of Legal or an administrator can see and restore these." />;
  }

  const listed = (rows.data ?? []).filter((row) => kind === "all" || row.kind === kind);

  return (
    <div className="space-y-4">
      {notice ? (
        <Notice tone="good" title="Restored">
          {notice}
        </Notice>
      ) : null}
      {restore.error ? <Refusal title="That restore was refused" reason={restore.error.message} /> : null}
      <Card>
        <CardHeader
          title="Retired library items"
          subtitle="Clauses, templates and playbooks deleted from the library. Past agreements still trace to them, and every delete and restore is in the audit trail."
          actions={
            <Select aria-label="Show" value={kind} onChange={(event) => setKind(event.target.value)}>
              {KINDS.map((option) => (
                <option key={option.id} value={option.id}>
                  {option.label}
                </option>
              ))}
            </Select>
          }
        />
        <DataState
          loading={rows.loading}
          errorMessage={rows.error?.message}
          errorTitle="The retired items could not be loaded"
          isEmpty={!listed.length}
          emptyTitle={kind === "all" ? "Nothing has been retired" : `No retired ${KINDS.find((k) => k.id === kind)?.label.toLowerCase()}`}
        >
          <div role="table" className="table-scroll">
            <div className="min-w-[50rem]">
              <Row cols={COLS} head>
                <div>Type</div>
                <div>Item</div>
                <div>Reason</div>
                <div>Retired</div>
                <div />
              </Row>
              {listed.map((row) => (
                <Row key={`${row.kind}-${row.id}`} cols={COLS}>
                  <div>
                    <Pill tone="neutral">{titleCase(row.kind)}</Pill>
                  </div>
                  <div className="min-w-0 truncate text-sm font-medium" title={row.label}>
                    {row.label}
                  </div>
                  <div className="min-w-0 text-sm text-muted-foreground">{row.reason ?? ""}</div>
                  <div className="text-xs">
                    <div>{formatDateTime(row.retired_at)}</div>
                    <div className="text-muted-foreground">{row.retired_by ?? "Unknown"}</div>
                  </div>
                  <div className="flex justify-end">
                    {canRestore ? (
                      <Button size="sm" disabled={restore.busy} onClick={() => void restore.run(row)}>
                        Restore
                      </Button>
                    ) : (
                      <span className="text-xs text-muted-foreground">Head of Legal restores</span>
                    )}
                  </div>
                </Row>
              ))}
            </div>
          </div>
        </DataState>
      </Card>
    </div>
  );
}
