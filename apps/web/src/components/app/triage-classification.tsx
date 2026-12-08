"use client";

import * as React from "react";

import { Card, CardBody, CardHeader, Field, Input, Pill, Select, Textarea } from "@/components/ui";
import { api } from "@/lib/api";
import type { ExecutedAgreement, TriageClassification } from "@/lib/types";
import { cn, formatDate } from "@/lib/utils";

export const NOT_ON_PLATFORM = "not_on_platform";

export type ClassificationDraft = {
  agreement_type: string;
  agreement_subtype: string;
  template_id: string;
  reason: string;
  related_contract_id: string;
  unlisted_reason: string;
  playbook_id: string | null;
  playbook_reason: string;
};

export const PLAYBOOK_REASON_MIN = 10;

export function proposedPlaybook(options: TriageClassification, draft: ClassificationDraft): string {
  const fits = (options.playbooks ?? []).filter((p) => p.agreement_type === draft.agreement_type);
  const bySubtype = draft.agreement_subtype
    ? fits.find((p) => p.subtype === draft.agreement_subtype)
    : undefined;
  return (bySubtype ?? fits[0])?.id ?? "";
}

export function chosenPlaybook(options: TriageClassification, draft: ClassificationDraft): string {
  return draft.playbook_id ?? proposedPlaybook(options, draft);
}

export function initialDraft(options: TriageClassification): ClassificationDraft {
  return {
    agreement_type: options.proposed.agreement_type,
    agreement_subtype: options.proposed.agreement_subtype ?? "",
    template_id: options.proposed.template_id ?? "",
    reason: "",
    related_contract_id: options.existing_contract?.id ?? (options.needs_contract ? NOT_ON_PLATFORM : ""),
    unlisted_reason: "",
    playbook_id: null,
    playbook_reason: "",
  };
}

export function classificationChanged(options: TriageClassification, draft: ClassificationDraft) {
  return (
    draft.agreement_type !== options.proposed.agreement_type ||
    (draft.agreement_subtype || null) !== options.proposed.agreement_subtype ||
    (draft.template_id || null) !== options.proposed.template_id
  );
}

export function classificationProblems(
  options: TriageClassification,
  draft: ClassificationDraft,
): Record<string, string> {
  const problems: Record<string, string> = {};
  const type = options.agreement_types.find((t) => t.code === draft.agreement_type);
  if (!type) problems.agreement_type = "Choose an agreement type from the list.";
  if (type && draft.agreement_subtype && !type.subtypes.includes(draft.agreement_subtype))
    problems.agreement_subtype = "Choose a sub-type listed for this agreement type.";
  const template = options.templates.find((t) => t.id === draft.template_id);
  if (draft.template_id && !template)
    problems.template_id = "Choose a published template for this organisation.";
  else if (template && template.agreement_type !== draft.agreement_type)
    problems.template_id = "This template is for a different agreement type.";
  if (draft.reason.trim().length > options.reason_limit)
    problems.classification_change_reason = `Keep the reason to ${options.reason_limit} characters.`;
  if (options.paper_review) {
    const chosen = chosenPlaybook(options, draft);
    const playbook = (options.playbooks ?? []).find((p) => p.id === chosen);
    const reason = draft.playbook_reason.trim();
    if (chosen && playbook && playbook.agreement_type !== draft.agreement_type)
      problems.playbook_id = "This playbook is for a different agreement type.";
    if (chosen !== proposedPlaybook(options, draft) && reason.length < PLAYBOOK_REASON_MIN)
      problems.playbook_change_reason = `State why the proposed playbook is changed, at least ${PLAYBOOK_REASON_MIN} characters.`;
    else if (reason.length > options.reason_limit)
      problems.playbook_change_reason = `Keep the reason to ${options.reason_limit} characters.`;
  }
  if (options.needs_contract) {
    const unlisted = draft.unlisted_reason.trim();
    if (!draft.related_contract_id || draft.related_contract_id === NOT_ON_PLATFORM) {
      if (!unlisted) {
        problems.related_contract_id =
          "Link the signed agreement, or record why it is not on the platform.";
        problems.contract_unlisted_reason = "State why the agreement cannot be linked.";
      } else if (unlisted.length > options.reason_limit) {
        problems.contract_unlisted_reason = `Keep the reason to ${options.reason_limit} characters.`;
      }
    }
  }
  return problems;
}

export function classificationPayload(options: TriageClassification, draft: ClassificationDraft) {
  const linked = draft.related_contract_id && draft.related_contract_id !== NOT_ON_PLATFORM;
  return {
    agreement_type: draft.agreement_type,
    agreement_subtype: draft.agreement_subtype || null,
    template_id: draft.template_id || null,
    classification_change_reason: draft.reason.trim() || null,
    ...(options.paper_review
      ? {
          playbook_id: chosenPlaybook(options, draft) || null,
          playbook_change_reason: draft.playbook_reason.trim() || null,
        }
      : {}),
    ...(options.needs_contract
      ? {
          related_contract_id: linked ? draft.related_contract_id : null,
          contract_unlisted_reason: linked ? null : draft.unlisted_reason.trim() || null,
        }
      : {}),
  };
}

function agreementLine(row: ExecutedAgreement) {
  const parts = [row.name, row.reference];
  if (row.effective_date) parts.push(`effective ${formatDate(row.effective_date)}`);
  return parts.join(", ");
}

function AgreementPicker({
  entity,
  value,
  preselected,
  error,
  onChange,
}: Readonly<{
  entity: string;
  value: string;
  preselected: ExecutedAgreement | null;
  error?: string;
  onChange: (value: string) => void;
}>) {
  const [search, setSearch] = React.useState("");
  const [found, setFound] = React.useState<ExecutedAgreement[]>([]);
  const [failed, setFailed] = React.useState<string | null>(null);

  React.useEffect(() => {
    const timer = globalThis.setTimeout(async () => {
      try {
        const rows = await api<ExecutedAgreement[]>(
          `/requests/agreement-names?entity=${entity}&search=${encodeURIComponent(search.slice(0, 100))}`,
        );
        setFound(rows);
        setFailed(null);
      } catch (exception) {
        setFailed(exception instanceof Error ? exception.message : "The search failed.");
      }
    }, 250);
    return () => globalThis.clearTimeout(timer);
  }, [entity, search]);

  const rows = [...found];
  if (preselected && !rows.some((row) => row.id === preselected.id)) rows.unshift(preselected);

  return (
    <div className="space-y-2">
      <Input
        value={search}
        maxLength={100}
        placeholder="Search by name or reference"
        aria-label="Search signed agreements"
        aria-invalid={error ? true : undefined}
        onChange={(event) => setSearch(event.target.value)}
      />
      {failed ? <p className="text-xs text-destructive">{failed}</p> : null}
      <div
        role="radiogroup"
        aria-label="Signed agreement"
        className={cn(
          "max-h-56 space-y-1 overflow-y-auto rounded-md border p-1",
          error && "border-destructive",
        )}
      >
        {[
          { id: NOT_ON_PLATFORM, label: "Not on the platform" },
          ...rows.map((row) => ({ id: row.id, label: agreementLine(row) })),
        ].map((row) => (
          <label
            key={row.id}
            className={cn(
              "flex cursor-pointer items-center gap-3 rounded px-2 py-1.5 text-sm",
              value === row.id ? "bg-accent" : "hover:bg-muted",
            )}
          >
            <input
              type="radio"
              name="related_contract_id"
              checked={value === row.id}
              onChange={() => onChange(row.id)}
              className="h-4 w-4 accent-[hsl(var(--brand))]"
            />
            <span>{row.label}</span>
          </label>
        ))}
        {rows.length === 0 ? (
          <p className="p-2 text-sm text-muted-foreground">
            No signed agreement matches that search.
          </p>
        ) : null}
      </div>
      {error ? (
        <div className="flex items-start gap-1 text-xs text-destructive">
          <span aria-hidden>&#9888;</span>
          <span>{error}</span>
        </div>
      ) : null}
    </div>
  );
}

export function TriageClassificationCard({
  entity,
  options,
  draft,
  errors,
  onChange,
}: Readonly<{
  entity: string;
  options: TriageClassification;
  draft: ClassificationDraft;
  errors: Record<string, string>;
  onChange: (draft: ClassificationDraft) => void;
}>) {
  const set = (patch: Partial<ClassificationDraft>) => onChange({ ...draft, ...patch });
  const type = options.agreement_types.find((t) => t.code === draft.agreement_type);
  const templates = options.templates.filter((t) => t.agreement_type === draft.agreement_type);
  const proposedType =
    options.agreement_types.find((t) => t.code === options.proposed.agreement_type)?.label ??
    options.proposed.agreement_type;
  const changed = classificationChanged(options, draft);
  const unlisted = draft.related_contract_id === NOT_ON_PLATFORM || !draft.related_contract_id;

  return (
    <Card>
      <CardHeader
        title="Classification"
        subtitle="Proposed from the requester's answers. Unconfirmed until you accept."
        actions={changed ? <Pill tone="warn">Changed from proposal</Pill> : <Pill tone="neutral">As proposed</Pill>}
      />
      <CardBody className="space-y-4">
        <div className="rounded-md border bg-muted/40 p-3 text-sm">
          <div className="text-xs font-medium text-muted-foreground">Proposed</div>
          <div className="mt-1">
            {proposedType}
            {options.proposed.agreement_subtype ? `, ${options.proposed.agreement_subtype}` : ""}
          </div>
          <div className="text-xs text-muted-foreground">
            Template:{" "}
            {options.proposed.template_name
              ? `${options.proposed.template_name}${options.proposed.template_id ? "" : " (not published)"}`
              : "none proposed"}
          </div>
        </div>

        <div className="grid gap-4 md:grid-cols-3">
          <Field label="Agreement type" required error={errors.agreement_type}>
            <Select
              aria-label="Agreement type"
              value={draft.agreement_type}
              aria-invalid={errors.agreement_type ? true : undefined}
              onChange={(event) =>
                set({
                  agreement_type: event.target.value,
                  agreement_subtype: "",
                  template_id: "",
                  playbook_id: null,
                })
              }
            >
              {options.agreement_types.map((t) => (
                <option key={t.code} value={t.code}>
                  {t.label}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Sub-type" error={errors.agreement_subtype}>
            <Select
              aria-label="Sub-type"
              value={draft.agreement_subtype}
              aria-invalid={errors.agreement_subtype ? true : undefined}
              disabled={!type?.subtypes.length}
              onChange={(event) => set({ agreement_subtype: event.target.value })}
            >
              <option value="">{type?.subtypes.length ? "None" : "No sub-types for this type"}</option>
              {type?.subtypes.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Template" error={errors.template_id}>
            <Select
              aria-label="Template"
              value={draft.template_id}
              aria-invalid={errors.template_id ? true : undefined}
              onChange={(event) => set({ template_id: event.target.value })}
            >
              <option value="">No template</option>
              {templates.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
            </Select>
          </Field>
        </div>

        {changed ? (
          <Field
            label="Why the classification changed"
            hint={`Optional. Recorded in the audit trail. Up to ${options.reason_limit} characters.`}
            error={errors.classification_change_reason}
          >
            <Textarea
              aria-label="Why the classification changed"
              value={draft.reason}
              aria-invalid={errors.classification_change_reason ? true : undefined}
              onChange={(event) => set({ reason: event.target.value })}
            />
            <div className="mt-1 text-right text-2xs text-muted-foreground">
              {draft.reason.trim().length} / {options.reason_limit}
            </div>
          </Field>
        ) : null}

        {options.paper_review ? (
          <PlaybookProposal options={options} draft={draft} errors={errors} set={set} />
        ) : null}

        {options.needs_contract ? (
          <div className="space-y-3 border-t pt-4">
            <div>
              <div className="text-sm font-medium">Signed agreement being changed</div>
              <div className="text-xs text-muted-foreground">
                {options.existing_contract
                  ? "The requester picked this agreement. Change it if it is the wrong one."
                  : "The requester could not find it. Link it, or record why it is not on the platform."}
              </div>
            </div>
            <AgreementPicker
              entity={entity}
              value={draft.related_contract_id || NOT_ON_PLATFORM}
              preselected={options.existing_contract}
              error={errors.related_contract_id}
              onChange={(value) => set({ related_contract_id: value })}
            />
            {unlisted ? (
              <Field
                label="Why it is not on the platform"
                required
                hint={`Up to ${options.reason_limit} characters.`}
                error={errors.contract_unlisted_reason}
              >
                <Textarea
                  aria-label="Why it is not on the platform"
                  value={draft.unlisted_reason}
                  aria-invalid={errors.contract_unlisted_reason ? true : undefined}
                  onChange={(event) => set({ unlisted_reason: event.target.value })}
                />
              </Field>
            ) : null}
          </div>
        ) : null}
      </CardBody>
    </Card>
  );
}

function PlaybookProposal({
  options,
  draft,
  errors,
  set,
}: Readonly<{
  options: TriageClassification;
  draft: ClassificationDraft;
  errors: Record<string, string>;
  set: (patch: Partial<ClassificationDraft>) => void;
}>) {
  const proposed = proposedPlaybook(options, draft);
  const chosen = chosenPlaybook(options, draft);
  const playbooks = (options.playbooks ?? []).filter((p) => p.agreement_type === draft.agreement_type);
  const proposedName = playbooks.find((p) => p.id === proposed)?.name;
  return (
    <div className="space-y-3 border-t pt-4">
      <div>
        <div className="text-sm font-medium">Review playbook for their paper</div>
        <div className="text-xs text-muted-foreground">
          {proposedName
            ? `Proposed: ${proposedName}. The review uses the playbook confirmed here.`
            : "No playbook fits this agreement type. Choose one, or leave none and record why."}
        </div>
      </div>
      <Field label="Playbook" error={errors.playbook_id}>
        <Select
          aria-label="Review playbook"
          value={chosen}
          aria-invalid={errors.playbook_id ? true : undefined}
          onChange={(event) => set({ playbook_id: event.target.value })}
        >
          <option value="">No playbook</option>
          {playbooks.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name} v{p.version}
              {p.subtype ? `, ${p.subtype}` : ""}
            </option>
          ))}
        </Select>
      </Field>
      {chosen !== proposed ? (
        <Field
          label="Why the proposed playbook is changed"
          required
          hint={`At least ${PLAYBOOK_REASON_MIN} characters. Recorded in the audit trail.`}
          error={errors.playbook_change_reason}
        >
          <Textarea
            aria-label="Why the proposed playbook is changed"
            value={draft.playbook_reason}
            aria-invalid={errors.playbook_change_reason ? true : undefined}
            onChange={(event) => set({ playbook_reason: event.target.value })}
          />
        </Field>
      ) : null}
    </div>
  );
}
