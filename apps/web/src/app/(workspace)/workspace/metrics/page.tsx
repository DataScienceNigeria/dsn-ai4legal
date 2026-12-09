"use client";

import Link from "next/link";
import * as React from "react";

import { QualityReview } from "@/components/app/quality-review";
import { useRoles, useSession } from "@/components/app/session";
import {
  Button,
  Card,
  CardBody,
  CardHeader,
  DataState,
  DataTable,
  Empty,
  Field,
  Input,
  Kpi,
  Modal,
  Mono,
  Notice,
  PageTitle,
  Pagination,
  Pill,
  Refusal,
  Row,
  Tabs,
  usePaged,
} from "@/components/ui";
import { AGREEMENT_TYPE_LABELS, COUNTERPARTY_CLASS_LABELS, labelFor } from "@/lib/copy";
import { api, query } from "@/lib/api";
import { useAction, useApi } from "@/lib/hooks";
import type {
  CatalogueEntry,
  DeviationPattern,
  ExposureReport,
  InboxAccuracy,
  KpiRow,
  ReportMeta,
  ReportRecord,
} from "@/lib/types";
import { cn, formatDate, formatDateTime, percent } from "@/lib/utils";

const KPI_COLS = "minmax(0,1fr) 6.5rem 8.5rem 5.5rem 6.5rem 5rem";
const PATTERN_COLS = "minmax(9rem,1fr) 10rem 6.25rem 6.25rem 6.25rem 6.875rem 7.5rem";
const ACCURACY_COLS = "minmax(0,1fr) 6.875rem 6.875rem 8.125rem 8.125rem 6.25rem";

function trackTone(onTrack: boolean | null) {
  if (onTrack === null) return "neutral" as const;
  return onTrack ? ("good" as const) : ("bad" as const);
}

function trackLabel(onTrack: boolean | null) {
  if (onTrack === null) return "No reading";
  return onTrack ? "On track" : "Behind";
}

function unitSuffix(unit: string): string {
  return unit === "percent" || unit === "per cent" ? "%" : "";
}

type CatalogueResponse = { metrics?: CatalogueEntry[]; catalogue?: CatalogueEntry[] };

function periodText(meta: ReportMeta | undefined, entry: CatalogueEntry | undefined, fallback: string): string {
  if (meta?.period_start && meta?.period_end) return `${formatDate(meta.period_start)} to ${formatDate(meta.period_end)}`;
  if (entry?.period_days) return `Last ${entry.period_days} days`;
  return entry?.period ?? fallback;
}

function FigureNote({
  what,
  meta,
  entry,
  fallbackPeriod = "All time",
  perRow = false,
}: Readonly<{ what: string; meta?: ReportMeta; entry?: CatalogueEntry; fallbackPeriod?: string; perRow?: boolean }>) {
  return (
    <div className="border-b px-4 py-3 text-xs text-muted-foreground">
      <p>
        <span className="font-medium text-foreground">What this counts:</span> {what}
      </p>
      <p className="mt-0.5">
        Period: {periodText(meta, entry, fallbackPeriod)}
        {meta ? (
          <>
            {meta.population === null ? ` · ${perRow ? "Record counts shown per row" : "Record count not measured"}` : ` · Based on ${meta.population} records`}
            {` · Updated ${formatDateTime(meta.generated_at)}`}
            {meta.excluded ? ` · Excluded ${meta.excluded.non_live} non-live and ${meta.excluded.cancelled} cancelled` : ""}
          </>
        ) : null}
      </p>
      {entry ? (
        <details className="mt-1.5">
          <summary className="cursor-pointer font-medium text-foreground">About this figure</summary>
          <div className="mt-1 space-y-0.5">
            <p>{entry.name}, version {entry.version}.</p>
            <p>Numerator: {entry.numerator}. Denominator: {entry.denominator}. Unit: {entry.unit}.</p>
            <p>Start: {entry.start_event}. End: {entry.end_event}.</p>
            <p>Included: {entry.inclusions}.</p>
            <p>Excluded: {entry.exclusions}.</p>
            <p>Owner role: {labelFor({}, entry.owner_role)}. Source: {entry.source}.</p>
          </div>
        </details>
      ) : null}
    </div>
  );
}

function RecordsModal({
  metric,
  title,
  onClose,
}: Readonly<{ metric: string | null; title: string; onClose: () => void }>) {
  const records = useApi<{ records?: ReportRecord[]; total?: number }>(
    metric ? `/reports/records${query({ metric })}` : null,
    [metric],
  );
  const rows = records.data?.records ?? [];
  return (
    <Modal open={metric !== null} title={title} subtitle="The records behind this figure." width="lg" onClose={onClose} footer={<Button onClick={onClose}>Close</Button>}>
      {records.loading ? (
        <p className="text-sm text-muted-foreground">Loading records.</p>
      ) : records.error ? (
        <Refusal title="Records are not available" reason={records.error.message} />
      ) : (
        <div className="space-y-2">
          <p className="text-xs text-muted-foreground">Based on {records.data?.total ?? rows.length} records.</p>
          {rows.length ? (
            <ul className="space-y-2">
              {rows.map((row) => (
                <li key={row.id} className="text-sm">
                  <Link href={row.link} className="font-medium text-brand hover:underline" onClick={onClose}>
                    {row.reference}
                  </Link>{" "}
                  <span>{row.title}</span>{" "}
                  <span className="text-xs text-muted-foreground">{labelFor({}, row.status)}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-muted-foreground">No records.</p>
          )}
        </div>
      )}
    </Modal>
  );
}

function show(value: number | null | undefined): string {
  return value === null || value === undefined ? "No data" : String(value);
}

/*
  Recording a baseline and a target.

  Both were seeded, and eight of the ten arrived empty, which left most of the
  table reading "not set" against a target nobody could be held to. Neither
  number is one a system can work out: the current figure comes from what
  actually happened, the baseline is what the team was doing before, and the
  target is what they have agreed to aim at. The last two are somebody's
  judgement, so somebody has to be able to write them down.

  The capture date is stamped rather than asked for. It is the date the reading
  was entered, and a reading entered today did not come from last quarter.
*/
function EditBaseline({ row, onSaved }: Readonly<{ row: KpiRow; onSaved: () => void }>) {
  const [open, setOpen] = React.useState(false);
  const [baseline, setBaseline] = React.useState(row.baseline?.toString() ?? "");
  const [target, setTarget] = React.useState(row.phase_1_target?.toString() ?? "");

  const save = useAction(async () => {
    await api(`/reports/kpi/${row.code}`, {
      method: "PUT",
      body: {
        baseline_value: baseline === "" ? null : Number(baseline),
        target: target === "" ? null : Number(target),
        clear_baseline: baseline === "",
      },
    });
    setOpen(false);
    onSaved();
  });

  return (
    <>
      <Button size="sm" variant="ghost" onClick={() => setOpen(true)}>
        {row.baseline === null ? "Set" : "Edit"}
      </Button>
      <Modal
        open={open}
        title={row.name}
        subtitle={row.measurement_method}
        onClose={() => setOpen(false)}
        footer={
          <>
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button variant="primary" disabled={save.busy} loading={save.busy} onClick={() => void save.run()}>
              Record it
            </Button>
          </>
        }
      >
        {save.error ? (
          <Refusal
            title="That was not recorded"
            reason={save.error.message}
            reasons={save.error.reasons}
          />
        ) : null}

        <Notice tone="info" title="The current figure is not editable">
          {row.current === null
            ? "The platform does not measure this one yet, so the current column stays empty whatever is set here."
            : `The platform measures it from what happened: ${row.current}${unitSuffix(row.unit)} at the moment.`}
        </Notice>

        <div className="grid gap-3 sm:grid-cols-2">
          <Field
            label={`Baseline, ${row.unit}`}
            hint="What the team was doing before. Leave empty to clear it."
          >
            <Input
              type="number"
              min={0}
              step="any"
              value={baseline}
              onChange={(event) => setBaseline(event.target.value)}
            />
          </Field>
          <Field
            label={`Target, ${row.unit}`}
            hint={row.direction === "down" ? "Lower is better." : "Higher is better."}
          >
            <Input
              type="number"
              min={0}
              step="any"
              value={target}
              onChange={(event) => setTarget(event.target.value)}
            />
          </Field>
        </div>

        {row.baseline_captured_on ? (
          <p className="text-xs text-muted-foreground">
            {`The current baseline was recorded on ${formatDate(row.baseline_captured_on)}. Saving a new figure stamps today.`}
          </p>
        ) : null}
      </Modal>
    </>
  );
}

function Measure({
  row,
  canEdit,
  onSaved,
  entry,
  onViewRecords,
}: Readonly<{
  row: KpiRow;
  canEdit: boolean;
  onSaved: () => void;
  entry?: CatalogueEntry;
  onViewRecords?: (code: string, title: string) => void;
}>) {
  const suffix = unitSuffix(row.unit);
  const shown = row.current === null ? "No data" : `${row.current}${suffix}`;

  return (
    <Row cols={KPI_COLS}>
      {/*
        The code was the third line of every row and nobody reads it. It names
        a KPI in a PRD, and the KPI is already named in full on the line above
        in the words the team uses for it. It stays on the record and off the
        screen.
      */}
      <div className="min-w-0">
        <div className="truncate text-sm font-medium leading-snug" title={row.name}>
          {row.name}
        </div>
        <div
          className="mt-0.5 truncate text-xs leading-snug text-muted-foreground"
          title={entry?.what_this_counts ?? row.measurement_method}
        >
          {entry?.what_this_counts ?? row.measurement_method}
        </div>
        {entry ? (
          <div className="mt-0.5 flex items-start gap-3 text-xs text-muted-foreground">
            {entry ? (
              <details className="min-w-0">
                <summary className="cursor-pointer">About this figure</summary>
                <span>
                  {entry.numerator}. {entry.inclusions}. Excluded: {entry.exclusions}. Source: {entry.source}.
                </span>
              </details>
            ) : null}
            {entry?.drill_down && onViewRecords ? (
              <button
                type="button"
                className="shrink-0 font-medium text-foreground hover:underline"
                onClick={() => onViewRecords(row.code, row.name)}
              >
                View records
              </button>
            ) : null}
          </div>
        ) : null}
      </div>
      <div className="text-sm">
        {row.baseline === null ? (
          <span className="text-xs text-muted-foreground">Not set</span>
        ) : (
          <>
            {`${row.baseline}${suffix}`}
            {row.baseline_captured_on ? (
              <div className="whitespace-nowrap text-xs text-muted-foreground">
                {formatDate(row.baseline_captured_on)}
              </div>
            ) : null}
          </>
        )}
      </div>
      <div className={cn("text-sm", row.current !== null && "font-medium")}>
        {row.current === null ? (
          <span className="text-xs text-muted-foreground">{shown}</span>
        ) : (
          shown
        )}
        {row.current === null ? null : (
          <div className="whitespace-nowrap text-xs text-muted-foreground">
            {row.meta?.population == null ? "Record count not measured" : `Based on ${row.meta.population} records`}
          </div>
        )}
      </div>
      <div className="text-sm">
        {row.phase_1_target === null ? (
          <span className="text-xs text-muted-foreground">Not set</span>
        ) : (
          `${row.phase_1_target}${suffix}`
        )}
      </div>
      <div>
        <Pill tone={trackTone(row.on_track)}>{trackLabel(row.on_track)}</Pill>
      </div>
      <div className="text-right">
        {canEdit ? <EditBaseline row={row} onSaved={onSaved} /> : null}
      </div>
    </Row>
  );
}

function Improvement({ entity, catalogue }: Readonly<{ entity: string; catalogue: Record<string, CatalogueEntry> }>) {
  const { has } = useRoles();
  const [includeNonLive, setIncludeNonLive] = React.useState(false);
  const [recordMetric, setRecordMetric] = React.useState<string | null>(null);
  const [recordTitle, setRecordTitle] = React.useState("");
  const kpis = useApi<{ rows?: KpiRow[]; items?: KpiRow[]; meta?: ReportMeta }>(
    includeNonLive ? "/reports/kpi?include_non_live=true" : "/reports/kpi",
    [entity, includeNonLive],
  );
  const rows = kpis.data?.rows ?? kpis.data?.items ?? [];

  // Setting the number the team is measured against is the lead's, like every
  // other decision the team is then held to.
  const canEdit = has("head_of_legal", "admin");
  const unset = rows.filter((row) => row.baseline === null).length;

  return (
    <div className="space-y-4">
      {unset > 0 ? (
        <Notice
          tone="warn"
          title={`${unset} measures need a baseline`}
        >
          {canEdit
            ? "Set a baseline before using current results to assess improvement."
            : "A target is not accepted as met without one. The legal lead records them."}
        </Notice>
      ) : null}

      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={includeNonLive}
          onChange={(event) => setIncludeNonLive(event.target.checked)}
        />
        <span>
          Include test and demo records
          <span className="text-muted-foreground">
            {" "}
            (off by default; these records are not the team&apos;s work)
          </span>
        </span>
      </label>

      <Card>
        <CardHeader title="Performance against baseline and target" />
        <FigureNote what="Median times and overdue counts measured against a recorded baseline and target. Each row shows the records it was measured from." meta={kpis.data?.meta} perRow entry={catalogue["LOP-KPI-01"]} />
        <RecordsModal metric={recordMetric} title={recordTitle} onClose={() => setRecordMetric(null)} />
        <DataTable minWidth="64rem" label="Performance against baseline and target">
            <Row cols={KPI_COLS} head>
              <div>Measure</div>
              <div>Baseline</div>
              <div>Current</div>
              <div>Target</div>
              <div>Status</div>
              <div className="text-right">{canEdit ? "Record" : ""}</div>
            </Row>
            <DataState
              loading={kpis.loading}
              errorMessage={kpis.error?.message}
              errorTitle="KPIs are not available to you"
              isEmpty={rows.length === 0}
              emptyTitle="No measure is in the register"
            >
              {rows.map((row) => (
                <Measure
                  key={row.code}
                  row={row}
                  canEdit={canEdit}
                  onSaved={kpis.reload}
                  entry={catalogue[row.code]}
                  onViewRecords={(code, title) => {
                    setRecordMetric(code);
                    setRecordTitle(title);
                  }}
                />
              ))}
            </DataState>
        </DataTable>
      </Card>
    </div>
  );
}

function ConcededClauses({ report }: Readonly<{ report: ExposureReport }>) {
  return (
    <Card>
      <CardHeader title="Clauses accepted outside the house position" />
      <FigureNote what="Accepted findings grouped by clause category." meta={report.meta} fallbackPeriod="All time" />
      <DataTable minWidth="35rem" label="Clauses accepted outside the house position">
          <Row cols="minmax(0,1fr) 7.5rem 11.25rem" head>
            <div>Clause</div>
            <div>Conceded</div>
            <div>Critical or material</div>
          </Row>
          <DataState
            loading={false}
            isEmpty={report.clauses_conceded.length === 0}
            emptyTitle="No concession has been recorded"
          >
            {report.clauses_conceded.map((row) => (
              <Row key={row.clause_category} cols="minmax(0,1fr) 7.5rem 11.25rem">
                <div className="text-sm">{row.clause_category}</div>
                <div className="text-sm">{row.conceded}</div>
                <div>
                  <Pill tone={row.critical_or_material > 0 ? "bad" : "neutral"}>
                    {row.critical_or_material}
                  </Pill>
                </div>
              </Row>
            ))}
          </DataState>
      </DataTable>
    </Card>
  );
}

function Exposure({ entity, catalogue }: Readonly<{ entity: string; catalogue: Record<string, CatalogueEntry> }>) {
  const [includeNonLive, setIncludeNonLive] = React.useState(false);
  const [recordMetric, setRecordMetric] = React.useState<string | null>(null);
  const [recordTitle, setRecordTitle] = React.useState("");
  const report = useApi<ExposureReport>(
    includeNonLive ? "/reports/exposure?include_non_live=true" : "/reports/exposure",
    [entity, includeNonLive],
  );
  const data = report.data;

  return (
    <DataState
      loading={report.loading}
      errorMessage={report.error?.message}
      errorTitle="Exposure reporting is not available to you"
      isEmpty={data === null}
      emptyTitle="Nothing to report"
    >
      {data ? (
        <div className="space-y-6">
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={includeNonLive} onChange={(e) => setIncludeNonLive(e.target.checked)} />
            <span>Include test and demo records <span className="text-muted-foreground">(off by default)</span></span>
          </label>
          <FigureNote what="Accepted deviations and contracts on an unusual liability position." meta={data.meta} entry={catalogue["exposure.deviations_accepted"]} />
          <RecordsModal metric={recordMetric} title={recordTitle} onClose={() => setRecordMetric(null)} />
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <Kpi label="Deviations accepted" value={show(data.deviations_accepted)} />
              <Button size="sm" variant="ghost" onClick={() => { setRecordMetric("exposure.deviations_accepted"); setRecordTitle("Deviations accepted"); }}>View records</Button>
            </div>
            <div>
              <Kpi
                label="Unusual liability positions"
                value={data.unusual_liability_positions.length}
                tone={data.unusual_liability_positions.length > 0 ? "warn" : "neutral"}
              />
              <Button size="sm" variant="ghost" onClick={() => { setRecordMetric("exposure.unusual_liability"); setRecordTitle("Unusual liability positions"); }}>View records</Button>
            </div>
          </div>

          <Notice tone="info">Review accepted deviations and unusual contract positions.</Notice>

          <ConcededClauses report={data} />

          {/*
            Obligations falling due were counted here and are not exposure.
            This tab answers what we agreed to that was not our position; an
            obligation inside its notice period is work nobody has done yet,
            which is a different question wearing the same clothes. The
            deadlines that are legal's own reach the calendar feed and the
            reminders instead.
          */}
          <Card>
            <CardHeader
              title="Contracts on an unusual liability position"
              subtitle="Contracts with an accepted material liability deviation or no liability cap."
            />
            <CardBody>
              {data.unusual_liability_positions.length === 0 ? (
                <Empty title="Every executed agreement sits on a house or approved fallback position" />
              ) : (
                <ul className="space-y-3">
                  {data.unusual_liability_positions.map((row) => (
                    <li key={row.reference} className="text-sm">
                      <Mono>{row.reference}</Mono>
                      <div className="mt-0.5">{row.reason}</div>
                      <div className="text-xs text-muted-foreground">
                        {labelFor(AGREEMENT_TYPE_LABELS, row.agreement_type)}
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </CardBody>
          </Card>
        </div>
      ) : null}
    </DataState>
  );
}

function ConcessionRate({ rate }: Readonly<{ rate: number | null }>) {
  if (rate === null) return <span className="text-xs text-muted-foreground">Undecided</span>;
  return <Pill tone={rate > 0.5 ? "warn" : "neutral"}>{percent(rate)}</Pill>;
}

function Patterns({ entity, catalogue }: Readonly<{ entity: string; catalogue: Record<string, CatalogueEntry> }>) {
  const [includeNonLive, setIncludeNonLive] = React.useState(false);
  const patterns = useApi<{ rows?: DeviationPattern[]; items?: DeviationPattern[]; meta?: ReportMeta }>(
    includeNonLive ? "/reports/deviation-patterns?include_non_live=true" : "/reports/deviation-patterns",
    [entity, includeNonLive],
  );
  const rows = React.useMemo(
    () => patterns.data?.rows ?? patterns.data?.items ?? [],
    [patterns.data],
  );
  const paged = usePaged(rows);

  return (
    <div className="space-y-3">
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={includeNonLive} onChange={(e) => setIncludeNonLive(e.target.checked)} />
        <span>Include test and demo records <span className="text-muted-foreground">(off by default)</span></span>
      </label>
    <Card>
      <CardHeader
        title="Clause negotiation patterns"
        subtitle="See which clauses are challenged and how those points were resolved."
      />
      <FigureNote what="Findings by clause category and counterparty class, with the concession rate on decided findings." meta={patterns.data?.meta} entry={catalogue["patterns.deviation_patterns"]} />
      <DataTable minWidth="51.25rem" label="Clause negotiation patterns">
          <Row cols={PATTERN_COLS} head>
            <div>Clause</div>
            <div>Counterparty class</div>
            <div>Challenged</div>
            <div>Accepted</div>
            <div>Rejected</div>
            <div>Undecided</div>
            <div>Concession rate</div>
          </Row>
          <DataState
            loading={patterns.loading}
            errorMessage={patterns.error?.message}
            errorTitle="Pattern reporting is not available to you"
            isEmpty={rows.length === 0}
            emptyTitle="No review finding has been recorded yet"
          >
            {paged.pageRows.map((row) => (
              <Row key={`${row.clause_category}-${row.counterparty_class}`} cols={PATTERN_COLS}>
                <div className="truncate text-sm" title={row.clause_category}>{row.clause_category}</div>
                <div className="truncate text-sm">{labelFor(COUNTERPARTY_CLASS_LABELS, row.counterparty_class)}</div>
                <div className="text-sm">{row.challenged}</div>
                <div className="text-sm">{row.accepted}</div>
                <div className="text-sm">{row.rejected}</div>
                <div className={cn("text-sm", row.undecided > 0 && "text-warning")}>
                  {row.undecided}
                </div>
                <div>
                  <ConcessionRate rate={row.concession_rate} />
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
            noun="patterns"
            onPage={paged.setPage}
          />
        </div>
      ) : null}
    </Card>
    </div>
  );
}

function PrecisionCell({ value }: Readonly<{ value: number | null }>) {
  if (value === null) return <span className="text-xs text-muted-foreground">No reading</span>;
  return <Pill tone={value >= 0.85 ? "good" : "warn"}>{percent(value)}</Pill>;
}

function Accuracy({ entity, catalogue }: Readonly<{ entity: string; catalogue: Record<string, CatalogueEntry> }>) {
  const [includeNonLive, setIncludeNonLive] = React.useState(false);
  const accuracy = useApi<InboxAccuracy>(
    includeNonLive ? "/reports/inbox-accuracy?include_non_live=true" : "/reports/inbox-accuracy",
    [entity, includeNonLive],
  );

  const data = accuracy.data;
  const categories = data?.categories ?? [];
  const correction = data?.correction_rate ?? null;

  return (
    <DataState
      loading={accuracy.loading}
      errorMessage={accuracy.error?.message}
      errorTitle="Accuracy reporting is not available to you"
      isEmpty={data === null}
      emptyTitle="Nothing has been classified"
    >
      <div className="space-y-6">
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={includeNonLive} onChange={(e) => setIncludeNonLive(e.target.checked)} />
          <span>Include test and demo records <span className="text-muted-foreground">(off by default)</span></span>
        </label>
        <FigureNote what="Classified messages and correction rate in the last 90 days." meta={data?.meta} entry={catalogue["accuracy.messages"]} fallbackPeriod="Last 90 days" />
        <div className="grid gap-3 sm:grid-cols-2">
          <Kpi label="Messages classified" value={data?.messages === null || data?.messages === undefined ? "No data" : data.messages} />
          <Kpi
            label="Correction rate"
            value={correction === null ? "No data" : percent(correction)}
            tone={correction !== null && correction > 0.2 ? "warn" : "neutral"}
          />
        </div>

        <Card>
          <CardHeader title="Accuracy by category" />
          <FigureNote what="Precision by classification category in the last 90 days." meta={data?.meta} entry={catalogue["accuracy.categories"]} fallbackPeriod="Last 90 days" />
          <DataTable minWidth="47.5rem" label="Accuracy by category">
              <Row cols={ACCURACY_COLS} head>
                <div>Category</div>
                <div>Suggested</div>
                <div>Confirmed</div>
                <div>False positive</div>
                <div>False negative</div>
                <div>Precision</div>
              </Row>
              <DataState
                loading={false}
                isEmpty={categories.length === 0}
                emptyTitle="Nothing has been classified in this window"
              >
                {categories.map((row) => (
                  <Row key={row.category} cols={ACCURACY_COLS}>
                    <div className="text-sm">{labelFor({}, row.category)}</div>
                    <div className="text-sm">{row.suggested}</div>
                    <div className="text-sm">{row.confirmed}</div>
                    <div className="text-sm">{row.false_positive}</div>
                    <div className="text-sm">{row.false_negative}</div>
                    <div>
                      <PrecisionCell value={row.precision} />
                    </div>
                  </Row>
                ))}
              </DataState>
          </DataTable>
        </Card>

      </div>
    </DataState>
  );
}

/*
  The tabs stop offering doors that will not open.

  Every one of these views is a separate endpoint with its own role gate, and
  the tab strip used to render all four to everybody. Whoever could not read a
  view found out by clicking it and being refused, which is the worst place to
  learn it: after the request, with an error where the answer should be.
*/
const TABS = [
  { id: "kpi", label: "Improvement", roles: ["counsel", "head_of_legal", "management", "admin", "auditor"] },
  { id: "exposure", label: "Risk and exposure", roles: ["counsel", "head_of_legal", "admin", "auditor"] },
  { id: "patterns", label: "Deviation patterns", roles: ["counsel", "head_of_legal", "admin", "auditor"] },
  { id: "accuracy", label: "Accuracy", roles: ["counsel", "head_of_legal", "admin", "auditor"] },
  { id: "quality", label: "Quality review", roles: ["counsel", "head_of_legal", "admin", "auditor"] },
];

const VIEWS: Record<
  string,
  (props: { entity: string; catalogue: Record<string, CatalogueEntry> }) => React.ReactElement
> = {
  kpi: Improvement,
  exposure: Exposure,
  patterns: Patterns,
  accuracy: Accuracy,
  quality: ({ entity }) => <QualityReview entity={entity} />,
};

export default function Metrics() {
  const { entity } = useSession();
  const { has } = useRoles();
  const catalogueResponse = useApi<CatalogueResponse>("/reports/catalogue", [entity]);
  const catalogue = React.useMemo(() => {
    const entries = catalogueResponse.data?.metrics ?? catalogueResponse.data?.catalogue ?? [];
    return Object.fromEntries(entries.map((e) => [e.code, e]));
  }, [catalogueResponse.data]);

  const tabs = TABS.filter((one) => has(...one.roles));
  const [tab, setTab] = React.useState(tabs[0]?.id ?? "kpi");
  const active = tabs.some((one) => one.id === tab) ? tab : (tabs[0]?.id ?? "kpi");
  const View = VIEWS[active] ?? Improvement;

  if (tabs.length === 0) {
    return <Refusal title="Metrics are not available to you" />;
  }

  return (
    <div className="space-y-6">
      <PageTitle
        title="Metrics"
        subtitle="Track service, risk and quality measures."
      />

      {tabs.length > 1 ? (
        <Tabs
          tabs={tabs.map(({ id, label }) => ({ id, label }))}
          active={active}
          onChange={setTab}
        />
      ) : null}
      <View entity={entity} catalogue={catalogue} />
    </div>
  );
}
