"use client";

import * as React from "react";

import { WordViewer } from "@/components/app/word-viewer";
import {
  Button,
  Card,
  CardHeader,
  Chips,
  Field,
  Input,
  Modal,
  Notice,
  Pill,
  Refusal,
  Spinner,
  WorkingModal,
  Textarea,
  type Tone,
} from "@/components/ui";
import { api, download } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import { cn, formatDateTime } from "@/lib/utils";

export const MIN_REASON = 15;
export const MAX_REASON = 2000;

export type ReviewRun = {
  id: string;
  stage: "pre" | "post";
  status: string;
  agent_outcome: "ok" | "failed" | "malformed";
  agent_error: string | null;
  model: string | null;
  prompt_version: string;
  latency_ms: number | null;
  run_by: string | null;
  run_at: string | null;
  override_reason: string | null;
  override_by: string | null;
};

export type ReviewFinding = {
  id: string;
  stage: "pre" | "post";
  origin: "rule" | "agent";
  category: string;
  severity: "high" | "medium" | "low";
  field: string | null;
  title: string;
  values: { value: string; source: string; source_label: string }[];
  location: string | null;
  suggested_fix: string | null;
  status: "open" | "dismissed" | "superseded";
  carried: boolean;
  dismissal_reason: string | null;
  dismissed_by: string | null;
  dismissed_at: string | null;
};

export type ReviewField = {
  name: string;
  label: string;
  type: string;
  required: boolean;
  omit: string | null;
  value: string | null;
  source: string | null;
  source_label: string | null;
  status: "complete" | "missing" | "unconfirmed" | "not_applicable";
};

export type GenerationState = {
  fields: ReviewField[];
  hard_blocks: string[];
  unconfirmed: string[];
  review: ReviewRun | null;
  stale: boolean;
  findings: ReviewFinding[];
  agent_blocks: string[];
  can_generate: boolean;
};

export type DocumentReviewState = {
  generated: boolean;
  review: ReviewRun | null;
  stale: boolean;
  findings: ReviewFinding[];
  blocks: string[];
  party_details_changed: boolean;
  external: {
    available: boolean;
    removed: string[];
    paragraphs: number;
    error: string | null;
  };
};

const SEVERITY_TONE: Record<ReviewFinding["severity"], Tone> = {
  high: "bad",
  medium: "warn",
  low: "neutral",
};

const CATEGORY_LABEL: Record<string, string> = {
  unusable_value: "Unusable value",
  wrong_type: "Wrong type of value",
  conflict: "Conflicting sources",
  record_changed: "Record changed",
  inconsistency: "Inconsistent in the document",
  drafting_leftover: "Drafting material left in",
  unconfirmed: "Not confirmed by Legal",
};

const GROUPS: { id: ReviewField["status"]; label: string; tone: Tone }[] = [
  { id: "missing", label: "Missing", tone: "bad" },
  { id: "unconfirmed", label: "Unconfirmed", tone: "warn" },
  { id: "complete", label: "Complete", tone: "good" },
  { id: "not_applicable", label: "Not applicable", tone: "neutral" },
];

export function reasonProblem(reason: string): string | null {
  const trimmed = reason.trim();
  if (trimmed.length < MIN_REASON)
    return `Give a reason of at least ${MIN_REASON} characters so the next reviewer knows why.`;
  if (trimmed.length > MAX_REASON)
    return `Keep the reason under ${MAX_REASON} characters.`;
  return null;
}

function ReasonDialog({
  open,
  title,
  subtitle,
  action,
  label,
  onClose,
  onSubmit,
}: Readonly<{
  open: boolean;
  title: string;
  subtitle: string;
  action: string;
  label: string;
  onClose: () => void;
  onSubmit: (reason: string) => Promise<void>;
}>) {
  const [reason, setReason] = React.useState("");
  const [error, setError] = React.useState<string | null>(null);
  const box = React.useRef<HTMLTextAreaElement>(null);

  React.useEffect(() => {
    if (open) {
      setReason("");
      setError(null);
    }
  }, [open]);

  const submit = useAction(async () => {
    const problem = reasonProblem(reason);
    setError(problem);
    if (problem) {
      box.current?.focus();
      return;
    }
    await onSubmit(reason.trim());
    onClose();
  });

  const shown = error ?? submit.error?.fieldErrors?.reason ?? null;
  return (
    <Modal
      open={open}
      title={title}
      subtitle={subtitle}
      width="sm"
      onClose={onClose}
      footer={
        <>
          {submit.error && !submit.error.fieldErrors?.reason ? (
            <span role="alert" className="mr-auto text-sm text-destructive">
              {submit.error.message}
            </span>
          ) : null}
          <Button onClick={onClose} disabled={submit.busy}>
            Cancel
          </Button>
          <Button
            variant="primary"
            loading={submit.busy}
            onClick={() => void submit.run()}
          >
            {action}
          </Button>
        </>
      }
    >
      <Field
        label={label}
        required
        hint={`At least ${MIN_REASON} characters. Recorded on the audit trail.`}
        error={shown}
      >
        <Textarea
          ref={box}
          value={reason}
          aria-invalid={shown ? true : undefined}
          maxLength={MAX_REASON + 200}
          onChange={(event) => {
            setReason(event.target.value);
            if (error) setError(reasonProblem(event.target.value));
          }}
        />
      </Field>
    </Modal>
  );
}

export function ReviewRunLine({
  review,
  stale,
}: Readonly<{ review: ReviewRun | null; stale: boolean }>) {
  if (!review)
    return (
      <p className="text-sm text-muted-foreground">
        The review has not run yet.
      </p>
    );
  return (
    <p className="text-xs text-muted-foreground">
      Last run {review.run_at ? formatDateTime(review.run_at) : ""} by{" "}
      {review.run_by ?? "someone"}
      {review.model ? `, ${review.model}` : ""}, {review.prompt_version}
      {review.latency_ms ? `, ${(review.latency_ms / 1000).toFixed(1)} s` : ""}.
      {stale ? " The values changed since, so it must run again." : ""}
    </p>
  );
}

export function AgentFailure({
  review,
  onRetry,
  retrying,
  onChange,
}: Readonly<{
  review: ReviewRun | null;
  onRetry: () => void;
  retrying: boolean;
  onChange: () => void;
}>) {
  const [open, setOpen] = React.useState(false);
  if (!review || review.agent_outcome === "ok") return null;
  if (review.override_reason)
    return (
      <Notice tone="warn" title="Review overridden">
        The agent could not run. {review.override_by} overrode it:{" "}
        {review.override_reason}
      </Notice>
    );
  return (
    <>
      <Notice tone="bad" title="The review could not run">
        <p>{review.agent_error ?? "The review agent did not answer."}</p>
        <div className="mt-2 flex flex-wrap gap-2">
          <Button
            size="sm"
            variant="primary"
            loading={retrying}
            onClick={onRetry}
          >
            Retry the review
          </Button>
          <Button size="sm" onClick={() => setOpen(true)}>
            Override with a reason
          </Button>
        </div>
      </Notice>
      <ReasonDialog
        open={open}
        title="Override the review"
        subtitle="The code checks still apply. The override and its reason are recorded with your name."
        action="Override"
        label="Why it is safe to go on without the agent"
        onClose={() => setOpen(false)}
        onSubmit={async (reason) => {
          await api(`/generation-reviews/${review.id}/override`, {
            method: "POST",
            body: { reason },
          });
          onChange();
        }}
      />
    </>
  );
}

export function FindingsList({
  findings,
  onFix,
  onChange,
}: Readonly<{
  findings: ReviewFinding[];
  onFix?: (field: string) => void;
  onChange: () => void;
}>) {
  const [status, setStatus] = React.useState("all");
  const [severity, setSeverity] = React.useState("all");
  const [dismissing, setDismissing] = React.useState<ReviewFinding | null>(
    null,
  );

  const visible = findings.filter(
    (finding) =>
      (status === "all" || finding.status === status) &&
      (severity === "all" || finding.severity === severity),
  );
  const count = (key: "status" | "severity", value: string) =>
    findings.filter((finding) => finding[key] === value).length;

  if (!findings.length)
    return (
      <p className="text-sm text-muted-foreground">
        No findings. Nothing here blocks the next step.
      </p>
    );

  return (
    <div className="space-y-3" data-testid="review-findings">
      <div className="flex flex-wrap gap-x-4 gap-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-2xs font-medium uppercase tracking-wide text-muted-foreground">
            Status
          </span>
          <Chips
            label="Filter by status"
            active={status}
            onChange={setStatus}
            options={[
              { id: "all", label: "All", count: findings.length },
              { id: "open", label: "Open", count: count("status", "open") },
              {
                id: "dismissed",
                label: "Dismissed",
                count: count("status", "dismissed"),
              },
            ]}
          />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-2xs font-medium uppercase tracking-wide text-muted-foreground">
            Severity
          </span>
          <Chips
            label="Filter by severity"
            active={severity}
            onChange={setSeverity}
            options={[
              { id: "all", label: "All", count: findings.length },
              { id: "high", label: "High", count: count("severity", "high") },
              {
                id: "medium",
                label: "Medium",
                count: count("severity", "medium"),
              },
              { id: "low", label: "Low", count: count("severity", "low") },
            ]}
          />
        </div>
      </div>
      {visible.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          No findings match these filters.
        </p>
      ) : null}
      <ul className="space-y-2">
        {visible.map((finding) => (
          <li
            key={finding.id}
            className={cn(
              "rounded-md border p-3",
              finding.status === "open"
                ? "border-destructive/30 bg-destructive/5"
                : "bg-muted/40",
            )}
          >
            <div className="flex flex-wrap items-center gap-1.5">
              <Pill tone={SEVERITY_TONE[finding.severity]}>
                {finding.severity}
              </Pill>
              <Pill tone="neutral">
                {CATEGORY_LABEL[finding.category] ?? finding.category}
              </Pill>
              <Pill tone={finding.origin === "agent" ? "novel" : "info"}>
                {finding.origin === "agent" ? "Review agent" : "Code check"}
              </Pill>
              {finding.status === "dismissed" ? (
                <Pill tone="good">Dismissed</Pill>
              ) : null}
            </div>
            <p className="mt-2 text-sm font-medium">{finding.title}</p>
            {finding.values.length ? (
              <dl className="mt-2 grid gap-1 text-xs sm:grid-cols-[auto_1fr] sm:gap-x-3">
                {finding.values.map((value, index) => (
                  <React.Fragment key={`${value.source}-${index}`}>
                    <dt className="text-muted-foreground">
                      {value.source_label}
                    </dt>
                    <dd className="break-words font-mono">
                      {value.value || "(empty)"}
                    </dd>
                  </React.Fragment>
                ))}
              </dl>
            ) : null}
            {finding.location ? (
              <p className="mt-1.5 text-xs text-muted-foreground">
                Where: {finding.location}
              </p>
            ) : null}
            {finding.suggested_fix ? (
              <p className="mt-1 text-xs">
                Suggested fix: {finding.suggested_fix}
              </p>
            ) : null}
            {finding.status === "dismissed" ? (
              <p className="mt-1.5 text-xs text-muted-foreground">
                Dismissed by {finding.dismissed_by}
                {finding.dismissed_at
                  ? ` on ${formatDateTime(finding.dismissed_at)}`
                  : ""}
                {finding.carried
                  ? ", carried over because the value is unchanged"
                  : ""}
                : {finding.dismissal_reason}
              </p>
            ) : null}
            {finding.status === "open" ? (
              <div className="mt-2 flex flex-wrap gap-2">
                {onFix && finding.field ? (
                  <Button
                    size="sm"
                    onClick={() => onFix(finding.field as string)}
                  >
                    Fix
                  </Button>
                ) : null}
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => setDismissing(finding)}
                >
                  Dismiss
                </Button>
              </div>
            ) : null}
          </li>
        ))}
      </ul>
      <ReasonDialog
        open={dismissing !== null}
        title="Dismiss this finding"
        subtitle={dismissing?.title ?? ""}
        action="Dismiss"
        label="Why this finding does not need a fix"
        onClose={() => setDismissing(null)}
        onSubmit={async (reason) => {
          if (!dismissing) return;
          await api(`/generation-findings/${dismissing.id}/dismiss`, {
            method: "POST",
            body: { reason },
          });
          onChange();
        }}
      />
    </div>
  );
}

export function BlockList({
  title,
  items,
  tone,
}: Readonly<{ title: string; items: string[]; tone: Tone }>) {
  if (!items.length) return null;
  return (
    <Notice tone={tone} title={title}>
      <ul className="list-disc space-y-0.5 pl-4">
        {items.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </Notice>
  );
}

export function GenerationReview({
  matterId,
  templateReference,
  facts,
  onEdit,
  onState,
}: Readonly<{
  matterId: string;
  templateReference: string;
  facts: Record<string, string>;
  onEdit: (name: string, value: string) => void;
  onState: (state: GenerationState | null) => void;
}>) {
  const [state, setState] = React.useState<GenerationState | null>(null);
  const [loadError, setLoadError] = React.useState<string | null>(null);
  const [nonce, setNonce] = React.useState(0);
  const [group, setGroup] = React.useState("all");
  const factsKey = JSON.stringify(facts);
  const stateRef = React.useRef(onState);
  stateRef.current = onState;

  React.useEffect(() => {
    let cancelled = false;
    const timer = window.setTimeout(() => {
      api<GenerationState>(`/matters/${matterId}/generation-check`, {
        method: "POST",
        body: {
          template_reference: templateReference,
          facts: JSON.parse(factsKey),
        },
      })
        .then((next) => {
          if (cancelled) return;
          setState(next);
          setLoadError(null);
          stateRef.current(next);
        })
        .catch((error: Error) => {
          if (cancelled) return;
          setLoadError(error.message);
          stateRef.current(null);
        });
    }, 350);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [matterId, templateReference, factsKey, nonce]);

  const reload = () => setNonce((value) => value + 1);

  const run = useAction(async () => {
    const next = await api<GenerationState>(
      `/matters/${matterId}/generation-review`,
      {
        method: "POST",
        body: { template_reference: templateReference, facts },
      },
    );
    setState(next);
    stateRef.current(next);
  });

  const confirm = useAction(async (name: string) => {
    await api(`/matters/${matterId}/confirmed-values`, {
      method: "POST",
      body: { template_reference: templateReference, name },
    });
    reload();
  });

  const focusField = (name: string) => {
    const target = document.querySelector<HTMLElement>(
      `[data-review-field="${name}"]`,
    );
    target?.focus();
    target?.scrollIntoView({ block: "center" });
  };

  if (loadError)
    return (
      <Refusal title="The values could not be checked" reason={loadError} />
    );
  if (!state) return <Spinner label="Checking the values" />;

  const counts = Object.fromEntries(
    GROUPS.map((item) => [
      item.id,
      state.fields.filter((field) => field.status === item.id).length,
    ]),
  );
  const shown = state.fields.filter(
    (field) => group === "all" || field.status === group,
  );
  const flagged = new Set(
    state.stale
      ? []
      : state.findings
          .filter((finding) => finding.status === "open" && finding.field)
          .map((finding) => finding.field as string),
  );
  const openFindings = state.findings.filter(
    (finding) => finding.status === "open",
  ).length;

  return (
    <section
      className="space-y-4"
      aria-label="Pre-generation review"
      data-testid="generation-review"
    >
      <div>
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-semibold">
            Every value the template will use
          </h3>
          <Chips
            label="Filter values"
            active={group}
            onChange={setGroup}
            options={[
              { id: "all", label: "All", count: state.fields.length },
              ...GROUPS.map((item) => ({
                id: item.id,
                label: item.label,
                count: counts[item.id],
              })),
            ]}
          />
        </div>
        <ul className="divide-y rounded-md border">
          {shown.map((field) => {
            const meta = GROUPS.find((item) => item.id === field.status);
            const flaggedField = flagged.has(field.name);
            const editable = field.type !== "signing";
            return (
              <li
                key={field.name}
                className="grid gap-2 p-2.5 sm:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)_auto] sm:items-center"
              >
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-sm font-medium">{field.label}</span>
                    {field.required ? (
                      <span className="text-2xs text-muted-foreground">
                        required
                      </span>
                    ) : null}
                  </div>
                  <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
                    {flaggedField ? (
                      <Pill tone="bad">Flagged</Pill>
                    ) : (
                      <Pill tone={meta?.tone ?? "neutral"}>
                        {meta?.label ?? field.status}
                      </Pill>
                    )}
                    <span className="text-2xs text-muted-foreground">
                      {field.source_label
                        ? `From ${field.source_label}`
                        : "No source"}
                    </span>
                  </div>
                </div>
                {editable ? (
                  <Input
                    data-review-field={field.name}
                    aria-label={field.label}
                    type={field.type === "date" ? "date" : "text"}
                    value={facts[field.name] ?? field.value ?? ""}
                    placeholder={
                      field.status === "not_applicable"
                        ? "Not applicable"
                        : "Enter a value"
                    }
                    maxLength={1000}
                    onChange={(event) => onEdit(field.name, event.target.value)}
                  />
                ) : (
                  <span className="text-xs text-muted-foreground">
                    Signed on the page
                  </span>
                )}
                <div className="flex justify-end">
                  {field.status === "unconfirmed" ? (
                    <Button
                      size="sm"
                      loading={confirm.busy}
                      onClick={() => void confirm.run(field.name)}
                    >
                      Confirm
                    </Button>
                  ) : null}
                </div>
              </li>
            );
          })}
        </ul>
        {confirm.error ? (
          <p role="alert" className="mt-1 text-xs text-destructive">
            {confirm.error.fieldErrors?.name ?? confirm.error.message}
          </p>
        ) : null}
      </div>

      <div className="space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-semibold">
            Review findings{openFindings ? ` (${openFindings} open)` : ""}
          </h3>
          <Button
            size="sm"
            variant="primary"
            loading={run.busy}
            onClick={() => void run.run()}
          >
            {state.review ? "Run the review again" : "Run review"}
          </Button>
        </div>
        <WorkingModal
          open={run.busy}
          title="Reviewing the values"
          steps={[
            {
              label: "Collecting the matter, request and register values",
              after: 0,
            },
            {
              label: "Review agent checking for unusable values and conflicts",
              after: 2,
            },
            { label: "Saving the findings", after: 15 },
          ]}
        />
        <ReviewRunLine review={state.review} stale={state.stale} />
        {run.error ? (
          <Refusal
            title="The review did not run"
            reason={run.error.message}
            reasons={run.error.reasons}
          />
        ) : null}
        <AgentFailure
          review={state.review}
          onRetry={() => void run.run()}
          retrying={run.busy}
          onChange={reload}
        />
        {state.review && !state.stale ? (
          <FindingsList
            findings={state.findings}
            onFix={focusField}
            onChange={reload}
          />
        ) : null}
      </div>
    </section>
  );
}

export function generationReasons(state: GenerationState | null) {
  if (!state)
    return { hard: [], review: ["The values are still being checked."] };
  const labels = Object.fromEntries(
    state.fields.map((field) => [field.name, field.label]),
  );
  const review = [...state.agent_blocks];
  if (state.unconfirmed.length)
    review.unshift(
      `Confirm or edit the values from the request: ${state.unconfirmed.map((name) => labels[name] ?? name).join(", ")}.`,
    );
  return { hard: state.hard_blocks, review };
}

export function DocumentReviewPanel({
  document: record,
  onChange,
}: Readonly<{
  document: { id: string; name: string; ai_proposed?: boolean };
  onChange: () => void;
}>) {
  const [state, setState] = React.useState<DocumentReviewState | null>(null);
  const [loadError, setLoadError] = React.useState<string | null>(null);
  const [nonce, setNonce] = React.useState(0);
  const [preview, setPreview] = React.useState(false);

  React.useEffect(() => {
    let cancelled = false;
    api<DocumentReviewState>(`/documents/${record.id}/review`)
      .then((next) => {
        if (!cancelled) {
          setState(next);
          setLoadError(null);
        }
      })
      .catch((error: Error) => {
        if (!cancelled) setLoadError(error.message);
      });
    return () => {
      cancelled = true;
    };
  }, [record.id, nonce]);

  const reload = () => {
    setNonce((value) => value + 1);
    onChange();
  };

  const run = useAction(async () => {
    const next = await api<DocumentReviewState>(
      `/documents/${record.id}/review`,
      { method: "POST" },
    );
    setState(next);
    onChange();
  });

  const saveExternal = useAction(async () => {
    await download(
      `/documents/${record.id}/external-copy`,
      `${record.name} (external).docx`,
    );
  });

  if (loadError)
    return (
      <Refusal
        title="The document review could not be read"
        reason={loadError}
      />
    );
  if (!state) return <Spinner label="Reading the document review" />;
  if (!state.generated) return null;

  const open = state.findings.filter(
    (finding) => finding.status === "open",
  ).length;
  const aiDraft = Boolean(record.ai_proposed);
  const external = state.external.available && !aiDraft;
  return (
    <Card>
      <CardHeader
        title="Document review"
        subtitle="Rereads the filled document against the matter. Every finding is fixed or dismissed by Legal before approval or signature."
        actions={
          <Button
            variant="primary"
            size="sm"
            loading={run.busy}
            onClick={() => void run.run()}
          >
            {run.busy
              ? "Reviewing"
              : state.review
                ? "Run the review again"
                : "Run the review"}
          </Button>
        }
      />
      <div className="space-y-4 p-4">
        <ReviewRunLine review={state.review} stale={state.stale} />
        <WorkingModal
          open={run.busy}
          title="Reviewing the document"
          steps={[
            { label: "Reading the filled document", after: 0 },
            {
              label:
                "Comparing names, dates, values and signatories with the matter",
              after: 2,
            },
            { label: "Review agent rereading the document", after: 4 },
            { label: "Saving the findings", after: 16 },
          ]}
        />
        {run.error ? (
          <Refusal
            title="The review could not start"
            reason={run.error.message}
          />
        ) : null}
        <AgentFailure
          review={state.review}
          retrying={run.busy}
          onRetry={() => void run.run()}
          onChange={reload}
        />
        {state.blocks.length ? (
          <Notice tone="warn" title="Approval and signature are blocked">
            <ul
              className="list-disc space-y-0.5 pl-4"
              data-testid="post-blocks"
            >
              {state.blocks.map((block) => (
                <li key={block}>{block}</li>
              ))}
            </ul>
          </Notice>
        ) : state.review ? (
          <Notice tone="good" title="The review is clear">
            Nothing from the review stops approval or signature.
            {open === 0 && state.findings.length
              ? " Every finding was dismissed with a reason."
              : ""}
          </Notice>
        ) : null}
        {state.party_details_changed ? (
          <p className="text-sm text-muted-foreground">
            A party detail differs from the register. Regenerate the draft, or
            confirm the party details in the notice above with a reason.
          </p>
        ) : null}
        <FindingsList findings={state.findings} onChange={reload} />

        <div className="rounded-md border p-3">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <div className="text-sm font-medium">Copies of this document</div>
              <p className="mt-0.5 text-xs text-muted-foreground">
                The internal copy is the reviewed version Legal keeps. The
                external copy is what the counterparty and the signature
                provider receive: same wording and numbering, with internal
                drafting material removed. Provenance stays in the platform.
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              <Button
                size="sm"
                disabled={!external}
                onClick={() => setPreview((shown) => !shown)}
              >
                {preview ? "Close the preview" : "Preview the external copy"}
              </Button>
              <Button
                size="sm"
                variant="primary"
                disabled={!external}
                loading={saveExternal.busy}
                onClick={() => void saveExternal.run()}
              >
                Download the external copy
              </Button>
            </div>
          </div>
          {aiDraft ? (
            <p className="mt-2 text-xs text-warning-foreground dark:text-warning">
              This is an AI draft that has not been accepted yet. Accept it on the matter
              before an external copy can be previewed or downloaded.
            </p>
          ) : state.external.available ? (
            <div className="mt-2 text-xs">
              {state.external.removed.length ? (
                <details>
                  <summary className="cursor-pointer text-muted-foreground">
                    {state.external.removed.length} internal item
                    {state.external.removed.length === 1
                      ? ""
                      : "s"} removed, {state.external.paragraphs} paragraphs
                    checked unchanged
                  </summary>
                  <ul className="mt-1 list-disc space-y-0.5 pl-4 text-muted-foreground">
                    {state.external.removed.map((item) => (
                      <li key={item}>{item}</li>
                    ))}
                  </ul>
                </details>
              ) : (
                <span className="text-muted-foreground">
                  Nothing internal to remove. {state.external.paragraphs}{" "}
                  paragraphs checked unchanged.
                </span>
              )}
            </div>
          ) : (
            <p className="mt-2 text-xs text-destructive">
              No external copy:{" "}
              {state.external.error ?? "only a Word document has one."}
            </p>
          )}
          {saveExternal.error ? (
            <p className="mt-2 text-xs text-destructive">
              {saveExternal.error.message}
            </p>
          ) : null}
          {preview && external ? (
            <div className="mt-3">
              <WordViewer
                source={`/documents/${record.id}/external-copy`}
                documentName={`${record.name} (external)`}
              />
            </div>
          ) : null}
        </div>
      </div>
    </Card>
  );
}

export function useReviewGate(documentId: string, act: string) {
  const [blocks, setBlocks] = React.useState<string[]>([]);
  const [checking, setChecking] = React.useState(false);
  React.useEffect(() => {
    if (!documentId) {
      setBlocks([]);
      return;
    }
    let cancelled = false;
    setChecking(true);
    api<DocumentReviewState>(`/documents/${documentId}/review`)
      .then((state) => {
        if (!cancelled) setBlocks(state.generated ? state.blocks : []);
      })
      .catch(() => {
        if (!cancelled) setBlocks([]);
      })
      .finally(() => {
        if (!cancelled) setChecking(false);
      });
    return () => {
      cancelled = true;
    };
  }, [documentId]);
  const notice = blocks.length ? (
    <Notice tone="warn" title={`You cannot ${act} yet`}>
      <ul className="list-disc space-y-0.5 pl-4" data-testid="review-gate">
        {blocks.map((block) => (
          <li key={block}>{block}</li>
        ))}
      </ul>
      <a
        className="mt-1 inline-block text-sm underline"
        href={`/workspace/documents/${documentId}`}
      >
        Open the document review
      </a>
    </Notice>
  ) : null;
  return { blocked: blocks.length > 0, checking, notice };
}
