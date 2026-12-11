"use client";

import Link from "next/link";
import * as React from "react";

import {
  Button,
  Card,
  CardBody,
  CardHeader,
  Field,
  Notice,
  Pill,
  Select,
  Textarea,
  WorkingModal,
} from "@/components/ui";
import { DrivePaperField } from "@/components/app/drive-paper";
import { ApiError, api, download } from "@/lib/api";
import { useAction, useApi } from "@/lib/hooks";
import type { MarkupOutcome, PaperCompare, PaperRoute, PaperVersion, RevisionState } from "@/lib/types";
import { formatDate } from "@/lib/utils";

const SEND_CHANNELS = [
  { value: "email", label: "Email" },
  { value: "drive_share", label: "Shared from Drive" },
  { value: "courier", label: "Courier" },
  { value: "other", label: "Other" },
];

const OUTCOME_LABELS: Record<string, string> = {
  accepted: "Accepted",
  rejected: "Rejected",
  reworded: "Reworded",
};

const OUTCOME_TONES: Record<string, "good" | "bad" | "warn"> = {
  accepted: "good",
  rejected: "bad",
  reworded: "warn",
};

function SideBadge({ version }: Readonly<{ version: PaperVersion }>) {
  return (
    <Pill tone={version.side === "counterparty" ? "warn" : "info"}>
      {version.side === "counterparty" ? "Counterparty" : "DSN"}
    </Pill>
  );
}

function reasonsOf(error: ApiError | null): string[] {
  if (!error) return [];
  return error.reasons.length ? error.reasons : [error.message];
}

function DraftNeeded({
  matterId,
  drafts,
  onChange,
}: Readonly<{ matterId: string; drafts: number; onChange: () => void }>) {
  const [file, setFile] = React.useState<File | null>(null);
  const [fileError, setFileError] = React.useState<string | null>(null);
  const input = React.useRef<HTMLInputElement>(null);
  const retry = useAction(() => api(`/matters/${matterId}/paper/from-request`, { method: "POST" }));
  const upload = useAction(async (chosen: File) => {
    const form = new FormData();
    form.append("file", chosen);
    await api(`/matters/${matterId}/paper`, { method: "POST", body: form });
  });

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!file) {
      setFileError("Choose their draft to add.");
      input.current?.focus();
      return;
    }
    if (!file.name.toLowerCase().endsWith(".docx")) {
      setFileError("Their draft has to be a Word file (.docx), because the review reads it clause by clause.");
      input.current?.focus();
      return;
    }
    setFileError(null);
    if ((await upload.run(file)) !== null) onChange();
  };

  const serverFileError = upload.error?.fieldErrors.file ?? null;

  return (
    <Notice tone="warn" title="Counterparty draft needed">
      <p className="text-sm">
        This request said the counterparty&apos;s draft would be used, and none is on the matter yet.
        Drafting and the playbook review wait until it is added.
      </p>
      <form className="mt-3 space-y-3" onSubmit={submit} noValidate>
        <Field label="Their draft" required error={fileError ?? serverFileError}>
          <input
            ref={input}
            type="file"
            accept=".docx"
            aria-invalid={Boolean(fileError ?? serverFileError)}
            onChange={(event) => {
              setFile(event.target.files?.[0] ?? null);
              setFileError(null);
            }}
            className="block text-sm"
          />
        </Field>
        <div className="flex flex-wrap items-center gap-2">
          <Button type="submit" variant="primary" loading={upload.busy}>
            Add their draft
          </Button>
          {drafts ? (
            <Button
              type="button"
              loading={retry.busy}
              onClick={async () => {
                if ((await retry.run()) !== null) onChange();
              }}
            >
              Try the requester&apos;s attachment again
            </Button>
          ) : null}
        </div>
        {upload.error && !serverFileError ? (
          <p className="text-sm text-destructive">{upload.error.message}</p>
        ) : null}
      </form>
      <div className="mt-3">
        <DrivePaperField matterId={matterId} label="Or fetch their draft from Google Drive" onDone={onChange} />
      </div>
    </Notice>
  );
}

function PlaybookPanel({
  matterId,
  route,
  onChange,
}: Readonly<{ matterId: string; route: PaperRoute; onChange: () => void }>) {
  const { playbook } = route;
  const [choice, setChoice] = React.useState(playbook.confirmed_id ?? "");
  const [reason, setReason] = React.useState("");
  const [errors, setErrors] = React.useState<Record<string, string>>({});
  const reasonRef = React.useRef<HTMLTextAreaElement>(null);
  const save = useAction(() =>
    api(`/matters/${matterId}/review-playbook`, {
      method: "PUT",
      body: { playbook_id: choice, reason },
    }),
  );
  const changed = choice !== (playbook.confirmed_id ?? "");

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    const problems: Record<string, string> = {};
    if (!choice) problems.playbook_id = "Choose a playbook.";
    const trimmed = reason.trim();
    if (trimmed.length < playbook.reason_min)
      problems.reason = `State why the playbook is changed, at least ${playbook.reason_min} characters.`;
    else if (trimmed.length > playbook.reason_limit)
      problems.reason = `Keep the reason to ${playbook.reason_limit} characters.`;
    setErrors(problems);
    if (problems.playbook_id) return document.getElementById(`playbook-${matterId}`)?.focus();
    if (problems.reason) return reasonRef.current?.focus();
    if ((await save.run()) !== null) {
      setReason("");
      onChange();
    } else if (save.error) {
      setErrors(save.error.fieldErrors);
    }
  };

  return (
    <form className="space-y-3" onSubmit={submit} noValidate>
      <div className="text-sm">
        <span className="text-muted-foreground">Review playbook: </span>
        <span className="font-medium">{playbook.confirmed_name ?? "None confirmed"}</span>
        {playbook.proposed_id && playbook.proposed_id !== playbook.confirmed_id ? (
          <span className="text-muted-foreground"> (proposed: {playbook.proposed_name})</span>
        ) : null}
        {playbook.change_reason ? (
          <p className="mt-1 text-xs text-muted-foreground">Changed because: {playbook.change_reason}</p>
        ) : null}
      </div>
      <Field label="Playbook for the review" error={errors.playbook_id}>
        <Select
          id={`playbook-${matterId}`}
          value={choice}
          aria-invalid={Boolean(errors.playbook_id)}
          onChange={(event) => setChoice(event.target.value)}
        >
          <option value="">Choose a playbook</option>
          {playbook.options.map((option) => (
            <option key={option.id} value={option.id}>
              {option.name} v{option.version}
              {option.subtype ? `, ${option.subtype}` : ""}
            </option>
          ))}
        </Select>
      </Field>
      {changed ? (
        <>
          <Field label="Why the playbook is changed" required error={errors.reason}>
            <Textarea
              ref={reasonRef}
              rows={2}
              maxLength={playbook.reason_limit}
              value={reason}
              aria-invalid={Boolean(errors.reason)}
              onChange={(event) => setReason(event.target.value)}
            />
          </Field>
          <div className="flex items-center gap-2">
            <Button type="submit" variant="primary" loading={save.busy}>
              Change the playbook
            </Button>
            {save.error && !Object.keys(save.error.fieldErrors).length ? (
              <span className="text-sm text-destructive">{save.error.message}</span>
            ) : null}
          </div>
        </>
      ) : null}
    </form>
  );
}

function Timeline({
  matterId,
  route,
  onChange,
}: Readonly<{ matterId: string; route: PaperRoute; onChange: () => void }>) {
  const create = useAction((id: string) =>
    api(`/documents/${id}/dsn-revision`, { method: "POST" }),
  );
  const latestCounterparty = [...route.versions].reverse().find((v) => v.side === "counterparty");
  const revised = route.versions.some((v) => v.revises_document_id === latestCounterparty?.id);
  return (
    <div className="space-y-2">
      <ol className="flex flex-wrap items-center gap-2 text-sm">
        {route.versions.map((version, index) => (
          <li key={version.id} className="flex items-center gap-2">
            {index ? <span aria-hidden className="text-muted-foreground">&rsaquo;</span> : null}
            <Link
              href={`/workspace/documents/${version.id}`}
              className="inline-flex items-center gap-1.5 rounded-md border px-2 py-1 no-underline hover:bg-muted"
            >
              <SideBadge version={version} />
              <span className="font-medium">v{version.version}</span>
              {version.sent_at ? <Pill tone="good">Sent</Pill> : null}
            </Link>
          </li>
        ))}
      </ol>
      {latestCounterparty && !revised ? (
        <div className="flex flex-wrap items-center gap-2">
          <Button
            loading={create.busy}
            onClick={async () => {
              if ((await create.run(latestCounterparty.id)) !== null) onChange();
            }}
          >
            Create DSN revision of {latestCounterparty.label}
          </Button>
          {create.error ? (
            <span className="text-sm text-destructive">{create.error.message}</span>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function Compare({ matterId, versions }: Readonly<{ matterId: string; versions: PaperVersion[] }>) {
  const [from, setFrom] = React.useState(versions.at(-2)?.id ?? "");
  const [to, setTo] = React.useState(versions.at(-1)?.id ?? "");
  const [error, setError] = React.useState<string | null>(null);
  const [result, setResult] = React.useState<PaperCompare | null>(null);
  const run = useAction(() =>
    api<PaperCompare>(`/matters/${matterId}/compare?from_id=${from}&to_id=${to}`),
  );
  if (versions.length < 2) return null;

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!from || !to || from === to) {
      setError("Choose two different versions to compare.");
      return;
    }
    setError(null);
    setResult(await run.run());
  };

  return (
    <form className="space-y-3" onSubmit={submit} noValidate>
      <div className="grid gap-3 sm:grid-cols-[1fr_1fr_auto] sm:items-end">
        <Field label="From">
          <Select value={from} onChange={(event) => setFrom(event.target.value)}>
            {versions.map((v) => (
              <option key={v.id} value={v.id}>
                {v.label}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="To">
          <Select value={to} onChange={(event) => setTo(event.target.value)}>
            {versions.map((v) => (
              <option key={v.id} value={v.id}>
                {v.label}
              </option>
            ))}
          </Select>
        </Field>
        <Button type="submit" loading={run.busy}>
          Compare
        </Button>
      </div>
      {error || run.error ? (
        <p className="text-sm text-destructive">{error ?? run.error?.message}</p>
      ) : null}
      {result ? (
        result.changes.length ? (
          <ul className="space-y-2 text-sm">
            {result.changes.map((change, index) => (
              <li key={`${change.position}-${index}`} className="rounded-md border p-2.5">
                <div className="mb-1 flex items-center gap-2 text-xs text-muted-foreground">
                  <Pill tone={change.kind === "removed" ? "bad" : change.kind === "added" ? "good" : "warn"}>
                    {change.kind}
                  </Pill>
                  {change.where ?? `Paragraph ${change.position}`}
                </div>
                {change.before ? (
                  <p className="text-destructive line-through decoration-destructive/60">{change.before}</p>
                ) : null}
                {change.after ? <p className="text-foreground">{change.after}</p> : null}
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-muted-foreground">
            No wording differs between {result.from_label} and {result.to_label}.
          </p>
        )
      ) : null}
    </form>
  );
}

function RevisionCard({
  matterId,
  revision,
  onChange,
}: Readonly<{ matterId: string; revision: RevisionState; onChange: () => void }>) {
  const [how, setHow] = React.useState("");
  const [howError, setHowError] = React.useState<string | null>(null);
  const routeIt = useAction(() =>
    api(`/matters/${matterId}/approvals`, {
      method: "POST",
      body: { document_id: revision.document_id },
    }),
  );
  const fetchCopy = useAction(() =>
    download(`/documents/${revision.document_id}/counterparty-copy`, `${revision.label} for the counterparty.docx`),
  );
  const markSent = useAction(() =>
    api(`/documents/${revision.document_id}/mark-sent`, { method: "POST", body: { how } }),
  );
  const { resolution } = revision;

  const submitSent = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!how) {
      setHowError("Choose how it was sent.");
      document.getElementById(`sent-how-${revision.document_id}`)?.focus();
      return;
    }
    setHowError(null);
    if ((await markSent.run()) !== null) onChange();
  };

  return (
    <div className="space-y-3 rounded-lg border p-3.5">
      <div className="flex flex-wrap items-center gap-2">
        <Pill tone="info">DSN</Pill>
        <span className="font-medium">{revision.label}</span>
        <span className="text-sm text-muted-foreground">revises {revision.base_label}</span>
        {revision.approval_open ? <Pill tone="info">In approval</Pill> : null}
        {revision.sent_at ? (
          <Pill tone="good">
            Sent {formatDate(revision.sent_at)} by {revision.sent_how?.replace("_", " ")}
          </Pill>
        ) : null}
      </div>
      <div className="text-sm">
        Findings resolved:{" "}
        <span className="font-medium">
          {resolution.resolved} of {resolution.total}
        </span>{" "}
        on {resolution.base_label}.{" "}
        <Link href="/workspace/review">Open the review</Link>
      </div>
      {revision.blocks.length ? (
        <Notice tone="warn" title="What blocks routing for approval">
          <ul className="list-disc space-y-1 pl-5 text-sm">
            {revision.blocks.map((block) => (
              <li key={block}>{block}</li>
            ))}
          </ul>
        </Notice>
      ) : null}
      <div className="flex flex-wrap items-center gap-2">
        <Button
          variant="primary"
          disabled={revision.blocks.length > 0 || revision.approval_open}
          loading={routeIt.busy}
          onClick={async () => {
            if ((await routeIt.run()) !== null) onChange();
          }}
        >
          Route for approval
        </Button>
        {revision.blocks.length ? (
          <span className="text-xs text-muted-foreground">
            Clear the {revision.blocks.length} item{revision.blocks.length === 1 ? "" : "s"} above first.
          </span>
        ) : null}
      </div>
      {routeIt.error ? (
        <ul className="list-disc space-y-1 pl-5 text-sm text-destructive">
          {reasonsOf(routeIt.error).map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      ) : null}
      <div className="space-y-2 border-t pt-3">
        <div className="text-sm font-medium">Copy for the counterparty</div>
        {revision.copy_problems.length ? (
          <ul className="list-disc space-y-1 pl-5 text-sm text-destructive">
            {revision.copy_problems.map((problem) => (
              <li key={problem}>{problem}</li>
            ))}
          </ul>
        ) : null}
        <form className="flex flex-wrap items-end gap-2" onSubmit={submitSent} noValidate>
          <Button
            type="button"
            disabled={!revision.copy_ready}
            loading={fetchCopy.busy}
            onClick={() => void fetchCopy.run()}
          >
            Download the cleaned copy
          </Button>
          <Field label="How it was sent" error={howError ?? markSent.error?.message}>
            <Select
              id={`sent-how-${revision.document_id}`}
              value={how}
              aria-invalid={Boolean(howError)}
              onChange={(event) => setHow(event.target.value)}
            >
              <option value="">Choose</option>
              {SEND_CHANNELS.map((channel) => (
                <option key={channel.value} value={channel.value}>
                  {channel.label}
                </option>
              ))}
            </Select>
          </Field>
          <Button type="submit" disabled={!revision.copy_ready} loading={markSent.busy}>
            Mark as sent
          </Button>
        </form>
        {fetchCopy.error ? (
          <ul className="list-disc space-y-1 pl-5 text-sm text-destructive">
            {reasonsOf(fetchCopy.error).map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        ) : null}
      </div>
    </div>
  );
}

function OutcomeRow({ outcome, onChange }: Readonly<{ outcome: MarkupOutcome; onChange: () => void }>) {
  const [value, setValue] = React.useState<string>(outcome.confirmed ?? outcome.proposed);
  const [reason, setReason] = React.useState("");
  const [error, setError] = React.useState<string | null>(null);
  const reasonRef = React.useRef<HTMLTextAreaElement>(null);
  const confirm = useAction(() =>
    api(`/markup-outcomes/${outcome.id}/confirm`, {
      method: "POST",
      body: { outcome: value, reason: reason.trim() || null },
    }),
  );
  const changed = value !== outcome.proposed;

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (changed && reason.trim().length < 10) {
      setError("Give a reason of at least 10 characters when you change the outcome.");
      reasonRef.current?.focus();
      return;
    }
    setError(null);
    if ((await confirm.run()) !== null) onChange();
  };

  return (
    <li className="space-y-2 rounded-md border p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">Markup {outcome.position}</span>
        <span className="text-muted-foreground">{outcome.location ?? "Location not found"}</span>
        <Pill tone={OUTCOME_TONES[outcome.proposed]}>
          {outcome.confirmed ? "Confirmed" : "Proposed"}: {OUTCOME_LABELS[outcome.confirmed ?? outcome.proposed]}
        </Pill>
        {outcome.confirmed_by_name ? (
          <span className="text-xs text-muted-foreground">
            by {outcome.confirmed_by_name}, {outcome.confirmed_at ? formatDate(outcome.confirmed_at) : ""}
          </span>
        ) : null}
      </div>
      <div className="grid gap-2 sm:grid-cols-2">
        <div>
          <div className="text-xs text-muted-foreground">Our markup</div>
          <p>{outcome.dsn_text ?? "(removed)"}</p>
        </div>
        <div>
          <div className="text-xs text-muted-foreground">Their next version</div>
          <p>{outcome.their_text ?? "(not present)"}</p>
        </div>
      </div>
      {outcome.rationale ? <p className="text-xs text-muted-foreground">{outcome.rationale}</p> : null}
      {outcome.confirmed ? null : (
        <form className="space-y-2" onSubmit={submit} noValidate>
          <div className="flex flex-wrap items-end gap-2">
            <Field label="Outcome">
              <Select value={value} onChange={(event) => setValue(event.target.value)}>
                {Object.entries(OUTCOME_LABELS).map(([key, label]) => (
                  <option key={key} value={key}>
                    {label}
                  </option>
                ))}
              </Select>
            </Field>
            <Button type="submit" variant="primary" loading={confirm.busy}>
              Confirm
            </Button>
          </div>
          {changed ? (
            <Field label="Why the proposal is changed" required error={error ?? confirm.error?.fieldErrors.reason}>
              <Textarea
                ref={reasonRef}
                rows={2}
                maxLength={2000}
                value={reason}
                aria-invalid={Boolean(error)}
                onChange={(event) => setReason(event.target.value)}
              />
            </Field>
          ) : null}
          {confirm.error && !confirm.error.fieldErrors.reason ? (
            <p className="text-destructive">{confirm.error.message}</p>
          ) : null}
        </form>
      )}
    </li>
  );
}

function MarkupResponse({
  matterId,
  route,
  onChange,
}: Readonly<{ matterId: string; route: PaperRoute; onChange: () => void }>) {
  const run = useAction(() => api(`/matters/${matterId}/markup-response`, { method: "POST" }));
  const pending = route.pending_response;
  if (!pending) return null;
  const response = route.response;
  const confirmed = response?.outcomes.filter((o) => o.confirmed).length ?? 0;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span>
          What {pending.answer_label} did with the markups in {pending.revision_label}
        </span>
        <Button
          size="sm"
          loading={run.busy}
          onClick={async () => {
            if ((await run.run()) !== null) onChange();
          }}
        >
          {response ? "Run again" : "Run the agent"}
        </Button>
      </div>
      <WorkingModal
        open={run.busy}
        title="Reading their response"
        steps={[
          { label: "Listing each DSN markup", after: 0 },
          { label: "Agent comparing their next version", after: 2 },
          { label: "Checking the answer covers every markup", after: 8 },
        ]}
      />
      {run.error ? <p className="text-sm text-destructive">{run.error.message}</p> : null}
      {response?.status === "failed" ? (
        <Notice tone="bad" title="The agent could not run">
          <p className="text-sm">{response.error}</p>
          <p className="mt-1 text-xs text-muted-foreground">
            Nothing is blocked by this. Retry, or compare the versions above by hand.
          </p>
        </Notice>
      ) : null}
      {response?.status === "ok" ? (
        <>
          <p className="text-xs text-muted-foreground">
            {confirmed} of {response.outcomes.length} confirmed. Model {response.model ?? "unknown"},{" "}
            {response.prompt_version}, {(response.latency_ms / 1000).toFixed(1)} s.
          </p>
          {response.outcomes.length ? (
            <ul className="space-y-2">
              {response.outcomes.map((outcome) => (
                <OutcomeRow key={outcome.id} outcome={outcome} onChange={onChange} />
              ))}
            </ul>
          ) : (
            <p className="text-sm text-muted-foreground">The DSN revision carried no markups.</p>
          )}
        </>
      ) : null}
    </div>
  );
}

export function CounterpartyRoute({
  matterId,
  canAct,
  onChange,
}: Readonly<{ matterId: string; canAct: boolean; onChange?: () => void }>) {
  const route = useApi<PaperRoute>(canAct ? `/matters/${matterId}/paper-route` : null, [matterId]);
  const reload = React.useCallback(() => {
    route.reload();
    onChange?.();
  }, [route, onChange]);
  const data = route.data;
  if (!canAct || !data || !data.paper_matter) return null;

  return (
    <Card>
      <CardHeader
        title="Counterparty paper"
        subtitle="Their versions and ours, in order. Only a DSN revision is routed for approval."
      />
      <CardBody className="space-y-5">
        {data.draft_needed ? (
          <DraftNeeded matterId={matterId} drafts={data.request_drafts} onChange={reload} />
        ) : null}
        <PlaybookPanel key={data.playbook.confirmed_id ?? "none"} matterId={matterId} route={data} onChange={reload} />
        {data.versions.length ? <Timeline matterId={matterId} route={data} onChange={reload} /> : null}
        <Compare key={data.versions.length} matterId={matterId} versions={data.versions} />
        {data.revisions.length ? (
          <div className="space-y-3">
            {data.revisions.map((revision) => (
              <RevisionCard key={revision.document_id} matterId={matterId} revision={revision} onChange={reload} />
            ))}
          </div>
        ) : null}
        <MarkupResponse matterId={matterId} route={data} onChange={reload} />
      </CardBody>
    </Card>
  );
}
