"use client";

import * as React from "react";

import { Icon } from "@/components/app/icons";
import { OpenProposalCard, reasonProblem, WithdrawDialog } from "@/components/app/open-proposal";
import { StepUpGate } from "@/components/app/step-up";
import { useRoles, useSession } from "@/components/app/session";
import { WordViewer } from "@/components/app/word-viewer";
import {
  Button,
  Card,
  CardBody,
  CardHeader,
  Confirm,
  DataState,
  Empty,
  Field,
  Input,
  Modal,
  Mono,
  Pill,
  Refusal,
  Select,
  Textarea,
} from "@/components/ui";
import { api, ApiError, download, postForm, type TemplateProblem } from "@/lib/api";
import { useAction, useApi } from "@/lib/hooks";
import type { Clause, Fallback, OpenDraft, Playbook, RequiredClause, UserRow } from "@/lib/types";
import { cn, formatDate, titleCase } from "@/lib/utils";

const AUTHORITIES = ["house", "fallback_1", "fallback_2", "fallback_3", "outside"];

type DiffLine = { kind: string; text: string };
type Diff = { from_reference: string; to_reference: string; lines: DiffLine[] };

type Candidate = {
  number: string;
  heading: string;
  text: string;
  proposed_category: string | null;
  confidence: number;
  decision: string;
  created_version?: string;
};

/*
  A proposal never edits a version in place. It creates a draft that carries
  the change summary, and the draft only becomes house position when the head
  of legal publishes it after a fresh authentication.
*/
export function ProposeVersion({
  kind,
  code,
  current,
  onDone,
  variant = "dark",
  replace = null,
  onClosed,
}: Readonly<{
  kind: "clause" | "variant" | "template";
  code: string;
  current: {
    house_position?: string;
    standard_position?: string | null;
    unacceptable_position?: string | null;
    fallbacks?: Fallback[];
  } | null;
  onDone: () => void;
  /* "default" inside a More menu, which takes away a button's fill: the dark
     variant's light text was left on the menu's light panel. */
  variant?: "dark" | "default";
  replace?: string | null;
  onClosed?: () => void;
}>) {
  const [open, setOpen] = React.useState(false);
  const [summary, setSummary] = React.useState("");
  const [housePosition, setHousePosition] = React.useState("");
  const [standardPosition, setStandardPosition] = React.useState("");
  const [unacceptable, setUnacceptable] = React.useState("");
  const [fallbacks, setFallbacks] = React.useState<(Fallback & { id: string })[]>([]);
  const [effective, setEffective] = React.useState("");
  const [review, setReview] = React.useState("");
  const [replacing, setReplacing] = React.useState<string | null>(null);
  const [replaceReason, setReplaceReason] = React.useState("");
  const [replaceError, setReplaceError] = React.useState<string | null>(null);
  const [raced, setRaced] = React.useState<OpenDraft | null>(null);
  const replaceId = React.useId();
  const existing = useApi<OpenDraft | null>(
    open ? `/library/${kind}/${code}/open-draft` : null,
    [open, kind, code],
  );
  const draft = raced ?? existing.data;
  const showDraft = Boolean(draft) && replacing !== draft?.reference;

  React.useEffect(() => {
    if (!replace) return;
    setReplacing(replace);
    setOpen(true);
  }, [replace]);

  const close = () => {
    onClosed?.();
    setOpen(false);
    setReplacing(null);
    setReplaceReason("");
    setReplaceError(null);
    setRaced(null);
  };

  React.useEffect(() => {
    if (!open) return;
    setHousePosition(current?.house_position ?? "");
    setStandardPosition(current?.standard_position ?? "");
    setUnacceptable(current?.unacceptable_position ?? "");
    setFallbacks(
      (current?.fallbacks ?? []).map((fallback) => ({
        ...fallback,
        id: crypto.randomUUID(),
      })),
    );
  }, [open, current]);

  const propose = useAction(async () => {
    const path = {
      clause: `/clauses/${code}/versions`,
      variant: `/clause-variants/${code}/versions`,
      template: `/templates/${code}/versions`,
    }[kind];
    if (replacing) {
      const problem = reasonProblem(replaceReason);
      setReplaceError(problem);
      if (problem) {
        document.getElementById(replaceId)?.focus();
        return;
      }
    }
    try {
      await api(path, {
        method: "POST",
        body: {
          change_summary: summary,
          replaces: replacing ?? undefined,
          replace_reason: replacing ? replaceReason.trim() : undefined,
        house_position: housePosition || undefined,
        standard_position: kind === "variant" ? standardPosition || undefined : undefined,
        unacceptable_position: unacceptable || undefined,
        fallbacks: fallbacks.length ? fallbacks : undefined,
          effective_date: effective || undefined,
          review_date: review || undefined,
        },
      });
    } catch (exception) {
      if (exception instanceof ApiError && exception.problem.open_draft) {
        setRaced(exception.problem.open_draft as OpenDraft);
        setReplacing(null);
        return;
      }
      if (exception instanceof ApiError && exception.fieldErrors.replace_reason) {
        setReplaceError(exception.fieldErrors.replace_reason);
      }
      throw exception;
    }
    onDone();
    close();
    setSummary("");
  });

  const updateFallback = (index: number, key: keyof Fallback, value: string) =>
    setFallbacks((previous) =>
      previous.map((fallback, position) =>
        position === index ? { ...fallback, [key]: value } : fallback,
      ),
    );

  return (
    <>
      {replace ? null : (
        <Button size="sm" variant={variant} onClick={() => setOpen(true)}>
          <Icon name="rename" className="h-4 w-4" />
          Propose a change
        </Button>
      )}
      <Modal
        open={open && showDraft && Boolean(draft)}
        title="A proposal is already open"
        subtitle="Only one proposal can be open at a time. Add your change to it, withdraw it, or replace it."
        width="lg"
        onClose={close}
        footer={<Button onClick={close}>Close</Button>}
      >
        {draft ? (
          <OpenProposalCard
            draft={draft}
            onChanged={() => {
              setRaced(null);
              existing.reload();
              onDone();
            }}
            onReplace={() => {
              setReplacing(draft.reference);
              setReplaceError(null);
            }}
          />
        ) : null}
      </Modal>
      <Modal
        open={open && !showDraft && !existing.loading}
        title={
          replacing
            ? `Replace ${replacing} with a new proposal`
            : `Propose a new ${kind === "template" ? "template" : "clause"} version`
        }
        subtitle="This creates a draft. It is not house position and cannot generate anything until it is published."
        width="lg"
        onClose={close}
        footer={
          <>
            <Button onClick={close}>Cancel</Button>
            <Button
              variant="primary"
              disabled={summary.trim().length < 10 || propose.busy}
              onClick={() => void propose.run()}
            >
              Create the draft
            </Button>
          </>
        }
      >
        {replacing ? (
          <Field
            label={`Why ${replacing} is being replaced`}
            required
            hint="Recorded on the audit trail and sent to the proposer. 3 to 500 characters."
            error={replaceError}
          >
            <Textarea
              id={replaceId}
              rows={2}
              maxLength={550}
              value={replaceReason}
              aria-invalid={Boolean(replaceError)}
              onChange={(event) => {
                setReplaceReason(event.target.value);
                if (replaceError) setReplaceError(reasonProblem(event.target.value));
              }}
            />
          </Field>
        ) : null}
        <Field
          label="What is changing and why"
          required
          hint="At least 10 characters. This becomes the provenance line on the version."
          error={propose.error?.fieldErrors.change_summary}
        >
          <Textarea value={summary} maxLength={1000} onChange={(event) => setSummary(event.target.value)} />
        </Field>

        {kind === "variant" ? (
          <Field
            label="Standard position"
            hint="The playbook's statement of what we ask for. Left as it is, it carries over."
            error={propose.error?.fieldErrors.standard_position}
          >
            <Textarea
              value={standardPosition}
              maxLength={4000}
              onChange={(event) => setStandardPosition(event.target.value)}
            />
          </Field>
        ) : null}

        {kind === "template" ? null : (
          <>
            <Field label="House position" hint="Left as it is, the current wording carries over.">
              <Textarea
                value={housePosition}
                onChange={(event) => setHousePosition(event.target.value)}
                className="min-h-[7rem]"
              />
            </Field>

            <div className="space-y-2">
              <div className="text-sm font-medium">Ranked fallbacks</div>
              <p className="text-sm text-muted-foreground">
                Each fallback names the authority needed to concede it. That is what turns a
                negotiation into a decision someone is accountable for.
              </p>
              {fallbacks.map((fallback, index) => (
                <div key={fallback.id} className="space-y-2 rounded-md border p-3">
                  <div className="grid gap-2 sm:grid-cols-[6rem_minmax(0,1fr)]">
                    <Field label="Rank">
                      <Input
                        type="number"
                        value={fallback.rank}
                        onChange={(event) => updateFallback(index, "rank", event.target.value)}
                      />
                    </Field>
                    <Field label="Authority to concede">
                      <Select
                        value={fallback.required_authority}
                        onChange={(event) =>
                          updateFallback(index, "required_authority", event.target.value)
                        }
                      >
                        {AUTHORITIES.map((value) => (
                          <option key={value} value={value}>
                            {titleCase(value)}
                          </option>
                        ))}
                      </Select>
                    </Field>
                  </div>
                  <Field label="Wording">
                    <Textarea
                      value={fallback.text}
                      onChange={(event) => updateFallback(index, "text", event.target.value)}
                    />
                  </Field>
                </div>
              ))}
              <Button
                size="sm"
                onClick={() =>
                  setFallbacks((previous) => [
                    ...previous,
                    {
                      id: crypto.randomUUID(),
                      rank: previous.length + 1,
                      text: "",
                      required_authority: "fallback_1",
                    },
                  ])
                }
              >
                Add a fallback
              </Button>
            </div>

            <Field label="Unacceptable position" hint="What may never be agreed, whoever asks.">
              <Textarea value={unacceptable} onChange={(event) => setUnacceptable(event.target.value)} />
            </Field>
          </>
        )}

        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Effective from" hint="Left blank, it takes effect on publication.">
            <Input type="date" value={effective} onChange={(event) => setEffective(event.target.value)} />
          </Field>
          <Field label="Review due">
            <Input type="date" value={review} onChange={(event) => setReview(event.target.value)} />
          </Field>
        </div>

        {propose.error ? (
          <Refusal
            title="That proposal was refused"
            reason={propose.error.message}
            reasons={propose.error.reasons}
          />
        ) : null}
      </Modal>
    </>
  );
}

export const VERSION_STATUS_LABELS: Record<string, string> = {
  draft: "Draft",
  under_review: "Under review",
  reviewed: "Approved, awaiting publication",
  approved: "Published",
  suspended: "Suspended",
  superseded: "Superseded",
  withdrawn: "Archived",
};

export function VersionStatusPill({ status }: Readonly<{ status: string }>) {
  const tone =
    status === "approved"
      ? "good"
      : status === "under_review" || status === "reviewed"
        ? "warn"
        : status === "suspended"
          ? "bad"
          : "neutral";
  return <Pill tone={tone}>{VERSION_STATUS_LABELS[status] ?? titleCase(status)}</Pill>;
}

export function VersionMeta({
  version,
}: Readonly<{
  version: {
    submitted_by_id?: string | null;
    submitted_at?: string | null;
    reviewed_by_id?: string | null;
    reviewed_at?: string | null;
    published_by_id?: string | null;
    published_at?: string | null;
  };
}>) {
  const who = (id: string | null | undefined) => (id ? ` ${id.slice(0, 8)}` : "");
  const lines = [
    version.submitted_at
      ? `Prepared by${who(version.submitted_by_id)} on ${formatDate(version.submitted_at)}`
      : null,
    version.reviewed_at
      ? `Reviewed by${who(version.reviewed_by_id)} on ${formatDate(version.reviewed_at)}`
      : null,
    version.published_at
      ? `Published by${who(version.published_by_id)} on ${formatDate(version.published_at)}`
      : null,
  ].filter(Boolean);
  if (lines.length === 0) return null;
  return <span className="text-xs text-muted-foreground">{lines.join(" \u00b7 ")}</span>;
}

export function VersionDecision({
  reference,
  status,
  proposedById,
  submittedById,
  ownerId,
  reviewDate,
  source,
  onDone,
}: Readonly<{
  reference: string;
  status: string;
  proposedById?: string | null;
  submittedById?: string | null;
  ownerId?: string | null;
  reviewDate?: string | null;
  source?: string | null;
  onDone: () => void;
}>) {
  const { has } = useRoles();
  const { me } = useSession();
  const [confirming, setConfirming] = React.useState<
    "publish" | "reject" | "review" | "suspend" | "reinstate" | null
  >(null);
  const [note, setNote] = React.useState("");
  const [errors, setErrors] = React.useState<Record<string, string>>({});

  const act = useAction(async (action: string, body?: Record<string, unknown>) => {
    await api(`/versions/${reference}/${action}`, { method: "POST", ...(body ? { body } : {}) });
    onDone();
    setConfirming(null);
    setNote("");
  });

  const canReview = has("counsel", "head_of_legal");
  const isOwn = [proposedById, submittedById].some((id) => id && id === me?.id);
  const associateOnly = canReview && !has("head_of_legal");
  const people = useApi<UserRow[]>(
    associateOnly && status === "under_review" ? "/users" : null,
    [associateOnly, status],
  );
  const preparedByHead = (people.data ?? []).some(
    (person) =>
      (person.id === proposedById || person.id === submittedById) &&
      person.roles.includes("head_of_legal"),
  );
  const mayReview = canReview && !isOwn && (!associateOnly || preparedByHead);
  const missing = [
    !ownerId ? "owner" : null,
    !reviewDate ? "review date" : null,
    !source ? "source" : null,
  ].filter(Boolean) as string[];
  const serverErrors = act.error?.problem.field_errors ?? {};
  const errorFor = (name: string) => errors[name] ?? serverErrors[name];

  const buttons: React.ReactNode[] = [];
  if (status === "draft" && canReview) {
    buttons.push(
      <Button key="submit" size="sm" onClick={() => void act.run("submit")} disabled={act.busy}>
        Submit for review
      </Button>,
    );
  }
  if (status === "draft" && has("head_of_legal")) {
    buttons.push(
      <Button
        key="withdraw"
        size="sm"
        variant="destructive"
        onClick={() => setConfirming("reject")}
      >
        Withdraw
      </Button>,
    );
  }
  if (status === "under_review" && mayReview) {
    buttons.push(
      <Button key="review" size="sm" variant="primary" onClick={() => setConfirming("review")}>
        Review
      </Button>,
    );
  }
  if (status === "under_review" && associateOnly && !isOwn && people.data && !preparedByHead) {
    buttons.push(
      <span key="review-note" className="text-xs text-muted-foreground">
        The Head of Legal reviews this version. A Legal Associate reviews only a version the Head
        of Legal prepared.
      </span>,
    );
  }
  if (status === "reviewed" && has("head_of_legal")) {
    buttons.push(
      <Button
        key="publish"
        size="sm"
        variant="primary"
        disabled={missing.length > 0}
        title={missing.length ? `Needs ${missing.join(", ")}` : undefined}
        onClick={() => setConfirming("publish")}
      >
        Publish
      </Button>,
    );
  }
  if (status === "approved" && has("head_of_legal")) {
    buttons.push(
      <Button key="suspend" size="sm" variant="destructive" onClick={() => setConfirming("suspend")}>
        Suspend
      </Button>,
    );
  }
  if (status === "suspended" && has("head_of_legal")) {
    buttons.push(
      <Button key="reinstate" size="sm" onClick={() => setConfirming("reinstate")}>
        Reinstate
      </Button>,
    );
  }

  if (buttons.length === 0 && status !== "reviewed") return null;

  return (
    <>
      {buttons}
      {status === "reviewed" && missing.length > 0 ? (
        <span className="text-xs text-muted-foreground">Needs {missing.join(", ")}.</span>
      ) : null}
      <Confirm
        open={confirming === "publish"}
        title={`Publish ${reference}`}
        detail="The previous version is superseded atomically and stays readable. Publication needs a fresh authentication, so you may be asked to sign in again."
        confirmLabel="Publish it"
        busy={act.busy}
        error={act.error?.message}
        onCancel={() => setConfirming(null)}
        onConfirm={() => void act.run("publish")}
      />
      <Modal
        open={confirming === "review"}
        title={`Review ${reference}`}
        subtitle="Approving moves it to publication. Returning it sends it back to draft with your note."
        onClose={() => setConfirming(null)}
        footer={
          <>
            <Button onClick={() => setConfirming(null)}>Cancel</Button>
            <Button
              disabled={act.busy}
              onClick={() => {
                if (note.trim().length < 3) {
                  setErrors({ note: "Give a note of at least 3 characters." });
                  return;
                }
                void act.run("review", { decision: "return", note });
              }}
            >
              Return to draft
            </Button>
            <Button
              variant="primary"
              disabled={act.busy}
              onClick={() => void act.run("review", { decision: "approve", note: note || null })}
            >
              Approve
            </Button>
          </>
        }
      >
        <Field label="Note" hint="Required when returning, optional when approving." error={errorFor("note")}>
          <Textarea value={note} onChange={(event) => setNote(event.target.value)} />
        </Field>
        {act.error ? (
          <Refusal
            title="That review was refused"
            reason={act.error.message}
            reasons={act.error.reasons}
          />
        ) : null}
      </Modal>
      <Modal
        open={confirming === "suspend" || confirming === "reinstate"}
        title={confirming === "suspend" ? `Suspend ${reference}` : `Reinstate ${reference}`}
        subtitle={
          confirming === "suspend"
            ? "A suspended version cannot be used until it is reinstated."
            : "Reinstating makes the version published again."
        }
        onClose={() => setConfirming(null)}
        footer={
          <>
            <Button onClick={() => setConfirming(null)}>Cancel</Button>
            <Button
              variant="primary"
              disabled={act.busy}
              onClick={() => {
                if (note.trim().length < 10) {
                  setErrors({ reason: "Give a reason of at least 10 characters." });
                  return;
                }
                void act.run(confirming === "suspend" ? "suspend" : "reinstate", {
                  reason: note,
                });
              }}
            >
              {confirming === "suspend" ? "Suspend it" : "Reinstate it"}
            </Button>
          </>
        }
      >
        <Field label="Reason" required error={errorFor("reason")}>
          <Textarea value={note} onChange={(event) => setNote(event.target.value)} />
        </Field>
        {act.error ? (
          <Refusal
            title="That change was refused"
            reason={act.error.message}
            reasons={act.error.reasons}
          />
        ) : null}
      </Modal>
      <WithdrawDialog
        open={confirming === "reject"}
        reference={reference}
        proposer={null}
        needsReason={!proposedById || proposedById !== me?.id}
        onClose={() => setConfirming(null)}
        onDone={() => {
          setConfirming(null);
          onDone();
        }}
      />
      <StepUpGate action="Publishing a library version" state={act} />
    </>
  );
}

export function TemplateVersionList({
  template,
  onChanged,
}: Readonly<{
  template: { code: string; owner_id: string | null; versions: import("@/lib/types").TemplateVersion[] };
  onChanged: () => void;
}>) {
  const [status, setStatus] = React.useState("all");
  const versions = template.versions.filter(
    (version) => status === "all" || version.status === status,
  );
  return (
    <Card>
      <CardHeader
        title="Version history"
        subtitle="A version is kept forever. Only one is in force, and only the Head of Legal publishes."
      />
      <CardBody className="space-y-3">
        <Select value={status} onChange={(event) => setStatus(event.target.value)}>
          <option value="all">All statuses</option>
          {Object.entries(VERSION_STATUS_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </Select>
        {versions.length === 0 ? (
          <Empty title="No version matches that status" />
        ) : (
          <div className="space-y-2">
            {versions.map((version) => (
              <div key={version.id} className="flex flex-wrap items-center gap-2 rounded-md border p-3">
                <Mono>{version.reference}</Mono>
                <VersionStatusPill status={version.status} />
                <span className="min-w-0 flex-1 truncate text-sm text-muted-foreground">
                  {version.change_summary ?? "No change note"}
                </span>
                <VersionMeta version={version} />
                <VersionDecision
                  reference={version.reference}
                  status={version.status}
                  proposedById={version.proposed_by_id}
                  submittedById={version.submitted_by_id}
                  ownerId={template.owner_id}
                  reviewDate={version.review_date}
                  source={version.import_id ? `Library import ${version.import_id}` : null}
                  onDone={onChanged}
                />
              </div>
            ))}
          </div>
        )}
      </CardBody>
    </Card>
  );
}

export function ClauseDiff({ category }: Readonly<{ category: string }>) {
  const [open, setOpen] = React.useState(false);
  const diff = useApi<Diff>(open ? `/clauses/${category}/diff` : null, [category, open]);

  const toneFor = (kind: string) => {
    if (kind === "added") return "border-primary/30 bg-primary/10";
    if (kind === "removed") return "border-destructive/30 bg-destructive/10 line-through";
    return "border-transparent";
  };

  return (
    <>
      <Button size="sm" onClick={() => setOpen(true)}>
        <Icon name="compliance" className="h-4 w-4" />
        What changed
      </Button>
      <Modal
        open={open}
        title="What changed in this clause"
        subtitle={
          diff.data
            ? `${diff.data.from_reference} against ${diff.data.to_reference}`
            : "Comparing the version in force with the one before it."
        }
        width="lg"
        onClose={() => setOpen(false)}
      >
        <DataState
          loading={diff.loading}
          errorMessage={diff.error?.message}
          errorTitle="There is nothing to compare"
          isEmpty={(diff.data?.lines ?? []).length === 0}
          emptyTitle="This clause has only ever had one version"
        >
          <div className="space-y-1 font-mono text-xs">
            {(diff.data?.lines ?? []).map((line, index) => (
              <div
                key={`${line.kind}-${index}-${line.text.slice(0, 24)}`}
                className={`rounded-sm border px-2 py-1 leading-relaxed ${toneFor(line.kind)}`}
              >
                {line.text}
              </div>
            ))}
          </div>
        </DataState>
      </Modal>
    </>
  );
}

export const ABSENT_TONE: Record<string, "bad" | "warn" | "neutral"> = {
  critical: "bad",
  major: "warn",
  material: "warn",
  minor: "neutral",
};

/*
  A required clause is a record, not a string. Rendering it as one put an
  object where React expected text and an object where it expected a key, which
  is what took the whole templates screen down rather than just this dialog.
*/
export function PlaybookView({ agreementType }: Readonly<{ agreementType: string }>) {
  const [open, setOpen] = React.useState(false);
  const found = useApi<{ playbooks: Playbook[] }>(
    open ? `/playbooks/${agreementType}` : null,
    [agreementType, open],
  );
  const playbooks = found.data?.playbooks ?? [];
  const [chosen, setChosen] = React.useState<string>("");
  const [viewing, setViewing] = React.useState<string | null>(null);
  const playbook = playbooks.find((item) => item.id === chosen) ?? playbooks[0];
  const shownVersion =
    playbook?.versions?.find((version) => version.id === viewing) ?? playbook?.current_version;

  return (
    <>
      <Button size="sm" onClick={() => setOpen(true)}>
        <Icon name="assessments" className="h-4 w-4" />
        Playbook
      </Button>
      <Modal
        open={open}
        title={playbook?.name ?? `Playbook for ${titleCase(agreementType)}`}
        subtitle="What every agreement of this type has to contain before it can be issued."
        onClose={() => setOpen(false)}
      >
        <DataState
          loading={found.loading}
          errorMessage={found.error?.message}
          errorTitle="No playbook is published for that agreement type"
          isEmpty={false}
        >
          {playbooks.length > 1 ? (
            <Field label="Sub-type" hint="Each sub-type has its own playbook.">
              <Select value={playbook?.id ?? ""} onChange={(event) => setChosen(event.target.value)}>
                {playbooks.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                    {item.active ? "" : " (not published)"}
                  </option>
                ))}
              </Select>
            </Field>
          ) : null}
          <ul className="mt-3 space-y-1.5 text-sm">
            {(playbook?.required_clauses ?? []).map((clause) => (
              <li
                key={`${clause.category}-${clause.variant ?? clause.name}`}
                className="flex flex-wrap items-center gap-2 rounded-md border p-2.5"
              >
                <Mono>{clause.variant ?? clause.category}</Mono>
                <span className="min-w-0 flex-1 font-medium">{clause.name}</span>
                <Pill tone={ABSENT_TONE[clause.absent_severity] ?? "neutral"}>
                  {titleCase(clause.absent_severity)} if absent
                </Pill>
              </li>
            ))}
          </ul>
          {playbook ? (
            <p className="mt-3 text-xs leading-relaxed text-muted-foreground">
              Version {playbook.version}
              {playbook.active ? "" : ", not published yet"}. A clause marked critical stops issue outright;
              major and minor are reported and can be accepted with a reason.
            </p>
          ) : null}
          {playbook?.versions?.length ? (
            <div className="mt-4 space-y-2 border-t pt-3">
              <p className="text-sm font-medium">Versions</p>
              {playbook.versions.map((version) => (
                <div key={version.id} className="flex flex-wrap items-center gap-2 text-sm">
                  <Mono>v{version.version}</Mono>
                  <VersionStatusPill status={version.status} />
                  <VersionMeta version={version} />
                  <Button size="sm" onClick={() => setViewing(version.id)}>
                    View
                  </Button>
                </div>
              ))}
              {shownVersion ? (
                <div className="rounded-md border bg-muted/30 p-3 text-sm">
                  <p className="mb-2 text-xs text-muted-foreground">
                    Snapshot of v{shownVersion.version}, read-only.
                  </p>
                  <ul className="space-y-1">
                    {((shownVersion.snapshot.required_clauses as RequiredClause[] | undefined) ?? []).map(
                      (clause) => (
                        <li key={`${clause.category}-${clause.variant ?? clause.name}`}>
                          <Mono>{clause.variant ?? clause.category}</Mono> {clause.name}
                        </li>
                      ),
                    )}
                  </ul>
                </div>
              ) : null}
            </div>
          ) : null}
        </DataState>
      </Modal>
    </>
  );
}

/*
  Anything the platform can serve as a .docx can be read in the app rather than
  downloaded and opened elsewhere. Viewing only: the authoritative copy is the
  one the API holds, and this surface is for reading a template or an import
  before deciding something about it.
*/
/*
  Proposing a version needs a clause to propose it against, so before this the
  library could only be revised, never extended. The first version is a draft
  like any other and still has to be published.
*/
/*
  One upload, two things out of it. The document is kept as the document so it
  can be read and edited as itself, and the same file is split into blocks so
  generation has something deterministic to assemble from. Asking for the paper
  twice would be asking to let the two disagree.

  It arrives as a draft. Publishing is the separate, separately authorised
  step, so importing a file still cannot put anything into production.
*/
type Term = { key: string; label: string };

const JURISDICTION = /^[A-Za-z][A-Za-z .,'()-]{1,63}$/;
const SHAREPOINT_LINK = /^https:\/\/[a-z0-9-]+(\.[a-z0-9-]+)*\.sharepoint\.com\/\S*$/i;
const VERSION_LABEL = /^\d{1,3}\.\d{1,3}$/;

export function templateProblems(values: {
  name: string;
  agreementType: string;
  appliesTo: string;
  jurisdiction: string;
  subtype: string;
  sourceUrl: string;
  version: string;
  file: File | null;
}): Record<string, string> {
  const errors: Record<string, string> = {};
  const name = values.name.trim();
  if (!name) errors.name = "Give the template a name.";
  else if (name.length > 255) errors.name = "Keep the name to 255 characters.";
  if (!values.agreementType) errors.agreement_type = "Choose an agreement type from the list.";
  if (!values.appliesTo) errors.applies_to = "Choose DSN, EqualyzAI or both.";
  const place = values.jurisdiction.trim().replace(/\s+/g, " ");
  if (!place) errors.jurisdiction = "Name the jurisdiction, for example Nigeria.";
  else if (!JURISDICTION.test(place))
    errors.jurisdiction = "Use letters, spaces and basic punctuation, up to 64 characters.";
  if (values.subtype.trim().length > 128) errors.subtype = "Keep the sub-type to 128 characters.";
  const link = values.sourceUrl.trim();
  if (!link) errors.source_url = "Paste the SharePoint link to the Word file.";
  else if (link.length > 2048) errors.source_url = "Keep the link to 2,048 characters.";
  else if (!SHAREPOINT_LINK.test(link))
    errors.source_url = "Use the SharePoint link to the file, starting https:// and on sharepoint.com.";
  if (values.version.trim() && !VERSION_LABEL.test(values.version.trim()))
    errors.version = "Write the version as two numbers, for example 1.0.";
  if (!values.file) errors.file = "Choose the Word document.";
  else if (!values.file.name.toLowerCase().endsWith(".docx")) errors.file = "Upload a Word .docx file.";
  else if (values.file.size === 0) errors.file = "The file is empty.";
  return errors;
}

const TEMPLATE_FIELDS = [
  "name",
  "agreement_type",
  "subtype",
  "applies_to",
  "jurisdiction",
  "source_url",
  "version",
  "file",
];

export function AddTemplate({ onDone }: Readonly<{ onDone: () => void }>) {
  const { entity } = useSession();
  const [open, setOpen] = React.useState(false);
  const [name, setName] = React.useState("");
  const [agreementType, setAgreementType] = React.useState("");
  const [subtype, setSubtype] = React.useState("");
  const [appliesTo, setAppliesTo] = React.useState(entity);
  const [jurisdiction, setJurisdiction] = React.useState("Nigeria");
  const [sourceUrl, setSourceUrl] = React.useState("");
  const [version, setVersion] = React.useState("");
  const [file, setFile] = React.useState<File | null>(null);
  const [problems, setProblems] = React.useState<Record<string, string>>({});
  const [warnings, setWarnings] = React.useState<TemplateProblem[]>([]);
  const input = React.useRef<HTMLInputElement>(null);
  const form = React.useRef<HTMLDivElement>(null);
  const vocabulary = useApi<{ agreement_types: Term[] }>(open ? "/lifecycle/vocabulary" : null, [open]);

  const send = useAction(async () => {
    const found = templateProblems({
      name,
      agreementType,
      appliesTo,
      jurisdiction,
      subtype,
      sourceUrl,
      version,
      file,
    });
    setProblems(found);
    const first = TEMPLATE_FIELDS.find((key) => found[key]);
    if (first || !file) {
      form.current?.querySelector<HTMLElement>(`[data-field="${first}"]`)?.focus();
      return;
    }
    const body = new FormData();
    body.append("file", file);
    body.append("name", name.trim());
    body.append("agreement_type", agreementType);
    body.append("subtype", subtype.trim());
    body.append("applies_to", appliesTo);
    body.append("jurisdiction", jurisdiction.trim());
    body.append("source_url", sourceUrl.trim());
    if (version.trim()) body.append("version", version.trim());
    const added = await postForm<{ warnings: TemplateProblem[] }>("/templates/import", body);
    onDone();
    setName("");
    setAgreementType("");
    setSubtype("");
    setSourceUrl("");
    setVersion("");
    setFile(null);
    if (added.warnings.length) setWarnings(added.warnings);
    else setOpen(false);
  });

  const errors = { ...(send.error?.fieldErrors ?? {}), ...problems };

  return (
    <>
      <Button size="sm" variant="primary" onClick={() => setOpen(true)}>
        <Icon name="plus" className="h-4 w-4" />
        Add template
      </Button>
      <Modal
        open={open}
        title="Add an agreement template"
        subtitle="Bring in a Word agreement you already use. It becomes a draft template you can read, change and publish."
        onClose={() => setOpen(false)}
        footer={
          <>
            {send.error && !Object.keys(send.error.fieldErrors).length ? (
              <span className="mr-auto text-sm text-destructive">{send.error.message}</span>
            ) : null}
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button variant="primary" disabled={send.busy} onClick={() => void send.run()}>
              {send.busy ? "Reading the document" : "Add it as a draft"}
            </Button>
          </>
        }
      >
        <div ref={form} className="space-y-4">
          <Field label="What is it called" required error={errors.name}>
            <Input
              data-field="name"
              value={name}
              maxLength={255}
              onChange={(event) => setName(event.target.value)}
              placeholder="Consultancy agreement, Frontend Engineer"
            />
          </Field>

          <Field
            label="Agreement type"
            required
            hint="What the platform routes and tiers on. It decides which playbook applies."
            error={errors.agreement_type}
          >
            <Select
              data-field="agreement_type"
              value={agreementType}
              onChange={(event) => setAgreementType(event.target.value)}
            >
              <option value="">Choose a type</option>
              {(vocabulary.data?.agreement_types ?? []).map((term) => (
                <option key={term.key} value={term.key}>
                  {term.label}
                </option>
              ))}
            </Select>
          </Field>

          <Field
            label="Sub-type"
            hint="As the playbook names it, for example Frontend Engineer. Leave blank if the type has none."
            error={errors.subtype}
          >
            <Input
              data-field="subtype"
              value={subtype}
              maxLength={128}
              onChange={(event) => setSubtype(event.target.value)}
            />
          </Field>

          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Applies to" required error={errors.applies_to}>
              <Select
                data-field="applies_to"
                value={appliesTo}
                onChange={(event) => setAppliesTo(event.target.value)}
              >
                <option value="">Choose who uses it</option>
                <option value="DSN">DSN</option>
                <option value="EAI">EqualyzAI</option>
                <option value="BOTH">Both entities</option>
              </Select>
            </Field>
            <Field label="Jurisdiction" required error={errors.jurisdiction}>
              <Input
                data-field="jurisdiction"
                value={jurisdiction}
                maxLength={64}
                onChange={(event) => setJurisdiction(event.target.value)}
              />
            </Field>
          </div>

          <div className="grid gap-3 sm:grid-cols-[1fr_8rem]">
            <Field
              label="SharePoint link"
              required
              hint="The link to this Word file in the Legal SharePoint folder, so the template stays traceable to it."
              error={errors.source_url}
            >
              <Input
                data-field="source_url"
                value={sourceUrl}
                maxLength={2048}
                onChange={(event) => setSourceUrl(event.target.value)}
                placeholder="https://dsnai.sharepoint.com/..."
              />
            </Field>
            <Field label="Version" hint="Blank takes the next one." error={errors.version}>
              <Input
                data-field="version"
                value={version}
                maxLength={7}
                onChange={(event) => setVersion(event.target.value)}
                placeholder="1.0"
              />
            </Field>
          </div>

          <Field label="The document" required error={errors.file}>
            <div className="flex flex-wrap items-center gap-2">
              <input
                ref={input}
                type="file"
                accept=".docx"
                className="hidden"
                onChange={(event) => setFile(event.target.files?.[0] ?? null)}
              />
              <Button size="sm" data-field="file" onClick={() => input.current?.click()}>
                Choose a .docx
              </Button>
              <span className="min-w-0 truncate text-sm text-muted-foreground">
                {file ? `${file.name}, ${Math.max(1, Math.round(file.size / 1024))} KB` : "Nothing chosen"}
              </span>
            </div>
          </Field>

          <PlaceholderProblems
            title="The placeholders in this file need correcting in Word"
            problems={send.error?.problems ?? []}
          />
          <PlaceholderProblems
            title="Added as a draft. Check these before publishing"
            problems={warnings}
          />
        </div>
      </Modal>
    </>
  );
}

function PlaceholderProblems({
  title,
  problems,
}: Readonly<{ title: string; problems: TemplateProblem[] }>) {
  if (!problems.length) return null;
  const errors = problems.some((problem) => problem.severity === "error");
  return (
    <div
      role={errors ? "alert" : "status"}
      className={cn(
        "rounded-md border p-3 text-sm",
        errors ? "border-destructive/50 bg-destructive/10" : "border-warning/50 bg-warning/10",
      )}
    >
      <p className={cn("font-medium", errors ? "text-destructive" : "text-warning")}>{title}</p>
      <ul className="mt-2 max-h-64 space-y-2 overflow-y-auto">
        {problems.map((problem, index) => (
          <li key={`${problem.location}-${index}`}>
            <span className="font-medium">{problem.location}:</span> {problem.message}
            {problem.excerpt ? (
              <span className="block truncate text-xs text-muted-foreground">{problem.excerpt}</span>
            ) : null}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function NewClause({ onDone }: Readonly<{ onDone: () => void }>) {
  const [open, setOpen] = React.useState(false);
  const [category, setCategory] = React.useState("");
  const [name, setName] = React.useState("");
  const [housePosition, setHousePosition] = React.useState("");
  const [unacceptable, setUnacceptable] = React.useState("");
  const [summary, setSummary] = React.useState("");

  const create = useAction(async () => {
    await api("/clauses", {
      method: "POST",
      body: {
        category: category.trim().toUpperCase(),
        name: name.trim(),
        house_position: housePosition.trim(),
        unacceptable_position: unacceptable.trim() || null,
        change_summary: summary.trim() || null,
      },
    });
    onDone();
    setOpen(false);
    setCategory("");
    setName("");
    setHousePosition("");
    setUnacceptable("");
    setSummary("");
  });

  const ready = category.trim() && name.trim() && housePosition.trim();
  const errors = create.error?.fieldErrors ?? {};

  return (
    <>
      <Button size="sm" variant="primary" onClick={() => setOpen(true)}>
        <Icon name="plus" className="h-4 w-4" />
        New clause
      </Button>
      <Modal
        open={open}
        title="Add a clause to the library"
        subtitle="A new category, with the first draft of its house position. It is a draft until someone with the authority publishes it."
        onClose={() => setOpen(false)}
        footer={
          <>
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button variant="primary" disabled={!ready || create.busy} onClick={() => void create.run()}>
              {create.busy ? "Creating" : "Create the draft"}
            </Button>
          </>
        }
      >
        {create.error ? (
          <Refusal
            title="That clause was not created"
            reason={create.error.message}
            reasons={Object.values(errors)}
          />
        ) : null}

        <div className="grid gap-3 sm:grid-cols-[9rem_minmax(0,1fr)]">
          <Field label="Category" required hint="Short, upper case. CONF, LIAB, DPR." error={errors.category}>
            <Input
              value={category}
              onChange={(event) => setCategory(event.target.value.toUpperCase())}
              placeholder="TERM"
            />
          </Field>
          <Field label="Name" required error={errors.name}>
            <Input
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="Term and termination"
            />
          </Field>
        </div>

        <Field
          label="House position"
          required
          hint="The wording the organisation opens with. Fallbacks are added afterwards, as a version."
          error={errors.house_position}
        >
          <Textarea value={housePosition} onChange={(event) => setHousePosition(event.target.value)} />
        </Field>

        <Field label="Unacceptable position" hint="What may never be agreed, whoever asks.">
          <Textarea value={unacceptable} onChange={(event) => setUnacceptable(event.target.value)} />
        </Field>

        <Field label="Why this clause is needed">
          <Textarea value={summary} onChange={(event) => setSummary(event.target.value)} />
        </Field>
      </Modal>
    </>
  );
}

export function DocumentReader({
  source,
  name,
  title,
  subtitle,
  open,
  onClose,
}: Readonly<{
  source: string;
  name: string;
  title: string;
  subtitle: string;
  open: boolean;
  onClose: () => void;
}>) {
  return (
    <Modal open={open} title={title} subtitle={subtitle} width="lg" onClose={onClose}>
      {open ? (
        <WordViewer source={source} documentName={name} downloadable={false} />
      ) : null}
    </Modal>
  );
}

export function CandidateReview({
  importId,
  onDone,
  onClose,
}: Readonly<{ importId: string; onDone: () => void; onClose: () => void }>) {
  const detail = useApi<{ filename: string; candidates: Candidate[] }>(
    `/template-imports/${importId}`,
    [importId],
  );
  const [decisions, setDecisions] = React.useState<Record<number, string>>({});
  const [categories, setCategories] = React.useState<Record<number, string>>({});
  const [reading, setReading] = React.useState(false);

  const accept = useAction(async () => {
    const accepted = Object.entries(decisions)
      .filter(([, value]) => value === "accept")
      .map(([index]) => ({
        index: Number(index),
        category: categories[Number(index)] || undefined,
      }));
    const rejected = Object.entries(decisions)
      .filter(([, value]) => value === "reject")
      .map(([index]) => Number(index));
    await api(`/template-imports/${importId}/accept`, {
      method: "POST",
      body: { accepted, rejected },
    });
    onDone();
    onClose();
  });

  const candidates = detail.data?.candidates ?? [];
  const decided = Object.keys(decisions).length;

  return (
    <Modal
      open
      title={`Review ${detail.data?.filename ?? "this import"}`}
      subtitle="Everything accepted becomes a draft clause version. Nothing imported is house position until it is published."
      width="lg"
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={decided === 0 || accept.busy} onClick={() => void accept.run()}>
            Record {decided} decisions
          </Button>
        </>
      }
    >
      <div className="mb-3 flex flex-wrap items-center gap-2 rounded-md border p-3">
        <span className="min-w-0 flex-1 text-sm text-muted-foreground">
          The split below is a proposal about a document. Read the document it came from before
          deciding what belongs in the library.
        </span>
        <Button size="sm" onClick={() => setReading(true)}>
          Read the source
        </Button>
        <Button
          size="sm"
          variant="ghost"
          onClick={() =>
            void download(
              `/template-imports/${importId}/source`,
              detail.data?.filename ?? "import.docx",
            )
          }
        >
          Save
        </Button>
      </div>

      <DocumentReader
        open={reading}
        source={`/template-imports/${importId}/source`}
        name={detail.data?.filename ?? "Imported template"}
        title={detail.data?.filename ?? "The imported document"}
        subtitle="The Word file exactly as it was uploaded. Reading only."
        onClose={() => setReading(false)}
      />

      {accept.error ? (
        <Refusal title="Those decisions were refused" reason={accept.error.message} reasons={accept.error.reasons} />
      ) : null}
      <DataState
        loading={detail.loading}
        errorMessage={detail.error?.message}
        isEmpty={candidates.length === 0}
        emptyTitle="This import produced no candidate clauses"
      >
        <div className="space-y-3">
          {candidates.map((candidate, index) => (
            <div
              key={`${candidate.number}-${candidate.heading}-${index}`}
              className="space-y-2 rounded-md border p-3"
            >
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-sm font-semibold">
                  {candidate.number} {candidate.heading}
                </span>
                <Pill tone={candidate.confidence >= 0.7 ? "good" : "warn"}>
                  {Math.round(candidate.confidence * 100)}% confident
                </Pill>
                {candidate.decision === "pending" ? null : (
                  <Pill tone={candidate.decision === "accepted" ? "good" : "neutral"}>
                    Already {candidate.decision}
                    {candidate.created_version ? `, ${candidate.created_version}` : ""}
                  </Pill>
                )}
              </div>
              <p className="max-h-40 overflow-y-auto whitespace-pre-wrap text-sm leading-relaxed text-muted-foreground">
                {candidate.text}
              </p>
              {candidate.decision === "pending" ? (
                <div className="grid gap-2 sm:grid-cols-[minmax(0,1fr)_auto_auto]">
                  <Input
                    placeholder="Clause category"
                    value={categories[index] ?? candidate.proposed_category ?? ""}
                    onChange={(event) =>
                      setCategories((previous) => ({ ...previous, [index]: event.target.value }))
                    }
                  />
                  <Button
                    variant={decisions[index] === "accept" ? "primary" : "default"}
                    onClick={() => setDecisions((previous) => ({ ...previous, [index]: "accept" }))}
                  >
                    Accept
                  </Button>
                  <Button
                    variant={decisions[index] === "reject" ? "destructive" : "default"}
                    onClick={() => setDecisions((previous) => ({ ...previous, [index]: "reject" }))}
                  >
                    Reject
                  </Button>
                </div>
              ) : null}
            </div>
          ))}
        </div>
      </DataState>
    </Modal>
  );
}

export function ClauseVersionList({
  clause,
  onChanged,
}: Readonly<{ clause: Clause; onChanged: () => void }>) {
  const [status, setStatus] = React.useState("all");
  const versions = clause.versions.filter(
    (version) => status === "all" || version.status === status,
  );
  return (
    <Card>
      <CardHeader
        title="Version history"
        subtitle="Superseded versions are never deleted, and a draft is not house position."
        actions={<ClauseDiff category={clause.category} />}
      />
      <CardBody className="space-y-3">
        <Select value={status} onChange={(event) => setStatus(event.target.value)}>
          <option value="all">All statuses</option>
          {Object.entries(VERSION_STATUS_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </Select>
        {versions.length === 0 ? (
          <Empty title="This clause has no versions" />
        ) : (
          <div className="space-y-2">
            {versions.map((version) => (
              <div key={version.id} className="flex flex-wrap items-center gap-2 rounded-md border p-3">
                <Mono>{version.reference}</Mono>
                <VersionStatusPill status={version.status} />
                <span className="min-w-0 flex-1 truncate text-sm text-muted-foreground">
                  {version.house_position}
                </span>
                <VersionMeta version={version} />
                <VersionDecision
                  reference={version.reference}
                  status={version.status}
                  proposedById={version.proposed_by_id}
                  submittedById={version.submitted_by_id}
                  ownerId={clause.owner_id}
                  reviewDate={version.review_date}
                  source={version.provenance}
                  onDone={onChanged}
                />
              </div>
            ))}
          </div>
        )}
      </CardBody>
    </Card>
  );
}
