"use client";

import Link from "next/link";
import * as React from "react";

import { AiProposalBadge } from "@/components/app/ai-proposal-badge";
import { ApprovalChangeNotices } from "@/components/app/approval-changes";
import { DocumentReviewPanel } from "@/components/app/document-review";
import { DriveReview } from "@/components/app/drive-review";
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
  Mono,
  Notice,
  PageTitle,
  Pill,
  Refusal,
  Spinner,
} from "@/components/ui";
import { api, download } from "@/lib/api";
import { useAction, useApi, useRouteParams } from "@/lib/hooks";
import type { DocumentIntegrity, DocumentRecord } from "@/lib/types";
import { cn, formatDateTime, titleCase } from "@/lib/utils";

const ROLE_LABELS: Record<string, string> = {
  title: "Title",
  parties: "Parties",
  recitals: "Recitals",
  definitions: "Definitions",
  schedule: "Schedule",
  signature: "Execution block",
};

const INTEGRITY_LABELS: Record<DocumentIntegrity["status"], { tone: "good" | "bad" | "neutral"; label: string }> = {
  verified: { tone: "good", label: "Document verified" },
  changed: { tone: "bad", label: "Not verified" },
  unavailable: { tone: "neutral", label: "Verification unavailable" },
};

function IntegrityPill({
  state,
}: Readonly<{ state: { data: DocumentIntegrity | null | undefined; loading: boolean; error: unknown } }>) {
  if (state.loading) return <Pill tone="neutral">Checking the document...</Pill>;
  if (state.error || !state.data) return <Pill tone="neutral">Verification unavailable</Pill>;
  const shown = INTEGRITY_LABELS[state.data.status];
  return (
    <span title={state.data.detail}>
      <Pill tone={shown.tone}>{shown.label}</Pill>
    </span>
  );
}

export default function DocumentScreen() {
  const { documentId } = useRouteParams<{ documentId: string }>();
  const [showViewer, setShowViewer] = React.useState(false);

  const { has } = useRoles();
  const showTechnical = has("head_of_legal", "auditor");
  const { data, loading, error, reload } = useApi<DocumentRecord>(`/documents/${documentId}`);
  const integrity = useApi<DocumentIntegrity>(`/documents/${documentId}/integrity`);

  const save = useAction(async (name: string) => {
    await download(`/documents/${documentId}/download`, `${name}.docx`);
  });

  /*
    The checks are computed at generation and stored, so a document assembled
    before a check was corrected keeps a finding the correction removed.
    Regenerating does not clear it: the same blocks produce the same hash and
    generation returns the document that already exists. Safe because the
    checks sit outside the content hash, so nothing approved against that hash
    is touched.
  */
  const recheck = useAction(async () => {
    await api(`/documents/${documentId}/recheck`, { method: "POST" });
    reload();
  });


  /*
    One list. `open_items` is built from the failed checks at assembly, so the
    two were the same findings under two names, and anything in `open_items`
    that no check produced (the counterparty paper note, for one) still belongs
    beside them rather than in a panel of its own.

    Above the early returns, and it has to be. React identifies a hook by the
    order it was called in, so a hook placed after `if (loading) return` is
    called on the render where the document has arrived and not on the one
    before it, and every hook after it shifts by one. The first version of this
    sat below them and broke the screen.
  */
  const findings = React.useMemo(() => {
    if (!data) return [];

    const fromChecks = data.consistency_checks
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
    const extras = data.open_items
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

    return [...fromChecks, ...extras];
  }, [data]);

  const blocking = findings.filter((finding) => finding.blocking).length;

  if (loading) return <Spinner />;
  if (error) return <Refusal title="That document was not found" reason={error.message} />;

  const document = data!;

  return (
    <div className="space-y-6">
      <PageTitle
        title={document.name}
        subtitle={
          <span className="flex flex-wrap items-center gap-2">
            <Pill tone={document.immutable ? "good" : "neutral"}>
              {titleCase(document.document_type)}
            </Pill>
            <span>Version {document.version}</span>
            {document.ai_proposed ? <AiProposalBadge /> : null}
            <IntegrityPill state={integrity} />
            {document.content_hash ? <Mono>{document.content_hash.slice(0, 24)}</Mono> : null}
            {document.template_version_ref ? <Mono>{document.template_version_ref}</Mono> : null}
            {document.drive_version ? (
              <Pill tone="warn">Pulled from Google Drive, not traced to the library</Pill>
            ) : document.novel_clause_count ? (
              <Pill tone="novel">{document.novel_clause_count} clauses not in the template</Pill>
            ) : document.document_type === "counterparty" || document.document_type === "dsn_revision" ? (
              <Pill tone="neutral">Not applicable</Pill>
            ) : (
              <Pill tone="good">Every clause traced to the approved library</Pill>
            )}
          </span>
        }
        actions={
          <>
            <Button variant={showViewer ? "default" : "primary"} onClick={() => setShowViewer((v) => !v)}>
              {showViewer ? "Close the document" : "View the document"}
            </Button>
            <Button disabled={save.busy} loading={save.busy} onClick={() => void save.run(document.name)}>
              {document.template_version_ref ? "Download the internal copy" : "Download"}
            </Button>
          </>
        }
      />

      {integrity.data?.status === "changed" ? (
        <Refusal
          title="This document could not be verified"
          reason={`${integrity.data.detail} Do not rely on it until Legal has checked it. The check has been recorded.`}
        />
      ) : null}
      {save.error ? <Refusal title="That download was refused" reason={save.error.message} /> : null}
      {showTechnical && document.content_hash ? (
        <details className="rounded-md border p-3">
          <summary className="cursor-pointer text-sm font-medium">Technical details</summary>
          <div className="mt-2 space-y-1 text-sm">
            <div>
              <span className="text-muted-foreground">Hash: </span>
              <Mono>{document.content_hash}</Mono>
            </div>
            {integrity.data ? (
              <div className="text-muted-foreground">
                {integrity.data.detail} Checked {formatDateTime(integrity.data.checked_at)}.
              </div>
            ) : null}
          </div>
        </details>
      ) : null}

      {document.immutable ? (
        <Notice tone="good" title="This is the authoritative executed copy">
          It is write-once for its retention period. A later upload is recorded as a linked
          amendment, never as a replacement.
        </Notice>
      ) : null}

      <PartyDetailsFlag document={document} canConfirm={has("counsel", "head_of_legal")} onChange={reload} />

      {has("counsel", "head_of_legal") ? (
        <ApprovalChangeNotices documentId={document.id} onChange={reload} />
      ) : null}

      {has("counsel", "head_of_legal") ? (
        <DocumentReviewPanel document={document} onChange={reload} />
      ) : null}

      {(document.document_type === "draft" || document.drive_url) &&
      has("counsel", "head_of_legal") ? (
        document.ai_proposed ? (
          <Notice tone="warn" title="Google Drive opens once the AI draft is accepted">
            This is an AI draft that has not been accepted yet. Sending it to Google Drive, saving a
            Drive link and pulling from Drive stay closed until someone in Legal accepts it on the
            matter.
          </Notice>
        ) : (
          <DriveReview document={document} onChange={reload} />
        )
      ) : null}

      {showViewer ? (
        <Card>
          <CardHeader
            title="The Word file"
            subtitle={
              document.drive_url && !document.immutable
                ? "Read only. Edit the draft in Google Drive, then pull it in."
                : "Read only. This is the file the platform holds."
            }
          />
          <WordViewer source={`/documents/${document.id}/download`} documentName={document.name} />
        </Card>
      ) : null}

      <div className="grid gap-4 lg:gap-5 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <Card>
          <CardHeader
            title="Clause provenance"
            subtitle="Where each clause came from. Novel text is marked wherever it appears."
          />
          <div>
            {!document.blocks.length ? (
              <Empty title="This record holds no assembled clauses" />
            ) : (
              document.blocks.map((block) => (
                <div key={block.key} className="border-b p-4 last:border-b-0">
                  <div className="flex items-start justify-between gap-3">
                    <div className="flex items-baseline gap-2 text-sm font-semibold">
                      {block.number ? <span className="tabular-nums">{block.number}</span> : null}
                      <span>{block.heading}</span>
                      {block.role && block.role !== "clause" ? (
                        <span className="text-2xs font-normal text-muted-foreground">
                          {ROLE_LABELS[block.role] ?? titleCase(block.role)}
                        </span>
                      ) : null}
                    </div>
                    <ProvenancePill
                      provenance={block.provenance}
                      reference={block.source_reference}
                    />
                  </div>
                  <p
                    className={cn(
                      "mt-1.5 whitespace-pre-wrap text-sm leading-relaxed",
                      block.novel && "rounded-md border border-secondary/30 bg-secondary/5 p-2.5",
                    )}
                  >
                    {block.text}
                  </p>

                </div>
              ))
            )}
          </div>
        </Card>

        <div className="space-y-4">
          {/*
            One panel, because they were one thing. `open_items` is built from
            the failed checks at assembly, so the document screen listed the
            same findings twice under two names and left the reader to work out
            that "Numbering unique: 1" in one card was the same fact as
            "numbering unique" in the other.

            Mostly advisory, and shown as advisory. Numbering that is missing,
            duplicated or out of sequence, and a cross-reference that points at
            nothing, are the exception: those stop approval and signature, and
            are marked as blocking here so the reader knows why.
          */}
          <Card>
            <CardHeader
              title="Before you approve"
              subtitle={
                blocking
                  ? "Built from the approved template and the answers given. Items marked blocking stop approval and signature until corrected."
                  : "Built from the approved template and the answers given. None of this blocks approval or signature."
              }
              actions={
                <span className="flex items-center gap-2">
                  {blocking ? (
                    <Pill tone="bad">{blocking} blocking</Pill>
                  ) : findings.length ? (
                    <Pill tone="warn">{findings.length} to read</Pill>
                  ) : (
                    <Pill tone="good">Nothing outstanding</Pill>
                  )}
                  {document.immutable ? null : (
                    <Button size="sm" disabled={recheck.busy} loading={recheck.busy} onClick={() => void recheck.run()}>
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
              {findings.length ? (
                <ul className="space-y-3 text-sm">
                  {findings.map((finding) => (
                    <li key={finding.title}>
                      <div className="flex items-baseline justify-between gap-3">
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

          <Card>
            <CardHeader title="Versions used" />
            <CardBody className="space-y-1.5">
              {document.template_version_ref ? (
                <div className="flex justify-between gap-2 text-sm">
                  <span className="text-muted-foreground">Template</span>
                  <Mono>{document.template_version_ref}</Mono>
                </div>
              ) : null}
              {document.clause_versions.map((reference) => (
                <div key={reference} className="flex justify-between gap-2 text-sm">
                  <span className="text-muted-foreground">Clause</span>
                  <Mono>{reference}</Mono>
                </div>
              ))}
              <div className="flex justify-between gap-2 pt-1.5 text-sm">
                <span className="text-muted-foreground">Generated</span>
                <span>{formatDateTime(document.generated_at)}</span>
              </div>
            </CardBody>
          </Card>

          <Notice title="Reproducibility">
            Regenerating from the same record and the same template version produces the
            same file, so the stored copy can be checked against the record. That is what
            makes this document attributable.
          </Notice>
        </div>
      </div>
    </div>
  );
}
