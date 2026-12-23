"use client";

import Link from "next/link";
import * as React from "react";

import { useRoles } from "@/components/app/session";
import { StepUpGate } from "@/components/app/step-up";
import {
  Button,
  Card,
  CardBody,
  CardHeader,
  Field,
  Modal,
  Mono,
  Notice,
  Pill,
  Textarea,
  WorkingModal,
} from "@/components/ui";
import { api } from "@/lib/api";
import { useAction, useApi } from "@/lib/hooks";
import type { Approval, ChangedParagraph, DocumentChange } from "@/lib/types";
import { cn, formatDateTime, titleCase } from "@/lib/utils";

export const MIN_CARRY_REASON = 15;
export const MAX_CARRY_REASON = 2000;

const SUMMARY_STEPS = [
  { label: "Reading the changed paragraphs", after: 0 },
  { label: "Asking the review agent", after: 2 },
  { label: "Checking the answer", after: 8 },
];

const TRIGGERS: Record<string, string> = {
  drive_pull: "Pulled from Drive",
  regenerated: "Generated again",
};

export function carryReasonProblem(reason: string): string | null {
  const trimmed = reason.trim();
  if (!trimmed) return "Give a reason for keeping the approvals.";
  if (trimmed.length < MIN_CARRY_REASON) return `Write at least ${MIN_CARRY_REASON} characters.`;
  if (trimmed.length > MAX_CARRY_REASON) return `Keep the reason under ${MAX_CARRY_REASON} characters.`;
  return null;
}

function ParagraphDiff({ paragraph }: Readonly<{ paragraph: ChangedParagraph }>) {
  return (
    <li className="rounded-md border border-border p-3 text-sm">
      <div className="mb-2 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <span>
          Paragraph {paragraph.position}
          {paragraph.where ? `, ${paragraph.where}` : ""}
        </span>
        <Pill tone={paragraph.trivial ? "neutral" : "warn"}>
          {paragraph.trivial ? "Only punctuation, spacing or case" : titleCase(paragraph.kind)}
        </Pill>
      </div>
      <div className="grid gap-2 md:grid-cols-2">
        <div>
          <div className="text-2xs font-medium uppercase tracking-wide text-muted-foreground">Before</div>
          <p className={cn("mt-1 leading-relaxed", paragraph.before ? "" : "italic text-muted-foreground")}>
            {paragraph.before ?? "Not present"}
          </p>
        </div>
        <div>
          <div className="text-2xs font-medium uppercase tracking-wide text-muted-foreground">After</div>
          <p className={cn("mt-1 leading-relaxed", paragraph.after ? "" : "italic text-muted-foreground")}>
            {paragraph.after ?? "Removed"}
          </p>
        </div>
      </div>
    </li>
  );
}

function ChangedParagraphs({
  change,
  initiallyOpen = false,
}: Readonly<{ change: DocumentChange; initiallyOpen?: boolean }>) {
  const [open, setOpen] = React.useState(initiallyOpen);
  if (!change.paragraphs.length)
    return <p className="text-sm text-muted-foreground">No paragraph text changed. The file differs in layout only.</p>;
  return (
    <div className="space-y-2">
      <Button size="sm" variant="ghost" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
        {open ? "Hide" : "Show"} the {change.paragraphs.length} changed paragraph
        {change.paragraphs.length === 1 ? "" : "s"}
      </Button>
      {open ? (
        <ul className="space-y-2">
          {change.paragraphs.map((paragraph) => (
            <ParagraphDiff key={`${paragraph.position}-${paragraph.kind}`} paragraph={paragraph} />
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function VersionsLine({ change }: Readonly<{ change: DocumentChange }>) {
  const { has } = useRoles();
  const showTechnical = has("head_of_legal", "auditor");
  return (
    <p className="text-xs text-muted-foreground">
      Compared{" "}
      <Link className="text-brand underline-offset-2 hover:underline" href={`/workspace/documents/${change.from_document_id}`}>
        version {change.from_version}
      </Link>
      {showTechnical ? (
        <>
          {" "}
          <Mono>{change.from_hash.slice(0, 12)}</Mono>
        </>
      ) : null}{" "}
      with{" "}
      <Link className="text-brand underline-offset-2 hover:underline" href={`/workspace/documents/${change.to_document_id}`}>
        version {change.to_version}
      </Link>
      {showTechnical ? (
        <>
          {" "}
          <Mono>{change.to_hash.slice(0, 12)}</Mono>
        </>
      ) : null}
      . {TRIGGERS[change.trigger] ?? titleCase(change.trigger)}
      {change.created_by_name ? ` by ${change.created_by_name}` : ""} {formatDateTime(change.created_at)}.
    </p>
  );
}

function CarryDialog({
  change,
  open,
  onClose,
  onDone,
}: Readonly<{ change: DocumentChange; open: boolean; onClose: () => void; onDone: () => void }>) {
  const [reason, setReason] = React.useState("");
  const [error, setError] = React.useState<string | null>(null);
  const box = React.useRef<HTMLTextAreaElement>(null);

  const submit = useAction(async () => {
    const problem = carryReasonProblem(reason);
    setError(problem);
    if (problem) {
      box.current?.focus();
      return;
    }
    await api(`/document-changes/${change.id}/carry-over`, {
      method: "POST",
      body: { reason: reason.trim() },
    });
    setReason("");
    onClose();
    onDone();
  });

  React.useEffect(() => {
    if (submit.error?.fieldErrors?.reason) box.current?.focus();
  }, [submit.error]);

  const shown = error ?? submit.error?.fieldErrors?.reason ?? null;
  return (
    <>
      <Modal
        open={open}
        title="Keep approvals as a non-material correction"
        subtitle={`Every difference between version ${change.from_version} and version ${change.to_version} is punctuation, spacing or case. The ${change.approvals_invalidated} approvals are copied to version ${change.to_version} and marked carried over.`}
        width="sm"
        onClose={onClose}
        footer={
          <>
            {submit.error && !submit.error.fieldErrors?.reason ? (
              <span role="alert" className="mr-auto text-sm text-destructive">
                {submit.error.message}
                {submit.error.reasons?.length ? ` ${submit.error.reasons.join(" ")}` : ""}
              </span>
            ) : null}
            <Button onClick={onClose} disabled={submit.busy}>
              Cancel
            </Button>
            <Button variant="primary" loading={submit.busy} onClick={() => void submit.run()}>
              Keep approvals
            </Button>
          </>
        }
      >
        <Field
          label="Why this correction does not change the deal"
          required
          hint={`${MIN_CARRY_REASON} to ${MAX_CARRY_REASON} characters. Recorded on the audit trail.`}
          error={shown}
        >
          <Textarea
            ref={box}
            value={reason}
            aria-invalid={shown ? true : undefined}
            maxLength={MAX_CARRY_REASON + 200}
            onChange={(event) => {
              setReason(event.target.value);
              if (error) setError(carryReasonProblem(event.target.value));
            }}
          />
        </Field>
      </Modal>
      <StepUpGate action="Keeping approvals as a non-material correction" state={submit} />
    </>
  );
}

function ChangeNotice({
  change,
  onChange,
  plain = false,
}: Readonly<{ change: DocumentChange; onChange: () => void; plain?: boolean }>) {
  const [carrying, setCarrying] = React.useState(false);
  const carried = Boolean(change.carried_at);
  const tone = carried ? "info" : change.approvals_invalidated ? "warn" : "info";
  const title = carried
    ? `Approvals kept on version ${change.to_version} as a non-material correction`
    : change.approvals_invalidated
      ? `${change.approvals_invalidated} approval${change.approvals_invalidated === 1 ? "" : "s"} invalidated by version ${change.to_version}`
      : `Version ${change.to_version} differs from approved version ${change.from_version}`;

  const content = (
      <div className="space-y-3">
        <VersionsLine change={change} />
        {change.invalidated.length ? (
          <ul className="space-y-1 text-sm">
            {change.invalidated.map((approval) => (
              <li key={approval.id}>
                <span className="font-medium">{approval.step_name}</span>
                {approval.approver_name ? ` (${approval.approver_name})` : ""}, was{" "}
                {approval.decision_before_invalidation ?? "open"}. {approval.invalidated_by_event}{" "}
                <span className="text-muted-foreground">{formatDateTime(approval.invalidated_at)}</span>
              </li>
            ))}
          </ul>
        ) : null}
        <div className="flex flex-wrap items-center gap-2 text-sm">
          {change.only_trivial ? (
            <Pill tone="neutral">Only punctuation, spacing or case</Pill>
          ) : (
            <Pill tone="warn">
              {change.material_count} wording change{change.material_count === 1 ? "" : "s"}
            </Pill>
          )}
          {change.trivial_count && !change.only_trivial ? (
            <span className="text-xs text-muted-foreground">
              and {change.trivial_count} punctuation, spacing or case only
            </span>
          ) : null}
        </div>
        <ChangedParagraphs change={change} />
        {carried ? (
          <p className="text-sm">
            Kept by {change.carried_by_name} {formatDateTime(change.carried_at)}: {change.carry_reason}
          </p>
        ) : change.carry_offered && change.may_carry ? (
          <div>
            <Button size="sm" variant="primary" onClick={() => setCarrying(true)}>
              Keep approvals as a non-material correction
            </Button>
            <CarryDialog change={change} open={carrying} onClose={() => setCarrying(false)} onDone={onChange} />
          </div>
        ) : change.carry_offered ? (
          <p className="text-xs text-muted-foreground">
            Only Head of Legal can keep these approvals as a non-material correction.
          </p>
        ) : change.carry_refusal && change.approvals_invalidated ? (
          <p className="text-xs text-muted-foreground">Approvals cannot be kept: {change.carry_refusal}</p>
        ) : null}
      </div>
  );

  if (plain) {
    return (
      <div className="space-y-3 rounded-md border p-3">
        <div className="text-sm font-semibold">{title}</div>
        {content}
      </div>
    );
  }
  return (
    <Notice tone={tone} title={title}>
      {content}
    </Notice>
  );
}

export function ApprovalChangeNotices({
  matterId,
  documentId,
  onChange,
  providedChanges,
  display = "notices",
}: Readonly<{
  matterId?: string;
  documentId?: string;
  onChange?: () => void;
  providedChanges?: DocumentChange[] | null;
  display?: "notices" | "card";
}>) {
  const provided = providedChanges !== undefined;
  const path = provided
    ? null
    : documentId
      ? `/documents/${documentId}/document-changes`
      : `/matters/${matterId}/document-changes`;
  const fetched = useApi<DocumentChange[]>(path, [path]);
  const shown = (providedChanges ?? fetched.data ?? []).slice(0, documentId ? 3 : 2);
  if (!shown.length) return null;
  const handleChange = () => {
    if (!provided) fetched.reload();
    onChange?.();
  };
  if (display === "card") {
    return (
      <Card>
        <CardHeader
          title="What changed"
          subtitle="Paragraphs that changed, and the approvals they affect."
        />
        <CardBody className="space-y-3">
          {shown.map((change) => (
            <ChangeNotice key={change.id} change={change} onChange={handleChange} plain />
          ))}
        </CardBody>
      </Card>
    );
  }
  return (
    <div className="space-y-3" id="approval-changes">
      {shown.map((change) => (
        <ChangeNotice key={change.id} change={change} onChange={handleChange} />
      ))}
    </div>
  );
}

export function CarriedOver({ approval }: Readonly<{ approval: Approval }>) {
  if (!approval.carried_from_id) return null;
  return (
    <div className="rounded-md border border-info/30 bg-info/5 p-3 text-sm">
      <Pill tone="info">Carried over</Pill>
      <p className="mt-2 leading-relaxed">{approval.carry_reason}</p>
      <p className="mt-1 text-xs text-muted-foreground">
        Kept by {approval.carried_by_name} {formatDateTime(approval.carried_at)} as a non-material correction.
      </p>
    </div>
  );
}

export function WhatChanged({ matterId, documentHash }: Readonly<{ matterId: string; documentHash: string }>) {
  const changes = useApi<DocumentChange[]>(`/matters/${matterId}/document-changes`, [matterId]);
  const [override, setOverride] = React.useState<DocumentChange | null>(null);
  const found = (changes.data ?? []).find((c) => c.to_hash === documentHash) ?? null;
  const change = override && override.id === found?.id ? override : found;

  const summarise = useAction(async () => {
    if (!change) return;
    setOverride(await api<DocumentChange>(`/document-changes/${change.id}/summary`, { method: "POST" }));
  });

  if (!change) return null;
  return (
    <section className="space-y-3 rounded-md border border-border p-3" aria-labelledby="what-changed">
      <h3 id="what-changed" className="text-sm font-semibold">
        What changed since the last approval
      </h3>
      <VersionsLine change={change} />
      <div className="space-y-1 text-sm">
        {change.summary_status === "ready" ? (
          <>
            <p className="leading-relaxed">{change.summary}</p>
            {change.summary_points.length ? (
              <ul className="list-disc space-y-0.5 pl-5">
                {change.summary_points.map((point) => (
                  <li key={point}>{point}</li>
                ))}
              </ul>
            ) : null}
            <p className="text-xs text-muted-foreground">
              Written by the review agent for information only. It does not decide whether a change is material.
              {change.summary_model ? ` ${change.summary_model}, ${change.summary_latency_ms} ms.` : ""}
            </p>
          </>
        ) : (
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-muted-foreground">
              {change.summary_status === "failed"
                ? `Summary not available. ${change.summary_error ?? ""}`
                : "No summary written yet."}
            </span>
            <Button size="sm" onClick={() => void summarise.run()} disabled={summarise.busy}>
              {change.summary_status === "failed" ? "Try again" : "Summarise the changes"}
            </Button>
          </div>
        )}
        {summarise.error ? (
          <p role="alert" className="text-sm text-destructive">
            Summary not available. {summarise.error.message}
          </p>
        ) : null}
      </div>
      <ChangedParagraphs change={change} initiallyOpen />
      <WorkingModal open={summarise.busy} title="Summarising what changed" steps={SUMMARY_STEPS} />
    </section>
  );
}
