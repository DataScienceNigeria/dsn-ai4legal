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
import { formatDate } from "@/lib/utils";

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
