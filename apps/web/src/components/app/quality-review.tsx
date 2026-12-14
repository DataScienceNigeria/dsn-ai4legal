"use client";

import * as React from "react";

import { FindingsList } from "@/components/app/quality-findings";
import { useRoles } from "@/components/app/session";
import {
  Button,
  Card,
  CardBody,
  CardHeader,
  Chips,
  DataState,
  DataTable,
  Field,
  FilterBar,
  FilterSelect,
  Input,
  Modal,
  Notice,
  Pagination,
  Pill,
  Refusal,
  Row,
  Select,
  Spinner,
  Textarea,
  usePaged,
} from "@/components/ui";
import { api, query } from "@/lib/api";
import { useAction, useApi } from "@/lib/hooks";
import { OUTCOME_LABELS, TERMS, labelFor } from "@/lib/copy";
import type {
  QualityChecklistRow,
  QualityFindingRow,
  QualitySampleRow,
  UserRow,
} from "@/lib/types";
import { formatDate, formatDateTime } from "@/lib/utils";

const STAGE_FOR_TYPE: Record<string, string> = {
  matter: "completed",
  document: "generated_document",
  ai_interaction: "ai_output",
  contract: "executed",
};

const SELECTION_LABELS: Record<string, string> = {
  high_risk: "High risk",
  random: "Random",
  targeted: "Targeted",
  auto_issue: "Auto-issued",
};

type FindingDraft = {
  category: string;
  severity: string;
  description: string;
  action: string;
  owner_id: string;
  due_date: string;
};

type QualityReport = {
  limitations: string;
  periods: {
    period: string;
    population: Record<string, number>;
    sample_size: number;
    samples: number;
    findings_by_category: Record<string, number>;
    findings_by_severity: Record<string, number>;
    open: number;
    overdue: number;
    closed: number;
    findings_total: number;
  }[];
  totals: { samples: number; findings_total: number; open: number; overdue: number; closed: number };
};

function previousMonth(): string {
  const now = new Date();
  const prev = new Date(now.getFullYear(), now.getMonth() - 1, 1);
  return `${prev.getFullYear()}-${String(prev.getMonth() + 1).padStart(2, "0")}`;
}

function ReviewForm({
  sample,
  checklists,
  users,
  entity,
  onDone,
  onClose,
}: Readonly<{
  sample: QualitySampleRow;
  checklists: QualityChecklistRow[];
  users: UserRow[];
  entity: string;
  onDone: () => void;
  onClose: () => void;
}>) {
  const stage = STAGE_FOR_TYPE[sample.object_type] ?? "completed";
  const usable = checklists.filter((c) => c.stage === stage && c.active);
  const [checklistId, setChecklistId] = React.useState(usable[0]?.id ?? "");
  const checklist = usable.find((c) => c.id === checklistId) ?? usable[0];
  const [answers, setAnswers] = React.useState<Record<string, string>>({});
  const [outcome, setOutcome] = React.useState("sound");
  const [findings, setFindings] = React.useState<FindingDraft[]>([]);
  const [errors, setErrors] = React.useState<Record<string, string>>({});
  const firstErrorRef = React.useRef<string | null>(null);

  const legalUsers = users.filter(
    (u) =>
      (u.roles.includes("counsel") || u.roles.includes("head_of_legal")) &&
      (u.entities.includes(entity) || u.entities.length === 0),
  );

  React.useEffect(() => {
    if (checklist) {
      setAnswers((prev) => {
        const next: Record<string, string> = {};
        for (const item of checklist.items) next[item.code] = prev[item.code] ?? "yes";
        return next;
      });
    }
  }, [checklist?.id]);

  const submit = useAction(async () => {
    const nextErrors: Record<string, string> = {};
    findings.forEach((finding, index) => {
      if (finding.category.trim().length < 2) nextErrors[`category-${index}`] = "Write 2 to 32 characters.";
      if (finding.description.trim().length < 10) nextErrors[`description-${index}`] = "Write between 10 and 2000 characters.";
      if (finding.action.trim().length < 10) nextErrors[`action-${index}`] = "Write between 10 and 2000 characters.";
      if (!finding.owner_id) nextErrors[`owner-${index}`] = "Choose a Legal owner.";
      if (!finding.due_date || finding.due_date < new Date().toISOString().slice(0, 10)) {
        nextErrors[`due-${index}`] = "Choose today or a future date.";
      }
    });
    setErrors(nextErrors);
    const first = Object.keys(nextErrors)[0];
    if (first) {
      firstErrorRef.current = first;
      document.getElementById(`finding-${first}`)?.focus();
      return;
    }
    await api(`/quality/samples/${sample.id}/review`, {
      method: "POST",
      body: {
        checklist_id: checklistId || checklist?.id || null,
        answers,
        outcome,
        findings: findings.map((f) => ({ ...f, category: f.category.trim(), description: f.description.trim(), action: f.action.trim() })),
      },
    });
    onDone();
    onClose();
  });

  const patchFinding = (index: number, patch: Partial<FindingDraft>) =>
    setFindings((prev) => prev.map((f, i) => (i === index ? { ...f, ...patch } : f)));

  return (
    <div className="space-y-4">
      <p className="text-sm text-muted-foreground">
        {sample.object_reference}. {sample.reason}
      </p>
      <Field label="Checklist" required>
        <Select value={checklist?.id ?? ""} onChange={(e) => setChecklistId(e.target.value)} aria-label="Checklist">
          {usable.length ? (
            usable.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}, version {c.version}
              </option>
            ))
          ) : (
            <option value="">No checklist for this stage</option>
          )}
        </Select>
      </Field>
      {checklist
        ? checklist.items.map((item) => (
            <Field key={item.code} label={item.question}>
              <Select
                value={answers[item.code] ?? "yes"}
                onChange={(e) => setAnswers((prev) => ({ ...prev, [item.code]: e.target.value }))}
                aria-label={item.question}
              >
                <option value="yes">Yes</option>
                <option value="no">No</option>
                <option value="na">Not applicable</option>
              </Select>
            </Field>
          ))
        : null}
      <Field label="Outcome" required>
        <Select value={outcome} onChange={(e) => setOutcome(e.target.value)}>
          <option value="sound">Sound</option>
          <option value="minor_issue">Minor issue</option>
          <option value="material_issue">Material issue</option>
        </Select>
      </Field>

      <div className="space-y-3">
        <div className="flex items-center justify-between gap-2">
          <span className="text-sm font-medium">Findings</span>
          <Button
            size="sm"
            variant="ghost"
            onClick={() =>
              setFindings((prev) => [
                ...prev,
                { category: "", severity: "minor", description: "", action: "", owner_id: legalUsers[0]?.id ?? "", due_date: "" },
              ])
            }
          >
            Add a finding
          </Button>
        </div>
        {findings.map((finding, index) => (
          <div key={index} className="space-y-2 rounded-md border p-3">
            <Field label="Category" required error={errors[`category-${index}`]}>
              <Input id={`finding-category-${index}`} value={finding.category} onChange={(e) => patchFinding(index, { category: e.target.value })} />
            </Field>
            <Field label="Severity" required>
              <Select value={finding.severity} onChange={(e) => patchFinding(index, { severity: e.target.value })}>
                <option value="minor">Minor</option>
                <option value="material">Material</option>
              </Select>
            </Field>
            <Field label="Description" required error={errors[`description-${index}`]}>
              <Textarea id={`finding-description-${index}`} value={finding.description} onChange={(e) => patchFinding(index, { description: e.target.value })} />
            </Field>
            <Field label="Corrective action" required error={errors[`action-${index}`]}>
              <Textarea id={`finding-action-${index}`} value={finding.action} onChange={(e) => patchFinding(index, { action: e.target.value })} />
            </Field>
            <Field label="Owner" required error={errors[`owner-${index}`]}>
              <Select id={`finding-owner-${index}`} value={finding.owner_id} onChange={(e) => patchFinding(index, { owner_id: e.target.value })}>
                <option value="">Choose the owner</option>
                {legalUsers.map((u) => (
                  <option key={u.id} value={u.id}>
                    {u.name}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Due date" required error={errors[`due-${index}`]}>
              <Input id={`finding-due-${index}`} type="date" value={finding.due_date} onChange={(e) => patchFinding(index, { due_date: e.target.value })} />
            </Field>
          </div>
        ))}
      </div>
      {submit.error ? (
        <Refusal title="That review was not recorded" reason={submit.error.message} reasons={Object.values(submit.error.fieldErrors ?? {})} />
      ) : null}
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="primary" disabled={submit.busy} loading={submit.busy} onClick={() => void submit.run()}>
          Record the review
        </Button>
        {Object.keys(errors).length ? (
          <span className="text-xs text-muted-foreground">Correct the marked fields to enable this.</span>
        ) : null}
      </div>
    </div>
  );
}

const CHECKLIST_STAGES = ["completed", "generated_document", "ai_output", "executed"];

function checklistServerErrors(fieldErrors: Record<string, string>): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [key, message] of Object.entries(fieldErrors)) {
    if (key === "name" || key === "agreement_type" || key === "stage" || key === "items") {
      out[key] = message;
      continue;
    }
    const match = /^items\.(\d+)\.(code|question)$/.exec(key);
    if (match) {
      out[`${match[2]}-${match[1]}`] = message;
      continue;
    }
    if (/^items\.\d+$/.test(key)) {
      out.items = out.items ?? message;
      continue;
    }
    out.form = out.form ? `${out.form} ${message}` : message;
  }
  return out;
}

function focusChecklistError(errors: Record<string, string>) {
  const itemIndexes = Object.keys(errors)
    .map((key) => /^(?:code|question)-(\d+)$/.exec(key)?.[1])
    .filter((value): value is string => value !== undefined)
    .map(Number)
    .sort((a, b) => a - b);
  const candidates: Array<{ key: string; id: string }> = [
    { key: "name", id: "checklist-name" },
    { key: "agreement_type", id: "checklist-agreement-type" },
    { key: "stage", id: "checklist-stage" },
  ];
  for (const index of itemIndexes) {
    candidates.push({ key: `code-${index}`, id: `checklist-item-code-${index}` });
    candidates.push({ key: `question-${index}`, id: `checklist-item-question-${index}` });
  }
  candidates.push({ key: "items", id: "checklist-add-item" });
  const first = candidates.find((candidate) => errors[candidate.key]);
  if (first) document.getElementById(first.id)?.focus();
}

function newestFirst(rows: QualityChecklistRow[]): QualityChecklistRow[] {
  return [...rows].sort((a, b) => {
    const byDate = (b.created_at ?? "").localeCompare(a.created_at ?? "");
    if (byDate !== 0) return byDate;
    if (b.version !== a.version) return b.version - a.version;
    return a.name.localeCompare(b.name);
  });
}

function NewChecklistVersionForm({
  checklists,
  onCreated,
  onClose,
}: Readonly<{
  checklists: QualityChecklistRow[];
  onCreated: (row: QualityChecklistRow) => void;
  onClose: () => void;
}>) {
  const bases = React.useMemo(() => {
    const active = checklists.filter((row) => row.active);
    return active.length ? active : checklists;
  }, [checklists]);
  const defaultBase = bases[0] ?? null;
  const [baseId, setBaseId] = React.useState(defaultBase?.id ?? "");
  const [name, setName] = React.useState(defaultBase?.name ?? "");
  const [agreementType, setAgreementType] = React.useState(defaultBase?.agreement_type ?? "");
  const [stage, setStage] = React.useState(defaultBase?.stage ?? "completed");
  const [activeFlag, setActiveFlag] = React.useState(true);
  const [items, setItems] = React.useState(() =>
    defaultBase && defaultBase.items.length
      ? defaultBase.items.map((item) => ({ ...item }))
      : [{ code: "", question: "" }],
  );
  const [errors, setErrors] = React.useState<Record<string, string>>({});

  const clearError = (key: string) =>
    setErrors((prev) => {
      if (!prev[key]) return prev;
      const next = { ...prev };
      delete next[key];
      return next;
    });

  const applyBase = (id: string) => {
    const row = bases.find((candidate) => candidate.id === id);
    setBaseId(id);
    if (!row) return;
    setName(row.name);
    setAgreementType(row.agreement_type ?? "");
    setStage(row.stage);
    setItems(row.items.length ? row.items.map((item) => ({ ...item })) : [{ code: "", question: "" }]);
    setErrors({});
  };

  const patchItem = (index: number, patch: Partial<{ code: string; question: string }>) => {
    setItems((prev) => prev.map((item, i) => (i === index ? { ...item, ...patch } : item)));
    if (patch.code !== undefined) clearError(`code-${index}`);
    if (patch.question !== undefined) clearError(`question-${index}`);
  };

  const clearItemErrors = () =>
    setErrors((prev) => {
      const next: Record<string, string> = {};
      for (const [key, value] of Object.entries(prev)) {
        if (!/^(?:code|question)-\d+$/.test(key) && key !== "items") next[key] = value;
      }
      return next;
    });

  const submit = useAction(async () => {
    const nextErrors: Record<string, string> = {};
    const trimmedName = name.trim();
    if (trimmedName.length < 2 || trimmedName.length > 255) {
      nextErrors.name = "Write 2 to 255 characters.";
    }
    if (agreementType.trim().length > 64) {
      nextErrors.agreement_type = "Write up to 64 characters.";
    }
    if (!CHECKLIST_STAGES.includes(stage)) {
      nextErrors.stage = "Use completed, generated_document, ai_output or executed.";
    }
    if (items.length === 0) {
      nextErrors.items = "Add at least one item.";
    } else if (items.length > 50) {
      nextErrors.items = "Use at most 50 items.";
    }
    const seenCodes = new Map<string, number>();
    items.forEach((item, index) => {
      const code = item.code.trim();
      const question = item.question.trim();
      if (code.length < 1 || code.length > 64) {
        nextErrors[`code-${index}`] = "Write 1 to 64 characters.";
      }
      if (question.length < 3 || question.length > 500) {
        nextErrors[`question-${index}`] = "Write 3 to 500 characters.";
      }
      if (code) {
        if (seenCodes.has(code)) {
          nextErrors[`code-${index}`] = nextErrors[`code-${index}`] ?? "Each code can be used once.";
        } else {
          seenCodes.set(code, index);
        }
      }
    });
    setErrors(nextErrors);
    if (Object.keys(nextErrors).length) {
      focusChecklistError(nextErrors);
      return null;
    }
    const created = await api<QualityChecklistRow>("/quality/checklists", {
      method: "POST",
      body: {
        name: trimmedName,
        agreement_type: agreementType.trim() || null,
        stage,
        items: items.map((item) => ({ code: item.code.trim(), question: item.question.trim() })),
        active: activeFlag,
      },
    });
    onCreated(created);
    return created;
  });

  React.useEffect(() => {
    if (!submit.error || submit.error.problem.code !== "validation_failed") return;
    const mapped = checklistServerErrors(submit.error.fieldErrors);
    if (Object.keys(mapped).length) {
      setErrors(mapped);
      focusChecklistError(mapped);
    }
  }, [submit.error]);

  const addItem = () => {
    if (items.length >= 50) {
      setErrors((prev) => ({ ...prev, items: "Use at most 50 items." }));
      return;
    }
    const index = items.length;
    setItems((prev) => [...prev, { code: "", question: "" }]);
    clearError("items");
    requestAnimationFrame(() => document.getElementById(`checklist-item-code-${index}`)?.focus());
  };

  const removeItem = (index: number) => {
    setItems((prev) => prev.filter((_, i) => i !== index));
    clearItemErrors();
  };

  const moveItem = (index: number, direction: -1 | 1) => {
    const target = index + direction;
    if (target < 0 || target >= items.length) return;
    setItems((prev) => {
      const next = [...prev];
      const [moved] = next.splice(index, 1);
      next.splice(target, 0, moved);
      return next;
    });
    clearItemErrors();
  };

  const serverFormError =
    submit.error && submit.error.problem.code === "validation_failed"
      ? (errors.form ?? submit.error.message)
      : null;

  return (
    <div className="space-y-4">
      {bases.length ? (
        <Field label="Start from" hint="Items copy from the selected version. Use a new name to start a separate checklist.">
          <Select value={baseId} onChange={(e) => applyBase(e.target.value)} aria-label="Start from">
            {bases.map((row) => (
              <option key={row.id} value={row.id}>
                {row.name}, version {row.version}, {labelFor(TERMS.stage, row.stage)}
              </option>
            ))}
          </Select>
        </Field>
      ) : null}
      <Field label="Name" required hint="2 to 255 characters." error={errors.name}>
        <Input
          id="checklist-name"
          value={name}
          onChange={(e) => {
            setName(e.target.value);
            clearError("name");
          }}
        />
      </Field>
      <Field label="Agreement type" hint="Optional. Up to 64 characters." error={errors.agreement_type}>
        <Input
          id="checklist-agreement-type"
          value={agreementType}
          onChange={(e) => {
            setAgreementType(e.target.value);
            clearError("agreement_type");
          }}
        />
      </Field>
      <Field label="Stage" required error={errors.stage}>
        <Select
          id="checklist-stage"
          value={stage}
          onChange={(e) => {
            setStage(e.target.value);
            clearError("stage");
          }}
          aria-label="Stage"
        >
          {CHECKLIST_STAGES.map((value) => (
            <option key={value} value={value}>
              {labelFor(TERMS.stage, value)}
            </option>
          ))}
        </Select>
      </Field>

      <div className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-sm font-medium">Items</span>
          <span className="flex items-center gap-2">
            {items.length >= 50 ? (
              <span className="text-xs text-muted-foreground">50 items maximum.</span>
            ) : null}
            <Button id="checklist-add-item" size="sm" variant="ghost" onClick={addItem}>
              Add an item
            </Button>
          </span>
        </div>
        {items.map((item, index) => (
          <div key={index} className="space-y-2 rounded-md border p-3">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-sm font-medium">Item {index + 1}</span>
              <span className="ml-auto flex flex-wrap items-center gap-1.5">
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={index === 0}
                  onClick={() => moveItem(index, -1)}
                  aria-label={`Move item ${index + 1} up`}
                >
                  Move up
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={index === items.length - 1}
                  onClick={() => moveItem(index, 1)}
                  aria-label={`Move item ${index + 1} down`}
                >
                  Move down
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  className="text-destructive"
                  onClick={() => removeItem(index)}
                  aria-label={`Remove item ${index + 1}`}
                >
                  Remove
                </Button>
              </span>
            </div>
            <Field label="Code" required hint="1 to 64 characters." error={errors[`code-${index}`]}>
              <Input
                id={`checklist-item-code-${index}`}
                value={item.code}
                onChange={(e) => patchItem(index, { code: e.target.value })}
              />
            </Field>
            <Field label="Question" required hint="3 to 500 characters." error={errors[`question-${index}`]}>
              <Textarea
                id={`checklist-item-question-${index}`}
                value={item.question}
                onChange={(e) => patchItem(index, { question: e.target.value })}
              />
            </Field>
          </div>
        ))}
        {errors.items ? <div className="text-xs text-destructive">{errors.items}</div> : null}
      </div>

      <label htmlFor="checklist-active" className="flex items-center gap-2 text-sm">
        <input
          id="checklist-active"
          type="checkbox"
          checked={activeFlag}
          onChange={(e) => setActiveFlag(e.target.checked)}
        />
        Make this version active
      </label>

      {submit.error && submit.error.problem.code !== "validation_failed" ? (
        <Refusal
          title="That version was not created"
          reason={submit.error.message}
          reasons={Object.values(submit.error.fieldErrors ?? {})}
        />
      ) : null}
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="primary" disabled={submit.busy} loading={submit.busy} onClick={() => void submit.run()}>
          Create new version
        </Button>
        <Button disabled={submit.busy} onClick={onClose}>
          Cancel
        </Button>
        {serverFormError ? (
          <span className="text-xs text-destructive">{serverFormError}</span>
        ) : Object.keys(errors).length ? (
          <span className="text-xs text-muted-foreground">Correct the marked fields and try again.</span>
        ) : null}
      </div>
    </div>
  );
}

const CHECKLIST_COLS = "minmax(0,1.6fr) 4.5rem 8.5rem 4.5rem 9rem 10rem 6.5rem 4.5rem";

function ChecklistManager({
  rows,
  loading,
  errorMessage,
  users,
  canManage,
  onReload,
}: Readonly<{
  rows: QualityChecklistRow[];
  loading: boolean;
  errorMessage?: string | null;
  users: UserRow[];
  canManage: boolean;
  onReload: () => void;
}>) {
  const [stageFilter, setStageFilter] = React.useState("all");
  const [viewing, setViewing] = React.useState<QualityChecklistRow | null>(null);
  const [creating, setCreating] = React.useState(false);
  const [createdMessage, setCreatedMessage] = React.useState<string | null>(null);

  const sorted = React.useMemo(() => newestFirst(rows), [rows]);
  const filtered = React.useMemo(
    () => (stageFilter === "all" ? sorted : sorted.filter((row) => row.stage === stageFilter)),
    [sorted, stageFilter],
  );
  const paged = usePaged(filtered);

  const creatorName = (row: QualityChecklistRow) => {
    if (!row.created_by_id) return "Not recorded";
    return users.find((user) => user.id === row.created_by_id)?.name ?? row.created_by_id.slice(0, 8);
  };

  return (
    <>
      {createdMessage ? (
        <Notice tone="good" title="New checklist version created">
          {createdMessage}
        </Notice>
      ) : null}
      <Card>
        <CardHeader
          title="Checklists"
          subtitle="Quality sampling checklists. A new version copies the active items, so edit the copy."
          actions={
            canManage ? (
              <Button variant="primary" onClick={() => setCreating(true)}>
                New version
              </Button>
            ) : null
          }
        />
        <div className="border-b px-4 py-3 sm:px-5">
          <FilterSelect
            label="Stage"
            value={stageFilter}
            onChange={setStageFilter}
            options={[
              { id: "all", label: "All" },
              ...CHECKLIST_STAGES.map((value) => ({ id: value, label: labelFor(TERMS.stage, value) })),
            ]}
          />
        </div>
        <DataTable minWidth="62rem" label="Quality checklists">
          <Row cols={CHECKLIST_COLS} head>
            <div>Name</div>
            <div>Version</div>
            <div>Stage</div>
            <div>Items</div>
            <div>Created by</div>
            <div>Created at</div>
            <div>Status</div>
            <div>View</div>
          </Row>
          <DataState
            loading={loading}
            errorMessage={errorMessage}
            errorTitle="The checklists are not available to you"
            isEmpty={filtered.length === 0}
            emptyTitle="No checklists match these filters"
            emptyDetail="Create a new version to add the first checklist."
          >
            {paged.pageRows.map((row) => (
              <Row key={row.id} cols={CHECKLIST_COLS}>
                <div className="min-w-0">
                  <div className="truncate text-sm font-medium" title={row.name}>
                    {row.name}
                  </div>
                  <div className="truncate text-xs text-muted-foreground">
                    {row.agreement_type ? `Agreement type ${row.agreement_type}` : "No agreement type"}
                  </div>
                </div>
                <div className="text-sm tabular-nums">{row.version}</div>
                <div className="truncate text-sm">{labelFor(TERMS.stage, row.stage)}</div>
                <div className="text-sm tabular-nums">{row.items.length}</div>
                <div className="truncate text-sm" title={row.created_by_id ?? undefined}>
                  {creatorName(row)}
                </div>
                <div className="whitespace-nowrap text-sm">{formatDateTime(row.created_at)}</div>
                <div>
                  <Pill tone={row.active ? "good" : "neutral"}>{row.active ? "Active" : "Inactive"}</Pill>
                </div>
                <div>
                  <Button size="sm" variant="ghost" onClick={() => setViewing(row)}>
                    View
                  </Button>
                </div>
              </Row>
            ))}
          </DataState>
        </DataTable>
        {paged.total > paged.pageSize ? (
          <div className="border-t px-4 py-3 sm:px-5">
            <Pagination
              page={paged.page}
              pageSize={paged.pageSize}
              total={paged.total}
              noun="checklists"
              onPage={paged.setPage}
            />
          </div>
        ) : null}
      </Card>

      <Modal
        open={viewing !== null}
        title={viewing ? `${viewing.name}, version ${viewing.version}` : "Checklist"}
        subtitle={
          viewing
            ? `${labelFor(TERMS.stage, viewing.stage)}. ${viewing.items.length} items. ${viewing.active ? "Active" : "Inactive"}.`
            : undefined
        }
        width="lg"
        onClose={() => setViewing(null)}
        footer={<Button onClick={() => setViewing(null)}>Close</Button>}
      >
        {viewing ? (
          <ol className="space-y-2">
            {viewing.items.map((item, index) => (
              <li key={`${item.code}-${index}`} className="rounded-md border p-3 text-sm">
                <span className="font-medium">{index + 1}. </span>
                <span className="font-mono text-xs">{item.code}</span>
                <span className="mt-1 block leading-relaxed">{item.question}</span>
              </li>
            ))}
          </ol>
        ) : null}
      </Modal>

      <Modal
        open={creating && canManage}
        title="New checklist version"
        subtitle="Copies the active version items. Edit, add, remove or reorder, then create the new version."
        width="lg"
        onClose={() => setCreating(false)}
      >
        {creating && canManage ? (
          <NewChecklistVersionForm
            checklists={sorted}
            onClose={() => setCreating(false)}
            onCreated={(created) => {
              setCreating(false);
              setCreatedMessage(`${created.name}, version ${created.version}, was created.`);
              onReload();
            }}
          />
        ) : null}
      </Modal>
    </>
  );
}

const SAMPLE_COLS = "6rem minmax(0,1fr) 8.5rem 9rem 13.5rem";

export function QualityReview({ entity }: Readonly<{ entity: string }>) {
  const { has } = useRoles();
  const [period, setPeriod] = React.useState("all");
  const [selection, setSelection] = React.useState("all");
  const [status, setStatus] = React.useState("all");
  const [reviewing, setReviewing] = React.useState<QualitySampleRow | null>(null);
  const [runPeriod, setRunPeriod] = React.useState(previousMonth());
  const [runError, setRunError] = React.useState<string | null>(null);

  const params = query({
    period: period === "all" ? null : period,
    selection: selection === "all" ? null : selection,
    status: status === "all" ? null : status,
  });
  const samples = useApi<QualitySampleRow[]>(`/quality/samples${params}`, [entity, period, selection, status]);
  const checklists = useApi<QualityChecklistRow[]>("/quality/checklists", [entity]);
  const findings = useApi<QualityFindingRow[]>("/quality/findings", [entity]);
  const canReview = has("counsel", "head_of_legal");
  const users = useApi<UserRow[]>(canReview ? "/users" : null, [entity, canReview]);
  const report = useApi<QualityReport>("/quality/report", [entity]);

  const rows = React.useMemo(() => samples.data ?? [], [samples.data]);
  const paged = usePaged(rows);
  const reportPeriods = report.data?.periods;
  const periods = React.useMemo(() => {
    const known = new Set((reportPeriods ?? []).map((p) => p.period));
    if (period !== "all") known.add(period);
    return [...known].sort().reverse();
  }, [reportPeriods, period]);
  const canRun = has("head_of_legal");
  const canManageChecklists = has("head_of_legal");
  const canReadChecklists = has("counsel", "head_of_legal", "auditor");

  const runSampling = useAction(async () => {
    setRunError(null);
    if (!/^\d{4}-\d{2}$/.test(runPeriod)) {
      setRunError("Give the month as YYYY-MM.");
      return;
    }
    await api("/quality/samples/select", { method: "POST", body: { period: runPeriod } });
    samples.reload();
    report.reload();
  });

  const reloadAll = () => {
    samples.reload();
    findings.reload();
    report.reload();
  };

  return (
    <div className="space-y-6">
      <Notice tone="info" title="Sampling">
        High-risk completed matters are all included. Other completed matters are sampled at random at 10%, minimum 3 and maximum 20. AI outputs and executed contracts are sampled at 5%, minimum 2. Results are indicative.
      </Notice>

      {canRun ? (
        <div className="flex flex-wrap items-end gap-2">
          <Field label="Month to sample" hint="Sampling runs monthly for the previous month.">
            <Input type="month" value={runPeriod} onChange={(e) => setRunPeriod(e.target.value)} aria-label="Month to sample" />
          </Field>
          <Button variant="primary" disabled={runSampling.busy || !runPeriod} loading={runSampling.busy} onClick={() => void runSampling.run()}>
            Run sampling
          </Button>
          {!runPeriod ? <span className="text-xs text-muted-foreground">Choose a month to enable this.</span> : null}
        </div>
      ) : null}
      {runError || runSampling.error ? (
        <Refusal title="Sampling was not run" reason={runError ?? runSampling.error?.message ?? "Try again."} />
      ) : null}

      <FilterBar>
        <Chips
          label="Status"
          active={status}
          onChange={setStatus}
          options={[
            { id: "all", label: "All" },
            { id: "pending", label: "Pending" },
            { id: "reviewed", label: "Reviewed" },
          ]}
        />
        <div className="flex flex-wrap items-center gap-3">
          <FilterSelect
            label="Period"
            value={period}
            onChange={setPeriod}
            options={[{ id: "all", label: "All" }, ...periods.map((p) => ({ id: p, label: p }))]}
          />
          <FilterSelect
            label="Selection"
            value={selection}
            onChange={setSelection}
            options={[
              { id: "all", label: "All" },
              { id: "high_risk", label: "High risk" },
              { id: "random", label: "Random" },
              { id: "targeted", label: "Targeted" },
              { id: "auto_issue", label: "Auto-issued" },
            ]}
          />
        </div>
      </FilterBar>

      <Card>
        <CardHeader title="Samples" subtitle="Records selected for quality review." />
        <DataTable minWidth="54rem" label="Quality samples">
          <Row cols={SAMPLE_COLS} head>
            <div>Period</div>
            <div>Record</div>
            <div>Selection</div>
            <div>Stage</div>
            <div>Review</div>
          </Row>
          <DataState
            loading={samples.loading}
            errorMessage={samples.error?.message}
            errorTitle="The quality samples are not available to you"
            isEmpty={rows.length === 0}
            emptyTitle="No samples match these filters"
          >
            {paged.pageRows.map((row) => (
              <Row key={row.id} cols={SAMPLE_COLS}>
                <div className="whitespace-nowrap text-sm">{row.period}</div>
                <div className="min-w-0">
                  <div className="truncate text-sm" title={row.object_reference}>{row.object_reference}</div>
                  <div className="truncate text-xs text-muted-foreground" title={row.reason}>{row.reason}</div>
                </div>
                <div>
                  <Pill tone={row.selection === "high_risk" ? "bad" : "neutral"}>
                    {labelFor(SELECTION_LABELS, row.selection ?? "random")}
                  </Pill>
                </div>
                <div className="truncate text-sm">{labelFor(TERMS.stage, STAGE_FOR_TYPE[row.object_type] ?? row.object_type)}</div>
                <div className="flex flex-nowrap items-center gap-2 whitespace-nowrap">
                  <Pill tone={row.reviewed ? "good" : "warn"}>
                    {row.reviewed ? labelFor(OUTCOME_LABELS, row.outcome ?? "reviewed") : "Awaiting review"}
                  </Pill>
                  {canReview && !row.reviewed ? (
                    <Button size="sm" variant="ghost" className="whitespace-nowrap" onClick={() => setReviewing(row)}>
                      Review
                    </Button>
                  ) : null}
                </div>
              </Row>
            ))}
          </DataState>
        </DataTable>
        {paged.total > paged.pageSize ? (
          <div className="border-t px-4 py-3 sm:px-5">
            <Pagination
              page={paged.page}
              pageSize={paged.pageSize}
              total={paged.total}
              noun="samples"
              onPage={paged.setPage}
            />
          </div>
        ) : null}
      </Card>

      {canReadChecklists ? (
        <ChecklistManager
          rows={checklists.data ?? []}
          loading={checklists.loading}
          errorMessage={checklists.error?.message}
          users={users.data ?? []}
          canManage={canManageChecklists}
          onReload={checklists.reload}
        />
      ) : null}

      <Modal
        open={reviewing !== null}
        title="Review sample"
        subtitle="Use the checklist for this stage. Findings need an owner and a future due date."
        width="lg"
        onClose={() => setReviewing(null)}
        footer={
          <Button onClick={() => setReviewing(null)}>Cancel</Button>
        }
      >
        {reviewing ? (
          <ReviewForm
            sample={reviewing}
            checklists={checklists.data ?? []}
            users={users.data ?? []}
            entity={entity}
            onDone={reloadAll}
            onClose={() => setReviewing(null)}
          />
        ) : null}
        <p className="mt-3 text-xs text-muted-foreground">Recording happens inside the form when you submit. Close this dialog to cancel.</p>
      </Modal>

      <Card>
        <CardHeader title="Findings" subtitle="Corrective actions and independent verification." />
        <CardBody>
          {findings.loading ? (
            <Spinner />
          ) : findings.error ? (
            <Refusal title="Findings are not available to you" reason={findings.error.message} />
          ) : (
            <FindingsList findings={findings.data ?? []} samples={rows} users={users.data ?? []} onChanged={reloadAll} />
          )}
        </CardBody>
      </Card>

      <Card>
        <CardHeader title="Trend report" subtitle="Counts by period. There is no single quality score." />
        <CardBody className="space-y-3">
          {report.loading ? (
            <Spinner />
          ) : report.error ? (
            <Refusal title="The trend report is not available to you" reason={report.error.message} />
          ) : report.data ? (
            <>
              <Notice tone="info" title="Limitations">
                {report.data.limitations}
              </Notice>
              {report.data.periods.length ? (
                <ul className="space-y-2 text-sm">
                  {report.data.periods.map((p) => (
                    <li key={p.period} className="rounded-md border p-3">
                      <span className="font-medium">{p.period}</span>: {p.samples} sampled, {p.findings_total} findings.{" "}
                      Open {p.open}, overdue {p.overdue}, closed {p.closed}. Population:{" "}
                      {Object.entries(p.population)
                        .map(([k, v]) => `${labelFor(TERMS.stage, k.replace("_pool", ""))} ${v}`)
                        .join(", ") || "No data"}
                      . Findings by severity:{" "}
                      {Object.entries(p.findings_by_severity)
                        .map(([k, v]) => `${k === "material" ? "Material" : "Minor"} ${v}`)
                        .join(", ") || "none"}
                      .
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-sm text-muted-foreground">No data for this period.</p>
              )}
              <p className="text-xs text-muted-foreground">
                Based on {report.data.totals.samples} records. Updated {formatDate(new Date().toISOString())}.
              </p>
            </>
          ) : null}
        </CardBody>
      </Card>
    </div>
  );
}
