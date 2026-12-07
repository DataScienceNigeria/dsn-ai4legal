"use client";

import Link from "next/link";
import * as React from "react";

import { Icon } from "@/components/app/icons";
import { useRoles } from "@/components/app/session";
import { Button, Field, Input, Mono, Modal, Pill, Textarea } from "@/components/ui";
import { api, ApiError, postForm, type TemplateProblem } from "@/lib/api";
import type { OpenDraft } from "@/lib/types";
import { cn, formatDate } from "@/lib/utils";

export const REASON_MIN = 3;
export const REASON_MAX = 500;
export const SUMMARY_MAX = 1000;
const WORDING_MAX = 20000;
const POSITION_MAX = 4000;

export function reasonProblem(value: string): string | null {
  const text = value.trim();
  if (text.length < REASON_MIN) return `Say why, at least ${REASON_MIN} characters.`;
  if (text.length > REASON_MAX) return `Keep the reason to ${REASON_MAX} characters.`;
  return null;
}

export function summaryProblem(value: string): string | null {
  const text = value.trim();
  if (!text) return "Say what changes and why.";
  if (text.length > SUMMARY_MAX) return `Keep the summary to ${SUMMARY_MAX} characters.`;
  return null;
}

function focusFirst(ids: (string | false)[]) {
  const id = ids.find(Boolean);
  if (id) document.getElementById(id)?.focus();
}

function viewHref(draft: OpenDraft): string {
  return draft.kind === "template" ? `${draft.href}?mode=draft` : draft.href;
}

export function OpenProposalCard({
  draft,
  onChanged,
  onReplace,
}: Readonly<{
  draft: OpenDraft;
  onChanged: () => void;
  onReplace: () => void;
}>) {
  const [adding, setAdding] = React.useState(false);
  const [withdrawing, setWithdrawing] = React.useState(false);
  const [confirmReplace, setConfirmReplace] = React.useState(false);

  return (
    <div className="space-y-3 rounded-lg border border-warning/40 bg-warning/10 p-4" data-testid="open-proposal">
      <div className="flex flex-wrap items-center gap-2">
        <Mono>{draft.reference}</Mono>
        <Pill tone="warn">Open proposal</Pill>
        {draft.yours ? <Pill tone="neutral">Yours</Pill> : null}
      </div>
      <dl className="grid gap-x-4 gap-y-1.5 text-sm sm:grid-cols-[10rem_1fr]">
        <dt className="text-muted-foreground">Proposed by</dt>
        <dd>{draft.proposed_by ?? "Not recorded"}</dd>
        <dt className="text-muted-foreground">Opened</dt>
        <dd>{formatDate(draft.created_at)}</dd>
        <dt className="text-muted-foreground">Changes the version</dt>
        <dd>{draft.base_reference ? <Mono>{draft.base_reference}</Mono> : "None yet, this is the first version"}</dd>
        <dt className="text-muted-foreground">What it changes</dt>
        <dd className="whitespace-pre-line">{draft.change_summary || "No summary was given."}</dd>
      </dl>
      <div className="flex flex-wrap gap-2 pt-1">
        <Link
          href={viewHref(draft)}
          className="inline-flex h-8 items-center gap-1.5 rounded-md border border-border bg-card px-3 text-xs font-medium hover:bg-muted"
        >
          <Icon name="templates" className="h-4 w-4" />
          View
        </Link>
        {draft.can_add ? (
          <Button size="sm" variant="primary" onClick={() => setAdding(true)}>
            <Icon name="plus" className="h-4 w-4" />
            Add my change
          </Button>
        ) : null}
        {draft.can_withdraw ? (
          <Button size="sm" variant="destructive" onClick={() => setWithdrawing(true)}>
            <Icon name="trash" className="h-4 w-4" />
            Withdraw
          </Button>
        ) : null}
        {draft.can_replace ? (
          <Button size="sm" variant="destructive" onClick={() => setConfirmReplace(true)}>
            <Icon name="rename" className="h-4 w-4" />
            Replace with a new proposal
          </Button>
        ) : null}
      </div>
      {!draft.can_withdraw && !draft.can_replace ? (
        <p className="text-xs text-muted-foreground">
          Only {draft.proposed_by ?? "the proposer"}, Head of Legal or an admin can withdraw it.
        </p>
      ) : null}

      {draft.kind === "template" ? (
        <AddToTemplateDraft
          open={adding}
          draft={draft}
          onClose={() => setAdding(false)}
          onDone={() => {
            setAdding(false);
            onChanged();
          }}
        />
      ) : (
        <AddToClauseDraft
          open={adding}
          draft={draft}
          onClose={() => setAdding(false)}
          onDone={() => {
            setAdding(false);
            onChanged();
          }}
        />
      )}
      <WithdrawDialog
        open={withdrawing}
        reference={draft.reference}
        proposer={draft.proposed_by}
        needsReason={draft.withdraw_needs_reason}
        onClose={() => setWithdrawing(false)}
        onDone={() => {
          setWithdrawing(false);
          onChanged();
        }}
      />
      <Modal
        open={confirmReplace}
        title={`Replace ${draft.reference}?`}
        subtitle="The open proposal is closed as superseded and kept on the record. You write the new proposal next, with the reason for replacing it. The proposer is told."
        width="sm"
        onClose={() => setConfirmReplace(false)}
        footer={
          <>
            <Button onClick={() => setConfirmReplace(false)}>Cancel</Button>
            <Button
              variant="destructive"
              onClick={() => {
                setConfirmReplace(false);
                onReplace();
              }}
            >
              Write the replacement
            </Button>
          </>
        }
      >
        <p className="text-sm">Nothing changes until you submit the new proposal.</p>
      </Modal>
    </div>
  );
}

export function WithdrawDialog({
  open,
  reference,
  proposer,
  needsReason,
  onClose,
  onDone,
}: Readonly<{
  open: boolean;
  reference: string;
  proposer: string | null;
  needsReason: boolean;
  onClose: () => void;
  onDone: () => void;
}>) {
  const [reason, setReason] = React.useState("");
  const [fieldError, setFieldError] = React.useState<string | null>(null);
  const [formError, setFormError] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);
  const fieldId = React.useId();

  React.useEffect(() => {
    if (!open) return;
    setReason("");
    setFieldError(null);
    setFormError(null);
  }, [open]);

  const confirm = async () => {
    setFormError(null);
    if (needsReason) {
      const problem = reasonProblem(reason);
      setFieldError(problem);
      if (problem) {
        document.getElementById(fieldId)?.focus();
        return;
      }
    }
    setBusy(true);
    try {
      await api(`/versions/${reference}/reject`, {
        method: "POST",
        body: needsReason ? { reason: reason.trim() } : {},
      });
      onDone();
    } catch (exception) {
      if (exception instanceof ApiError && exception.fieldErrors.reason) {
        setFieldError(exception.fieldErrors.reason);
        document.getElementById(fieldId)?.focus();
      } else {
        setFormError(exception instanceof ApiError ? exception.message : "The proposal could not be withdrawn.");
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open={open}
      title={`Withdraw ${reference}?`}
      subtitle={
        needsReason
          ? `This proposal is ${proposer ?? "someone else"}'s. It is closed and kept on the record, and they are told why.`
          : "The proposal is closed and kept on the record. The version in force is unchanged."
      }
      width="sm"
      dismissible={!busy}
      onClose={onClose}
      footer={
        <div className="flex w-full flex-wrap items-center justify-end gap-2">
          {formError ? (
            <span role="alert" className="mr-auto text-xs text-destructive">
              {formError}
            </span>
          ) : null}
          <Button onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button variant="destructive" loading={busy} onClick={() => void confirm()}>
            Withdraw it
          </Button>
        </div>
      }
    >
      {needsReason ? (
        <Field
          label="Reason"
          required
          hint={`Recorded on the audit trail and sent to the proposer. ${REASON_MIN} to ${REASON_MAX} characters.`}
          error={fieldError}
        >
          <Textarea
            id={fieldId}
            rows={3}
            maxLength={REASON_MAX + 50}
            value={reason}
            aria-invalid={Boolean(fieldError)}
            onChange={(event) => {
              setReason(event.target.value);
              if (fieldError) setFieldError(reasonProblem(event.target.value));
            }}
          />
        </Field>
      ) : (
        <p className="text-sm">The version in force is unchanged.</p>
      )}
    </Modal>
  );
}

function AddToClauseDraft({
  open,
  draft,
  onClose,
  onDone,
}: Readonly<{ open: boolean; draft: OpenDraft; onClose: () => void; onDone: () => void }>) {
  const variant = draft.kind === "variant";
  const [summary, setSummary] = React.useState("");
  const [wording, setWording] = React.useState("");
  const [unacceptable, setUnacceptable] = React.useState("");
  const [errors, setErrors] = React.useState<Record<string, string>>({});
  const [formError, setFormError] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);
  const ids = {
    summary: React.useId(),
    wording: React.useId(),
    unacceptable: React.useId(),
  };

  React.useEffect(() => {
    if (!open) return;
    setSummary("");
    setWording((variant ? draft.wording?.standard_position : draft.wording?.house_position) ?? "");
    setUnacceptable(draft.wording?.unacceptable_position ?? "");
    setErrors({});
    setFormError(null);
  }, [open, draft, variant]);

  const wordingField = variant ? "standard_position" : "house_position";
  const wordingLimit = variant ? POSITION_MAX : WORDING_MAX;

  const check = (): Record<string, string> => {
    const found: Record<string, string> = {};
    const summaryError = summaryProblem(summary);
    if (summaryError) found.change_summary = summaryError;
    if (!variant && !wording.trim()) found[wordingField] = "The wording cannot be empty.";
    else if (wording.length > wordingLimit)
      found[wordingField] = `This is ${wording.length} characters; the limit is ${wordingLimit}.`;
    if (unacceptable.length > POSITION_MAX)
      found.unacceptable_position = `This is ${unacceptable.length} characters; the limit is ${POSITION_MAX}.`;
    return found;
  };

  const focusErrors = (found: Record<string, string>) =>
    focusFirst([
      Boolean(found.change_summary) && ids.summary,
      Boolean(found[wordingField]) && ids.wording,
      Boolean(found.unacceptable_position) && ids.unacceptable,
    ]);

  const save = async () => {
    setFormError(null);
    const found = check();
    setErrors(found);
    if (Object.keys(found).length) {
      focusErrors(found);
      return;
    }
    setBusy(true);
    try {
      await api(`/versions/${draft.reference}/draft`, {
        method: "PUT",
        body: {
          change_summary: summary.trim(),
          [wordingField]: wording,
          unacceptable_position: unacceptable || null,
        },
      });
      onDone();
    } catch (exception) {
      if (exception instanceof ApiError && Object.keys(exception.fieldErrors).length) {
        setErrors(exception.fieldErrors);
        focusErrors(exception.fieldErrors);
      }
      setFormError(exception instanceof ApiError ? exception.message : "Your change could not be added.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open={open}
      title={`Add your change to ${draft.reference}`}
      subtitle={`The proposal stays ${draft.proposed_by ?? "the proposer"}'s. Your note is added to its summary under your name, and they are told.`}
      width="lg"
      dismissible={!busy}
      onClose={onClose}
      footer={
        <div className="flex w-full flex-wrap items-center justify-end gap-2">
          {formError ? (
            <span role="alert" className="mr-auto text-xs text-destructive">
              {formError}
            </span>
          ) : null}
          <Button onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button variant="primary" loading={busy} onClick={() => void save()}>
            Add my change
          </Button>
        </div>
      }
    >
      <div className="space-y-4">
        <Field label="What you are changing and why" required error={errors.change_summary}>
          <Textarea
            id={ids.summary}
            rows={2}
            maxLength={SUMMARY_MAX + 50}
            value={summary}
            aria-invalid={Boolean(errors.change_summary)}
            onChange={(event) => setSummary(event.target.value)}
          />
        </Field>
        <Field
          label={variant ? "Standard position" : "House position"}
          required={!variant}
          hint="Starts from the wording already on the proposal."
          error={errors[wordingField]}
        >
          <Textarea
            id={ids.wording}
            rows={8}
            value={wording}
            aria-invalid={Boolean(errors[wordingField])}
            onChange={(event) => setWording(event.target.value)}
          />
        </Field>
        <Field label="Unacceptable position" error={errors.unacceptable_position}>
          <Textarea
            id={ids.unacceptable}
            rows={3}
            value={unacceptable}
            aria-invalid={Boolean(errors.unacceptable_position)}
            onChange={(event) => setUnacceptable(event.target.value)}
          />
        </Field>
      </div>
    </Modal>
  );
}

function AddToTemplateDraft({
  open,
  draft,
  onClose,
  onDone,
}: Readonly<{ open: boolean; draft: OpenDraft; onClose: () => void; onDone: () => void }>) {
  const [summary, setSummary] = React.useState("");
  const [file, setFile] = React.useState<File | null>(null);
  const [errors, setErrors] = React.useState<Record<string, string>>({});
  const [problems, setProblems] = React.useState<TemplateProblem[]>([]);
  const [formError, setFormError] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);
  const ids = { summary: React.useId(), file: React.useId() };

  React.useEffect(() => {
    if (!open) return;
    setSummary("");
    setFile(null);
    setErrors({});
    setProblems([]);
    setFormError(null);
  }, [open]);

  const save = async () => {
    setFormError(null);
    setProblems([]);
    const found: Record<string, string> = {};
    const summaryError = summaryProblem(summary);
    if (summaryError) found.change_summary = summaryError;
    if (!file) found.file = "Choose the revised Word file.";
    else if (!file.name.toLowerCase().endsWith(".docx")) found.file = "Upload a Word .docx file.";
    setErrors(found);
    if (Object.keys(found).length || !file) {
      focusFirst([Boolean(found.change_summary) && ids.summary, Boolean(found.file) && ids.file]);
      return;
    }
    const form = new FormData();
    form.append("file", file);
    form.append("change_summary", summary.trim());
    setBusy(true);
    try {
      await postForm(`/templates/${draft.code}/source`, form, "PUT");
      onDone();
    } catch (exception) {
      if (exception instanceof ApiError) {
        setErrors(exception.fieldErrors);
        setProblems(exception.problems);
        setFormError(exception.message);
        focusFirst([
          Boolean(exception.fieldErrors.change_summary) && ids.summary,
          Boolean(exception.fieldErrors.file) && ids.file,
        ]);
      } else {
        setFormError("The file could not be uploaded.");
      }
    } finally {
      setBusy(false);
    }
  };

  const blocking = problems.filter((problem) => problem.severity === "error");

  return (
    <Modal
      open={open}
      title={`Add your change to ${draft.reference}`}
      subtitle="Upload the revised Word file. It is checked before it is saved; a file that would not generate correctly is refused with each problem listed."
      width="lg"
      dismissible={!busy}
      onClose={onClose}
      footer={
        <div className="flex w-full flex-wrap items-center justify-end gap-2">
          {formError && !blocking.length ? (
            <span role="alert" className="mr-auto text-xs text-destructive">
              {formError}
            </span>
          ) : null}
          <Button onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button variant="primary" loading={busy} onClick={() => void save()}>
            Upload and add
          </Button>
        </div>
      }
    >
      <div className="space-y-4">
        <Field label="What you are changing and why" required error={errors.change_summary}>
          <Textarea
            id={ids.summary}
            rows={2}
            maxLength={SUMMARY_MAX + 50}
            value={summary}
            aria-invalid={Boolean(errors.change_summary)}
            onChange={(event) => setSummary(event.target.value)}
          />
        </Field>
        <Field label="Revised Word file" required hint="A .docx file." error={errors.file}>
          <Input
            id={ids.file}
            type="file"
            accept=".docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            aria-invalid={Boolean(errors.file)}
            onChange={(event) => setFile(event.target.files?.[0] ?? null)}
          />
        </Field>
        {blocking.length ? (
          <div
            role="alert"
            className="rounded-md border border-destructive/50 bg-destructive/10 p-3 text-sm"
            data-testid="upload-problems"
          >
            <p className="font-medium text-destructive">{formError}</p>
            <ul className="mt-2 max-h-64 space-y-2 overflow-y-auto">
              {problems.map((problem, index) => (
                <li
                  key={`${problem.location}-${index}`}
                  className={cn(problem.severity === "error" ? "text-destructive" : "text-warning")}
                >
                  <span className="font-medium">{problem.location}:</span> {problem.message}
                  {problem.excerpt ? (
                    <span className="block truncate text-xs text-muted-foreground">{problem.excerpt}</span>
                  ) : null}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </div>
    </Modal>
  );
}

export function useOpenDraft(kind: OpenDraft["kind"], code: string, enabled: boolean) {
  const { has } = useRoles();
  const allowed = enabled && has("counsel", "head_of_legal", "admin");
  const [state, setState] = React.useState<{ draft: OpenDraft | null; loading: boolean }>({
    draft: null,
    loading: allowed,
  });
  const [nonce, setNonce] = React.useState(0);
  React.useEffect(() => {
    if (!allowed) return;
    let cancelled = false;
    setState((previous) => ({ ...previous, loading: true }));
    api<OpenDraft | null>(`/library/${kind}/${code}/open-draft`)
      .then((draft) => !cancelled && setState({ draft, loading: false }))
      .catch(() => !cancelled && setState({ draft: null, loading: false }));
    return () => {
      cancelled = true;
    };
  }, [allowed, kind, code, nonce]);
  return { ...state, reload: () => setNonce((value) => value + 1) };
}
