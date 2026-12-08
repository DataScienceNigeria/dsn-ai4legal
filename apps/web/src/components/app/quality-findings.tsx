"use client";

import * as React from "react";

import { useRoles, useSession } from "@/components/app/session";
import {
  Button,
  DataState,
  Field,
  Modal,
  Notice,
  Pill,
  Refusal,
  Row,
  Textarea,
} from "@/components/ui";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import type { QualityFindingRow, QualitySampleRow, UserRow } from "@/lib/types";
import { formatDate } from "@/lib/utils";
import { OUTCOME_LABELS, labelFor as copyLabel } from "@/lib/copy";

const FINDING_COLS = "9rem minmax(0,1.6fr) 8rem 8rem 10rem 9rem";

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

  return (
    <div className="space-y-1">
      <div className="flex flex-wrap gap-1.5">
        <Button
          size="sm"
          variant="ghost"
          disabled={!isOwner || act.busy}
          onClick={() => setMode("action")}
        >
          Action done
        </Button>
        <Button
          size="sm"
          variant="ghost"
          disabled={finding.status !== "action_done" || isOwner || isReviewer || act.busy}
          onClick={() => setMode("verify")}
        >
          Verify
        </Button>
      </div>
      {!isOwner && finding.status !== "closed" ? (
        <p className="text-xs text-muted-foreground">Only the owner can record the action.</p>
      ) : null}
      {(isOwner || isReviewer) && finding.status === "action_done" ? (
        <p className="text-xs text-muted-foreground">A different Legal person must verify this.</p>
      ) : null}
      {finding.status === "open" ? (
        <p className="text-xs text-muted-foreground">Verify is available after the action is recorded.</p>
      ) : null}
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
  if (!findings.length) {
    return <p className="text-sm text-muted-foreground">No findings recorded.</p>;
  }
  return (
    <div role="table" className="table-scroll">
      <div className="min-w-[56rem]">
        <Row cols={FINDING_COLS} head>
          <div>Category</div>
          <div>Finding</div>
          <div>Severity</div>
          <div>Status</div>
          <div>Owner and due date</div>
          <div>Action</div>
        </Row>
        {findings.map((finding) => (
          <Row key={finding.id} cols={FINDING_COLS}>
            <div className="text-sm">{copyLabel({ }, finding.category)}</div>
            <div className="min-w-0">
              <div className="text-sm">{finding.description}</div>
              <div className="text-xs text-muted-foreground">{finding.action}</div>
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
            <div>
              <Pill tone={finding.status === "closed" ? "good" : finding.overdue ? "bad" : "warn"}>
                {finding.status === "action_done"
                  ? "Action done"
                  : finding.status === "verified"
                    ? "Verified"
                    : finding.status === "closed"
                      ? "Closed"
                      : "Open"}
              </Pill>
              {finding.overdue ? <div className="mt-0.5 text-xs text-destructive">Overdue</div> : null}
            </div>
            <div className="text-xs">
              {nameOf(finding.owner_id)}
              <div className="text-muted-foreground">{formatDate(finding.due_date)}</div>
            </div>
            <FindingActions finding={finding} sample={byId.get(finding.sample_id)} users={users} onDone={onChanged} />
          </Row>
        ))}
      </div>
    </div>
  );
}
