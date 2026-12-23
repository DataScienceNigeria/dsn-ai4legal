"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import * as React from "react";

import { AiProposalBadge } from "@/components/app/ai-proposal-badge";
import { ApprovalChangeNotices } from "@/components/app/approval-changes";
import {
  AgentFailure,
  FindingsList,
  ReviewRunLine,
  type DocumentReviewState,
} from "@/components/app/document-review";
import { buildDocumentTasks } from "@/components/app/document-tasks";
import { DriveReview } from "@/components/app/drive-review";
import { OpenInGoogleDocs } from "@/components/app/open-in-google-docs";
import { PartyDetailsFlag } from "@/components/app/party-details-flag";
import { useRoles } from "@/components/app/session";
import { ProvenancePill } from "@/components/app/status";
import { WordViewer } from "@/components/app/word-viewer";
import {
  Button,
  Card,
  CardBody,
  CardHeader,
  Empty,
  KeyValue,
  MenuItem,
  Modal,
  Mono,
  More,
  Notice,
  PageTitle,
  Pill,
  Refusal,
  Spinner,
  Tabs,
  WorkingModal,
} from "@/components/ui";
import { api, download } from "@/lib/api";
import { useAction, useApi } from "@/lib/hooks";
import type { DocumentChange, DocumentIntegrity, DocumentRecord, DriveStatus } from "@/lib/types";
import { cn, formatDateTime, titleCase } from "@/lib/utils";

const ROLE_LABELS: Record<string, string> = {
  title: "Title",
  parties: "Parties",
  recitals: "Recitals",
  definitions: "Definitions",
  schedule: "Schedule",
  signature: "Execution block",
};

const INTEGRITY_LABELS: Record<
  DocumentIntegrity["status"],
  { tone: "good" | "bad" | "neutral"; label: string }
> = {
  verified: { tone: "good", label: "Document verified" },
  changed: { tone: "bad", label: "Not verified" },
  unavailable: { tone: "neutral", label: "Verification unavailable" },
};

const PANEL_PREFIX = "document-overview";

function IntegrityPill({
  state,
}: Readonly<{
  state: { data: DocumentIntegrity | null | undefined; loading: boolean; error: unknown };
}>) {
  if (state.loading) return <Pill tone="neutral">Checking the document...</Pill>;
  if (state.error || !state.data) return <Pill tone="neutral">Verification unavailable</Pill>;
  const shown = INTEGRITY_LABELS[state.data.status];
  return (
    <span title={state.data.detail}>
      <Pill tone={shown.tone}>{shown.label}</Pill>
    </span>
  );
}

function provenanceLabel(provenance: string): string {
  if (provenance === "novel") return "Novel, unapproved";
  if (provenance === "signature_block") return "Completed at signing";
  if (provenance === "drive_edit") return "From Drive review";
  const labels: Record<string, string> = {
    approved_clause: "Approved clause",
    approved_fallback: "Approved fallback",
    prior_agreement: "Prior agreement",
    template_text: "Template text",
  };
  return labels[provenance] ?? titleCase(provenance);
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "Try again in a minute.";
}

export function DocumentOverview({
  document,
  integrity,
  onChange,
}: Readonly<{
  document: DocumentRecord;
  integrity: {
    data: DocumentIntegrity | null | undefined;
    loading: boolean;
    error: unknown;
    reload?: () => void;
  };
  onChange: () => void;
}>) {
  const router = useRouter();
  const { has } = useRoles();
  const isLegal = has("counsel", "head_of_legal");
  const showTechnical = has("head_of_legal", "auditor");

  const [activeTab, setActiveTab] = React.useState("checks");
  const [previewOpen, setPreviewOpen] = React.useState(false);
  const [pullNotice, setPullNotice] = React.useState<string | null>(null);
  const [runSource, setRunSource] = React.useState<"card" | "checks">("checks");
  const [copied, setCopied] = React.useState(false);
  const [showFullHash, setShowFullHash] = React.useState(false);
  const copyTimer = React.useRef<number | null>(null);
  const [clauseOpen, setClauseOpen] = React.useState<Record<string, boolean>>(() =>
    Object.fromEntries(document.blocks.map((block) => [block.key, block.novel])),
  );

  React.useEffect(
    () => () => {
      if (copyTimer.current !== null) window.clearTimeout(copyTimer.current);
    },
    [],
  );

  const drivePath =
    isLegal && document.drive_url && !document.drive_closed && !document.ai_proposed
      ? `/documents/${document.id}/drive-status`
      : null;
  const reviewPath = isLegal ? `/documents/${document.id}/review` : null;
  const changesPath =
    isLegal && document.matter_id ? `/documents/${document.id}/document-changes` : null;

  const review = useApi<DocumentReviewState>(reviewPath);
  const driveStatus = useApi<DriveStatus>(drivePath);
  const changes = useApi<DocumentChange[]>(changesPath);

  const reloadSources = () => {
    review.reload();
    driveStatus.reload();
    changes.reload();
  };

  const refreshDocument = () => {
    onChange();
  };

  const refreshAll = () => {
    onChange();
    reloadSources();
  };

  const downloadInternal = useAction(async () => {
    await download(`/documents/${document.id}/download`, `${document.name}.docx`);
  });

  const downloadExternal = useAction(async () => {
    await download(`/documents/${document.id}/external-copy`, `${document.name} (external).docx`);
  });

  const startInternalDownload = () => {
    if (!downloadInternal.busy) void downloadInternal.run();
  };

  const startExternalDownload = () => {
    if (!downloadExternal.busy) void downloadExternal.run();
  };

  const runReview = useAction(async () => {
    return api<DocumentReviewState>(`/documents/${document.id}/review`, { method: "POST" });
  });

  const handleRunReview = async (source: "card" | "checks") => {
    setRunSource(source);
    const next = await runReview.run();
    if (next) refreshAll();
  };

  const pull = useAction(async () => {
    return api<DocumentRecord>(`/documents/${document.id}/drive-pull`, { method: "POST" });
  });

  const handlePull = async () => {
    setPullNotice(null);
    const pulled = await pull.run();
    if (!pulled) return;
    if (pulled.id === document.id) {
      setPullNotice("The Drive file has not changed since this version. Nothing new was saved.");
      driveStatus.reload();
      return;
    }
    router.push(`/workspace/documents/${pulled.id}`);
  };

  const recheck = useAction(async () => {
    await api(`/documents/${document.id}/recheck`, { method: "POST" });
    refreshDocument();
  });

  const goToTab = React.useCallback((id: string) => {
    setActiveTab(id);
    window.requestAnimationFrame(() => {
      const panel = window.document.getElementById(`${PANEL_PREFIX}-${id}-panel`);
      panel?.focus();
      panel?.scrollIntoView({ block: "start" });
    });
  }, []);

  const copyHash = async () => {
    const full = document.content_hash;
    if (!full) return;
    if (typeof navigator === "undefined" || !navigator.clipboard?.writeText) {
      setShowFullHash(true);
      return;
    }
    try {
      await navigator.clipboard.writeText(full);
      setCopied(true);
      if (copyTimer.current !== null) window.clearTimeout(copyTimer.current);
      copyTimer.current = window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setShowFullHash(true);
    }
  };

  const automaticFindings = React.useMemo(() => {
    const fromChecks = document.consistency_checks
      .filter((check) => !check.passed)
      .map((check) => ({
        title: titleCase(check.name),
        detail: check.detail,
        items: check.items,
        count: check.items.length,
        blocking: Boolean(check.blocking),
      }));
    const covered = fromChecks.flatMap((finding) =>
      finding.items.map((item) => item.toLowerCase()),
    );
    const extras = document.open_items
      .filter((item) => {
        const text = item.toLowerCase();
        return !covered.some((seen) => text.includes(seen));
      })
      .map((item) => ({
        title: item,
        detail: "",
        items: [] as string[],
        count: 1,
        blocking: false,
      }));
    const all = [...fromChecks, ...extras];
    return [...all.filter((finding) => finding.blocking), ...all.filter((finding) => !finding.blocking)];
  }, [document]);

  const blockingCount = automaticFindings.filter((finding) => finding.blocking).length;
  const openReviewFindings = (review.data?.findings ?? []).filter(
    (finding) => finding.status === "open",
  ).length;
  const checksBadge = openReviewFindings + automaticFindings.length;

  const tasks = buildDocumentTasks({
    integrityStatus: integrity.data?.status ?? null,
    integrityDetail: integrity.data?.detail ?? null,
    aiProposed: Boolean(document.ai_proposed),
    matterId: document.matter_id,
    partyDetailsChanged: Boolean(
      document.party_details_changed || review.data?.party_details_changed,
    ),
    isLegal,
    driveStatus: driveStatus.data,
    driveLoading: driveStatus.loading && !driveStatus.data,
    reviewState: review.data,
    reviewLoading: review.loading && !review.data,
    consistencyChecks: document.consistency_checks,
  });

  const isSuperseded = Boolean(document.drive_closed) && !document.immutable;
  const eligible =
    (document.document_type === "draft" || document.document_type === "dsn_revision") &&
    !document.immutable &&
    !isSuperseded;

  type FailedSource = { id: string; what: string; message: string; retry: () => void };
  const failedSources: FailedSource[] = [];
  if (integrity.error) {
    failedSources.push({
      id: "integrity",
      what: "Document verification",
      message: errorMessage(integrity.error),
      retry: integrity.reload ?? refreshDocument,
    });
  }
  if (reviewPath && review.error) {
    failedSources.push({
      id: "review",
      what: "The document review",
      message: review.error.message,
      retry: review.reload,
    });
  }
  if (drivePath && driveStatus.error) {
    failedSources.push({
      id: "drive",
      what: "The Drive file",
      message: driveStatus.error.message,
      retry: driveStatus.reload,
    });
  }
  if (changesPath && changes.error) {
    failedSources.push({
      id: "changes",
      what: "The document changes",
      message: changes.error.message,
      retry: changes.reload,
    });
  }

  const anyLoading = Boolean(
    integrity.loading ||
      (reviewPath && review.loading) ||
      (drivePath && driveStatus.loading) ||
      (changesPath && changes.loading),
  );
  const firstLoad = Boolean(
    (integrity.loading && !integrity.data) ||
      (reviewPath && review.loading && !review.data) ||
      (changesPath && changes.loading && !changes.data),
  );
  const checkingDrive = Boolean(drivePath && driveStatus.loading && !driveStatus.data);
  const ready = eligible && isLegal && tasks.length === 0 && failedSources.length === 0 && !anyLoading;

  const newestChange = changes.data?.[0] ?? null;
  const approvalsLine =
    eligible && isLegal && newestChange && newestChange.approvals_invalidated > 0 && !newestChange.carried_at
      ? `${newestChange.approvals_invalidated} approval${newestChange.approvals_invalidated === 1 ? "" : "s"} must be given again because the wording changed`
      : null;

  const showCard = eligible && (isLegal || tasks.length > 0);
  const firstActionId = tasks.find((task) => task.actionKind)?.id;

  const tabs = [
    { id: "checks", label: "Checks", badge: checksBadge || undefined },
    ...(isLegal && changes.data && changes.data.length
      ? [{ id: "changes", label: "Changes", badge: Math.min(changes.data.length, 3) }]
      : []),
    { id: "clauses", label: "Clauses" },
    { id: "details", label: "Details" },
  ];
  const effectiveTab = tabs.some((tab) => tab.id === activeTab) ? activeTab : "checks";

  const openInGoogleDocsEmpty =
    !document.latest || (document.latest.signed && document.latest.id === document.id);
  const externalAvailable = Boolean(
    isLegal &&
      review.data?.generated &&
      review.data.external.available &&
      !document.ai_proposed,
  );
  const showExternalItems = Boolean(isLegal && review.data?.generated);

  const uniformProvenance =
    document.blocks.length > 0 &&
    document.blocks.every((block) => block.provenance === document.blocks[0].provenance)
      ? document.blocks[0].provenance
      : null;

  const handleTaskAction = (kind: string) => {
    if (kind === "run_review") void handleRunReview("card");
    else if (kind === "pull_drive") void handlePull();
    else if (kind === "open_checks") goToTab("checks");
    else if (kind === "open_changes") goToTab("changes");
  };

  const heading = firstLoad
    ? "Checking what needs doing"
    : tasks.length
    ? `Not ready for approval: ${tasks.length} thing${tasks.length === 1 ? "" : "s"} to do`
    : failedSources.length
      ? "Some checks could not be completed"
      : anyLoading
        ? "Checking what needs doing"
        : "Nothing on this document blocks approval";

  return (
    <div className="space-y-6">
      <PageTitle
        title={document.name}
        subtitle={
          <>
            <span className="flex flex-wrap items-center gap-2">
              <Pill tone={document.immutable ? "good" : "neutral"}>
                {titleCase(document.document_type)}
              </Pill>
              <span>Version {document.version}</span>
              {document.ai_proposed ? <AiProposalBadge /> : null}
              <IntegrityPill state={integrity} />
              {document.drive_version ? (
                <span title="Pulled from Google Drive, so its clauses are not traced to the library">
                  <Pill tone="neutral">From Google Drive</Pill>
                </span>
              ) : document.novel_clause_count ? (
                <Pill tone="novel">{document.novel_clause_count} clauses not in the template</Pill>
              ) : document.document_type === "counterparty" ||
                document.document_type === "dsn_revision" ? null : (
                <Pill tone="good">Traced to the approved library</Pill>
              )}
            </span>
            {integrity.data || (showTechnical && document.content_hash) ? (
              <span className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
                {integrity.data ? (
                  <span>
                    {integrity.data.detail} Checked {formatDateTime(integrity.data.checked_at)}.
                  </span>
                ) : null}
                {showTechnical && document.content_hash ? (
                  <span className="inline-flex flex-wrap items-center gap-x-2">
                    <span className="text-muted-foreground">Hash:</span>
                    <Mono title={document.content_hash}>{document.content_hash.slice(0, 12)}</Mono>
                    <Button
                      size="sm"
                      variant="ghost"
                      aria-label="Copy the full hash"
                      onClick={() => void copyHash()}
                    >
                      {copied ? "Copied" : "Copy hash"}
                    </Button>
                    {showFullHash ? (
                      <Mono className="break-all">{document.content_hash}</Mono>
                    ) : null}
                  </span>
                ) : null}
              </span>
            ) : null}
          </>
        }
        actions={
          <>
            <OpenInGoogleDocs document={document} canSend={isLegal} onChange={onChange} />
            {openInGoogleDocsEmpty ? (
              <Button
                disabled={downloadInternal.busy}
                loading={downloadInternal.busy}
                onClick={startInternalDownload}
              >
                {document.template_version_ref ? "Download the internal copy" : "Download"}
              </Button>
            ) : null}
            {!openInGoogleDocsEmpty || showExternalItems ? (
            <More>
              {openInGoogleDocsEmpty ? null : (
                <MenuItem onClick={startInternalDownload}>
                  {document.template_version_ref ? "Download the internal copy" : "Download"}
                </MenuItem>
              )}
              {showExternalItems ? (
                externalAvailable ? (
                  <>
                    <MenuItem onClick={() => setPreviewOpen(true)}>
                      Preview the external copy
                    </MenuItem>
                    <MenuItem onClick={startExternalDownload}>
                      Download the external copy
                    </MenuItem>
                  </>
                ) : (
                  <div className="px-2.5 py-2 text-sm text-muted-foreground">
                    {document.ai_proposed
                      ? "External copy is unavailable until the AI draft is accepted on the matter."
                      : `No external copy: ${review.data?.external.error ?? "only a Word document has one."}`}
                  </div>
                )
              ) : null}
            </More>
            ) : null}
          </>
        }
      />

      {downloadInternal.error ? (
        <Refusal title="That download was refused" reason={downloadInternal.error.message} />
      ) : null}
      {downloadExternal.error ? (
        <Refusal title="That download was refused" reason={downloadExternal.error.message} />
      ) : null}

      {!eligible && integrity.data?.status === "changed" ? (
        <Refusal
          title="This document could not be verified"
          reason={`${integrity.data.detail} Do not rely on it until Legal has checked it. The check has been recorded.`}
        />
      ) : null}

      {document.immutable ? (
        <Notice tone="good" title="This is the authoritative executed copy">
          It is write-once for its retention period. A later upload is recorded as a linked
          amendment, never as a replacement.
        </Notice>
      ) : null}

      {isSuperseded ? (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border bg-card px-4 py-3 text-sm text-muted-foreground">
          <span>{document.drive_closed}</span>
          {document.latest && document.latest.id !== document.id ? (
            <Link
              href={`/workspace/documents/${document.latest.id}`}
              className="text-brand underline-offset-2 hover:underline"
            >
              Open version {document.latest.version}
            </Link>
          ) : null}
        </div>
      ) : null}

      {showCard ? (
        <Card>
          <CardHeader
            title={heading}
            actions={ready ? <Pill tone="good">Clear</Pill> : undefined}
          />
          <CardBody className="space-y-4">
            {tasks.length && !firstLoad ? (
              <ol className="space-y-3">
                {tasks.map((task, index) => (
                  <li key={task.id} className="flex flex-wrap items-start justify-between gap-3">
                    <span className="w-4 shrink-0 text-sm tabular-nums text-muted-foreground">
                      {index + 1}
                    </span>
                    <div className="min-w-0 flex-1">
                      <div
                        className={cn(
                          "text-sm font-medium",
                          task.tone === "bad" && "text-destructive",
                        )}
                      >
                        {task.title}
                      </div>
                      {task.detail ? (
                        <div className="mt-0.5 text-sm leading-relaxed text-muted-foreground">
                          {task.detail}
                        </div>
                      ) : null}
                      {task.href && task.hrefLabel ? (
                        <div className="mt-0.5">
                          <Link
                            href={task.href}
                            className="text-sm text-brand underline-offset-2 hover:underline"
                          >
                            {task.hrefLabel}
                          </Link>
                        </div>
                      ) : null}
                    </div>
                    {task.actionLabel && task.actionKind ? (
                      <span className="flex shrink-0 flex-wrap gap-2">
                        <Button
                          size="sm"
                          variant={task.id === firstActionId ? "primary" : "default"}
                          loading={
                            (task.actionKind === "run_review" && runReview.busy) ||
                            (task.actionKind === "pull_drive" && pull.busy)
                          }
                          disabled={
                            (task.actionKind === "run_review" && runReview.busy) ||
                            (task.actionKind === "pull_drive" && pull.busy)
                          }
                          onClick={() => handleTaskAction(task.actionKind as string)}
                        >
                          {task.actionLabel}
                        </Button>
                      </span>
                    ) : null}
                  </li>
                ))}
              </ol>
            ) : null}

            {ready ? (
              <p className="text-sm text-muted-foreground">
                The review and the automatic checks are clear.{" "}
                {document.matter_id ? (
                  <Link
                    href={`/workspace/matters/${document.matter_id}`}
                    className="text-brand underline-offset-2 hover:underline"
                  >
                    Go to the matter for approval
                  </Link>
                ) : null}
              </p>
            ) : null}

            {firstLoad ? <Spinner label="Reading the checks" /> : null}
            {checkingDrive && !firstLoad ? (
              <p className="text-sm text-muted-foreground">
                Checking Google Drive for newer changes...
              </p>
            ) : null}

            {pullNotice ? (
              <Notice tone="info" title="Google Drive">
                {pullNotice}
              </Notice>
            ) : null}
            {pull.error ? (
              <Refusal
                title="The pull was refused"
                reason={pull.error.message}
                reasons={Object.values(pull.error.fieldErrors ?? {})}
              />
            ) : null}
            {runReview.error && runSource === "card" ? (
              <Refusal title="The review could not start" reason={runReview.error.message} />
            ) : null}

            {failedSources.length ? (
              <div className="space-y-2 border-t pt-3">
                {failedSources.map((source) => (
                  <div
                    key={source.id}
                    className="flex flex-wrap items-center justify-between gap-2 text-sm"
                  >
                    <span>
                      <span className="font-medium">{source.what} could not be checked.</span>{" "}
                      <span className="text-muted-foreground">{source.message}</span>
                    </span>
                    <Button size="sm" onClick={source.retry}>
                      Retry
                    </Button>
                  </div>
                ))}
              </div>
            ) : null}

            {approvalsLine ? (
              <div className="flex flex-wrap items-center justify-between gap-2 border-t pt-3">
                <span className="text-sm">{approvalsLine}</span>
                <Button size="sm" variant="ghost" onClick={() => goToTab("changes")}>
                  See the changes
                </Button>
              </div>
            ) : null}
          </CardBody>
        </Card>
      ) : null}

      <Tabs
        tabs={tabs}
        active={effectiveTab}
        onChange={setActiveTab}
        panelIdPrefix={PANEL_PREFIX}
      />

      <section
        role="tabpanel"
        id={`${PANEL_PREFIX}-checks-panel`}
        aria-labelledby={`${PANEL_PREFIX}-checks-tab`}
        tabIndex={-1}
        hidden={effectiveTab !== "checks"}
        className="space-y-4 focus:outline-none"
      >
        <PartyDetailsFlag document={document} canConfirm={isLegal} onChange={refreshAll} />

        {isLegal ? (
          review.loading && !review.data ? (
            <Spinner label="Reading the document review" />
          ) : review.error ? (
            <div className="space-y-2">
              <Refusal
                title="The document review could not be read"
                reason={review.error.message}
              />
              <Button size="sm" onClick={review.reload}>
                Retry
              </Button>
            </div>
          ) : review.data?.generated ? (
            <Card>
              <CardHeader
                title="Document review"
                subtitle="Rereads the filled document against the matter. Every finding is fixed or dismissed by Legal before approval or signature."
                actions={
                  review.data.review ? (
                    <Button
                      size="sm"
                      variant="default"
                      loading={runReview.busy}
                      disabled={runReview.busy}
                      onClick={() => void handleRunReview("checks")}
                    >
                      Run the review again
                    </Button>
                  ) : undefined
                }
              />
              <CardBody className="space-y-4">
                <ReviewRunLine review={review.data.review} stale={review.data.stale} />
                {runReview.error && runSource === "checks" ? (
                  <Refusal title="The review could not start" reason={runReview.error.message} />
                ) : null}
                <AgentFailure
                  review={review.data.review}
                  retrying={runReview.busy}
                  onRetry={() => void handleRunReview("checks")}
                  onChange={refreshAll}
                />
                <FindingsList
                  findings={review.data.findings}
                  onChange={refreshAll}
                  hasRun={Boolean(review.data.review && !review.data.stale)}
                />
              </CardBody>
            </Card>
          ) : null
        ) : null}

        <Card>
          <CardHeader
            title="Automatic checks"
            subtitle={`${
              document.drive_version
                ? "Run on the file pulled from Google Drive."
                : "Built from the approved template and the answers given."
            } ${
              blockingCount
                ? "Items marked blocking stop approval and signature until corrected."
                : "None of this blocks approval or signature."
            }`}
            actions={
              <span className="flex flex-wrap items-center gap-2">
                {blockingCount ? (
                  <Pill tone="bad">{blockingCount} blocking</Pill>
                ) : automaticFindings.length ? (
                  <Pill tone="warn">{automaticFindings.length} to read</Pill>
                ) : (
                  <Pill tone="good">Nothing outstanding</Pill>
                )}
                {document.immutable || !isLegal ? null : (
                  <Button
                    size="sm"
                    disabled={recheck.busy}
                    loading={recheck.busy}
                    onClick={() => void recheck.run()}
                  >
                    {recheck.busy ? "Checking" : "Run again"}
                  </Button>
                )}
              </span>
            }
          />
          <CardBody>
            {recheck.error ? (
              <Refusal
                title="The checks were not re-run"
                reason={recheck.error.message}
                reasons={recheck.error.reasons}
              />
            ) : null}
            {automaticFindings.length ? (
              <ul className="space-y-3 text-sm">
                {automaticFindings.map((finding) => (
                  <li key={finding.title}>
                    <div className="flex flex-wrap items-baseline justify-between gap-3">
                      <span className="flex items-center gap-2 font-medium">
                        {finding.title}
                        {finding.blocking ? <Pill tone="bad">Blocking</Pill> : null}
                      </span>
                      {finding.count > 1 ? (
                        <span className="shrink-0 text-2xs text-muted-foreground">
                          {finding.count} places
                        </span>
                      ) : null}
                    </div>
                    <div className="mt-0.5 leading-relaxed text-muted-foreground">
                      {finding.detail}
                    </div>
                    {finding.items.length ? (
                      <div className="mt-1 flex flex-wrap gap-1">
                        {finding.items.slice(0, 8).map((item) => (
                          <Mono key={item} className="text-2xs">
                            {item}
                          </Mono>
                        ))}
                        {finding.items.length > 8 ? (
                          <span className="text-2xs text-muted-foreground">
                            and {finding.items.length - 8} more
                          </span>
                        ) : null}
                      </div>
                    ) : null}
                  </li>
                ))}
              </ul>
            ) : (
              <div className="text-sm leading-relaxed text-muted-foreground">
                Defined terms, cross-references, schedule references, clause numbering,
                placeholders and date logic were all checked mechanically, and nothing was
                left unresolved at assembly.
              </div>
            )}
          </CardBody>
        </Card>
      </section>

      {isLegal && changes.data && changes.data.length ? (
        <section
          role="tabpanel"
          id={`${PANEL_PREFIX}-changes-panel`}
          aria-labelledby={`${PANEL_PREFIX}-changes-tab`}
          tabIndex={-1}
          hidden={effectiveTab !== "changes"}
          className="focus:outline-none"
        >
          <ApprovalChangeNotices
            documentId={document.id}
            providedChanges={changes.data}
            display="card"
            onChange={refreshAll}
          />
        </section>
      ) : null}

      <section
        role="tabpanel"
        id={`${PANEL_PREFIX}-clauses-panel`}
        aria-labelledby={`${PANEL_PREFIX}-clauses-tab`}
        tabIndex={-1}
        hidden={effectiveTab !== "clauses"}
        className="focus:outline-none"
      >
        <Card>
          <CardHeader
            title="Clauses"
            subtitle={
              uniformProvenance
                ? `All clauses: ${provenanceLabel(uniformProvenance)}`
                : "Where each clause came from. Novel text is marked wherever it appears."
            }
            actions={
              document.blocks.length ? (
                <span className="flex flex-wrap gap-2">
                  <Button
                    size="sm"
                    onClick={() =>
                      setClauseOpen(
                        Object.fromEntries(document.blocks.map((block) => [block.key, true])),
                      )
                    }
                  >
                    Expand all
                  </Button>
                  <Button
                    size="sm"
                    onClick={() =>
                      setClauseOpen(
                        Object.fromEntries(document.blocks.map((block) => [block.key, false])),
                      )
                    }
                  >
                    Collapse all
                  </Button>
                </span>
              ) : undefined
            }
          />
          <div>
            {!document.blocks.length ? (
              <Empty title="This record holds no assembled clauses" />
            ) : (
              document.blocks.map((block) => (
                <details
                  key={block.key}
                  open={clauseOpen[block.key] ?? block.novel}
                  onToggle={(event) => {
                    const open = event.currentTarget.open;
                    setClauseOpen((previous) => ({ ...previous, [block.key]: open }));
                  }}
                  className="border-b last:border-b-0"
                >
                  <summary className="flex cursor-pointer items-start justify-between gap-3 p-4">
                    <span className="flex min-w-0 flex-wrap items-baseline gap-2 text-sm font-semibold">
                      {block.number ? <span className="tabular-nums">{block.number}</span> : null}
                      <span>{block.heading}</span>
                      {block.role && block.role !== "clause" ? (
                        <span className="text-2xs font-normal text-muted-foreground">
                          {ROLE_LABELS[block.role] ?? titleCase(block.role)}
                        </span>
                      ) : null}
                    </span>
                    {uniformProvenance ? null : (
                      <span className="shrink-0">
                        <ProvenancePill provenance={block.provenance} reference={block.source_reference} />
                      </span>
                    )}
                  </summary>
                  <p
                    className={cn(
                      "mx-4 mb-4 whitespace-pre-wrap break-words text-sm leading-relaxed",
                      block.novel && "rounded-md border border-secondary/30 bg-secondary/5 p-2.5",
                    )}
                  >
                    {block.text}
                  </p>
                </details>
              ))
            )}
          </div>
        </Card>
      </section>

      <section
        role="tabpanel"
        id={`${PANEL_PREFIX}-details-panel`}
        aria-labelledby={`${PANEL_PREFIX}-details-tab`}
        tabIndex={-1}
        hidden={effectiveTab !== "details"}
        className="space-y-4 focus:outline-none"
      >
        {document.ai_proposed ? (
          <Notice tone="warn" title="Google Drive opens once the AI draft is accepted">
            This is an AI draft that has not been accepted yet. Sending it to Google Drive, saving a
            Drive link and pulling from Drive stay closed until someone in Legal accepts it on the
            matter.
          </Notice>
        ) : null}

        {(document.document_type === "draft" || document.drive_url) && isLegal && !document.ai_proposed ? (
          <DriveReview
            document={document}
            onChange={() => {
              refreshDocument();
              driveStatus.reload();
            }}
            driveStatus={drivePath ? driveStatus : undefined}
          />
        ) : null}

        <Card>
          <CardHeader title="Versions used" />
          <CardBody>
            <KeyValue
              rows={[
                ...(document.template_version_ref
                  ? [["Template", <Mono key="template">{document.template_version_ref}</Mono>] as const]
                  : []),
                ...(document.clause_versions.length
                  ? [
                      [
                        "Clauses",
                        <span key="clauses" className="flex flex-wrap justify-end gap-x-3 gap-y-1">
                          {document.clause_versions.map((reference) => (
                            <Mono key={reference}>{reference}</Mono>
                          ))}
                        </span>,
                      ] as const,
                    ]
                  : []),
                ["Generated", formatDateTime(document.generated_at)] as const,
              ]}
            />
          </CardBody>
        </Card>

        {document.drive_version === null && document.template_version_ref ? (
          <Notice title="Reproducibility">
            Regenerating from the same record and the same template version produces the same file,
            so the stored copy can be checked against the record. That is what makes this document
            attributable.
          </Notice>
        ) : null}
      </section>

      <WorkingModal
        open={runReview.busy}
        title="Reviewing the document"
        steps={[
          { label: "Reading the filled document", after: 0 },
          {
            label: "Comparing names, dates, values and signatories with the matter",
            after: 2,
          },
          { label: "Review agent rereading the document", after: 4 },
          { label: "Saving the findings", after: 16 },
        ]}
      />

      <Modal
        open={previewOpen}
        title="External copy"
        width="lg"
        onClose={() => setPreviewOpen(false)}
        footer={
          <Button onClick={() => setPreviewOpen(false)}>Close</Button>
        }
      >
        {review.data && externalAvailable ? (
          <>
            <WordViewer
              source={`/documents/${document.id}/external-copy`}
              documentName={`${document.name} (external)`}
            />
            <div className="text-xs">
              {review.data.external.removed.length ? (
                <details>
                  <summary className="cursor-pointer text-muted-foreground">
                    {review.data.external.removed.length} internal item
                    {review.data.external.removed.length === 1 ? "" : "s"} removed,{" "}
                    {review.data.external.paragraphs} paragraphs checked unchanged
                  </summary>
                  <ul className="mt-1 list-disc space-y-0.5 pl-4 text-muted-foreground">
                    {review.data.external.removed.map((item) => (
                      <li key={item}>{item}</li>
                    ))}
                  </ul>
                </details>
              ) : (
                <span className="text-muted-foreground">
                  Nothing internal to remove. {review.data.external.paragraphs} paragraphs checked
                  unchanged.
                </span>
              )}
              {review.data.external.error ? (
                <p className="mt-1 text-destructive">{review.data.external.error}</p>
              ) : null}
            </div>
          </>
        ) : null}
      </Modal>
    </div>
  );
}
