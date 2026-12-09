"use client";

import * as React from "react";

import { useRoles, useSession } from "@/components/app/session";
import {
  Button,
  DataTable,
  Field,
  FilterBar,
  FilterSelect,
  Modal,
  Pagination,
  Pill,
  Refusal,
  Row,
  Textarea,
  usePaged,
} from "@/components/ui";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import type { QualityFindingRow, QualitySampleRow, UserRow } from "@/lib/types";
import { formatDate } from "@/lib/utils";
import { OUTCOME_LABELS, labelFor as copyLabel } from "@/lib/copy";

const FINDING_COLS = "9rem minmax(0,1.6fr) 6.5rem 10rem 10rem 12.5rem";

const FINDING_STATUSES = [
  { id: "all", label: "All" },
  { id: "open", label: "Open" },
  { id: "action_done", label: "Action done" },
  { id: "verified", label: "Verified" },
  { id: "closed", label: "Closed" },
];

const FINDING_SEVERITIES = [
  { id: "all", label: "All" },
  { id: "minor", label: "Minor" },
  { id: "material", label: "Material" },
];

export function FindingActions({
  finding,
  sample,
  users,
  onDone,
}: Readonly<{
  finding: QualityFindingRow;
  sample?: QualitySampleRow;
  users: UserRow[];
  onDone: () => void;
}>) {
  const { me } = useSession();
  const { has } = useRoles();
  const [mode, setMode] = React.useState<"action" | "verify" | null>(null);
  const [text, setText] = React.useState("");
  const [error, setError] = React.useState<string | null>(null);
  const ref = React.useRef<HTMLTextAreaElement>(null);

  const isOwner = me?.id === finding.owner_id;
  const isReviewer = sample?.reviewer_id ? me?.id === sample.reviewer_id : false;
  const isLegal = has("counsel", "head_of_legal");

  const act = useAction(async () => {
    const trimmed = text.trim();
    if (trimmed.length < 3 || trimmed.length > 2000) {
      setError("Write between 3 and 2000 characters.");
      ref.current?.focus();
      return;
    }
    setError(null);
    await api(`/quality/findings/${finding.id}/${mode === "action" ? "action-done" : "verify"}`, {
      method: "POST",
      body: mode === "action" ? { note: trimmed } : { reason: trimmed },
    });
    setMode(null);
    setText("");
    onDone();
  });

  if (!isLegal) return null;
  if (finding.status === "closed") return <span className="text-xs text-muted-foreground">Closed</span>;

  const actionHint = isOwner ? undefined : "Only the owner can record the action.";
  let verifyHint: string | undefined;
  if (finding.status === "open") verifyHint = "Verify is available after the action is recorded.";
  else if ((isOwner || isReviewer) && finding.status === "action_done")
    verifyHint = "A different Legal person must verify this.";

  return (
    <div>
      <div className="flex flex-nowrap gap-1.5 whitespace-nowrap">
        <span title={actionHint}>
          <Button
            size="sm"
            variant="ghost"
            aria-description={actionHint}
            disabled={!isOwner || act.busy}
            onClick={() => setMode("action")}
          >
            Action done
          </Button>
        </span>
        <span title={verifyHint}>
          <Button
            size="sm"
            variant="ghost"
            aria-description={verifyHint}
            disabled={finding.status !== "action_done" || isOwner || isReviewer || act.busy}
            onClick={() => setMode("verify")}
          >
            Verify
          </Button>
        </span>
      </div>
      <Modal
        open={mode !== null}
        title={mode === "action" ? "Record the action" : "Verify the finding"}
        subtitle={mode === "action" ? "Say what was done to correct this finding." : "Say why this correction is accepted."}
        width="sm"
        onClose={() => setMode(null)}
        footer={
          <>
            <Button onClick={() => setMode(null)}>Cancel</Button>
            <Button variant="primary" disabled={act.busy || text.trim().length < 3} loading={act.busy} onClick={() => void act.run()}>
              Record it
            </Button>
          </>
        }
      >
        <Field label={mode === "action" ? "What was done" : "Reason"} required error={error ?? undefined}>
          <Textarea ref={ref} value={text} onChange={(e) => setText(e.target.value)} />
        </Field>
        {act.error ? <Refusal title="That was not recorded" reason={act.error.message} reasons={Object.values(act.error.fieldErrors ?? {})} /> : null}
        {text.trim().length < 3 ? (
          <p className="text-xs text-muted-foreground">Write at least 3 characters to enable this.</p>
        ) : null}
      </Modal>
    </div>
  );
}

export function FindingsList({
  findings,
  samples,
  users,
  onChanged,
}: Readonly<{
  findings: QualityFindingRow[];
  samples: QualitySampleRow[];
  users: UserRow[];
  onChanged: () => void;
}>) {
  const byId = new Map(samples.map((s) => [s.id, s]));
  const nameOf = (id: string) => users.find((u) => u.id === id)?.name ?? "Legal owner";
  const [status, setStatus] = React.useState("all");
  const [severity, setSeverity] = React.useState("all");
  const shown = React.useMemo(
    () =>
      findings.filter(
        (finding) =>
          (status === "all" || finding.status === status) &&
          (severity === "all" || finding.severity === severity),
      ),
    [findings, status, severity],
  );
  const paged = usePaged(shown);
  if (!findings.length) {
    return <p className="text-sm text-muted-foreground">No findings recorded.</p>;
  }
  return (
    <div className="space-y-3">
      <FilterBar>
        <div className="text-sm text-muted-foreground">{`${shown.length} of ${findings.length} findings`}</div>
        <div className="flex flex-wrap items-center gap-3">
          <FilterSelect label="Status" value={status} onChange={setStatus} options={FINDING_STATUSES} />
          <FilterSelect label="Severity" value={severity} onChange={setSeverity} options={FINDING_SEVERITIES} />
        </div>
      </FilterBar>
      <DataTable minWidth="60rem" label="Quality findings">
        <Row cols={FINDING_COLS} head>
          <div>Category</div>
          <div>Finding</div>
          <div>Severity</div>
          <div>Status</div>
          <div>Owner and due</div>
          <div>Action</div>
        </Row>
        {shown.length === 0 ? (
          <p className="px-4 py-6 text-sm text-muted-foreground sm:px-5">No finding matches these filters.</p>
        ) : null}
        {paged.pageRows.map((finding) => (
          <Row key={finding.id} cols={FINDING_COLS}>
            <div className="truncate text-sm">{copyLabel({ }, finding.category)}</div>
            <div className="min-w-0">
              <div className="truncate text-sm" title={finding.description}>{finding.description}</div>
              <div className="truncate text-xs text-muted-foreground" title={finding.action}>{finding.action}</div>
            </div>
            <div>
              <Pill tone={finding.severity === "material" ? "bad" : "warn"}>
                {copyLabel(OUTCOME_LABELS, finding.severity) === finding.severity
                  ? finding.severity === "material"
                    ? "Material"
                    : "Minor"
                  : copyLabel(OUTCOME_LABELS, finding.severity)}
              </Pill>
            </div>
            <div className="flex flex-nowrap items-center gap-1.5">
              <Pill tone={finding.status === "closed" ? "good" : finding.overdue ? "bad" : "warn"}>
                {finding.status === "action_done"
                  ? "Action done"
                  : finding.status === "verified"
                    ? "Verified"
                    : finding.status === "closed"
                      ? "Closed"
                      : "Open"}
              </Pill>
              {finding.overdue ? <Pill tone="bad">Overdue</Pill> : null}
            </div>
            <div className="min-w-0 text-xs">
              <div className="truncate" title={nameOf(finding.owner_id)}>{nameOf(finding.owner_id)}</div>
              <div className="whitespace-nowrap text-muted-foreground">{formatDate(finding.due_date)}</div>
            </div>
            <FindingActions finding={finding} sample={byId.get(finding.sample_id)} users={users} onDone={onChanged} />
          </Row>
        ))}
      </DataTable>
      {paged.total > paged.pageSize ? (
        <Pagination
          page={paged.page}
          pageSize={paged.pageSize}
          total={paged.total}
          noun="findings"
          onPage={paged.setPage}
        />
      ) : null}
    </div>
  );
}
