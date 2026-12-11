"use client";

import * as React from "react";

import { useRoles, useSession } from "@/components/app/session";
import { StepUpGate } from "@/components/app/step-up";
import {
  Button,
  Field,
  Modal,
  Notice,
  Pill,
  Refusal,
  Textarea,
  WorkingModal,
} from "@/components/ui";
import { api, download } from "@/lib/api";
import { useAction, useApi } from "@/lib/hooks";
import { formatDateTime } from "@/lib/utils";

type ExportRow = {
  id: string;
  record_class: string;
  reason: string | null;
  status: string;
  created_at: string;
  decided_at: string | null;
  scope: { matter_id?: string; matter_number?: string } | null;
  requested_by_me: boolean;
  can_download: boolean;
  expires_at: string | null;
};

type ExportRequested = {
  id: string;
  status: string;
  matter_id: string;
  matter_number: string;
  message: string;
};

type DownloadLink = { download_url: string; expires_at: string };

function statusOf(row: ExportRow): { label: string; tone: "good" | "warn" | "bad" | "neutral" } {
  if (row.status === "pending") return { label: "Waiting for approval", tone: "warn" };
  if (row.status === "refused") return { label: "Refused", tone: "bad" };
  if (row.can_download) return { label: "Approved, ready to download", tone: "good" };
  if (row.status === "approved") return { label: "Approved, download window closed", tone: "neutral" };
  return { label: "Downloaded, link expired", tone: "neutral" };
}

function reasonProblem(reason: string): string | null {
  const length = reason.trim().length;
  if (length < 10) return "Give a reason of at least 10 characters.";
  if (length > 500) return "Keep the reason to 500 characters.";
  return null;
}

export function MatterExport({
  matterId,
  matterNumber,
  canChange = true,
}: Readonly<{ matterId: string; matterNumber?: string; canChange?: boolean }>) {
  const { has, readOnly } = useRoles();
  const { entity } = useSession();
  const allowed = has("counsel", "head_of_legal");
  const [open, setOpen] = React.useState(false);
  const [reason, setReason] = React.useState("");
  const [error, setError] = React.useState<string | null>(null);
  const [requested, setRequested] = React.useState<ExportRequested | null>(null);
  const field = React.useRef<HTMLTextAreaElement>(null);

  const exports = useApi<ExportRow[]>(allowed ? "/exports" : null, [entity, allowed]);
  const mine = (exports.data ?? []).filter(
    (row) =>
      row.requested_by_me &&
      row.record_class === "matter_export" &&
      row.scope?.matter_id === matterId,
  );

  const ask = useAction(async () => {
    const created = await api<ExportRequested>(`/matters/${matterId}/export`, {
      method: "POST",
      body: { reason: reason.trim() },
    });
    setRequested(created);
    setReason("");
    exports.reload();
  });

  const save = useAction(async (row: ExportRow) => {
    const link = await api<DownloadLink>(`/exports/${row.id}/download-link`);
    await download(
      link.download_url,
      `${row.scope?.matter_number ?? matterNumber ?? "matter"}-export.zip`,
    );
    exports.reload();
  });

  if (!allowed || readOnly) return null;

  const submit = () => {
    const problem = reasonProblem(reason);
    setError(problem);
    if (problem) {
      field.current?.focus();
      return;
    }
    void ask.run();
  };

  const serverReason = ask.error?.fieldErrors.reason;
  const ready = mine.filter((row) => row.can_download).length;
  const pending = mine.filter((row) => row.status === "pending").length;

  return (
    <>
      <Button onClick={() => setOpen(true)}>
        Export matter
        {ready ? (
          <Pill tone="good" className="ml-1.5 h-5">
            {ready} ready
          </Pill>
        ) : pending ? (
          <Pill tone="warn" className="ml-1.5 h-5">
            {pending} waiting
          </Pill>
        ) : null}
      </Button>
      <WorkingModal
        open={save.busy}
        title="Building the matter export"
        steps={[
          { label: "Gathering the matter, documents and audit events", after: 0 },
          { label: "Adding stored files to the zip", after: 2 },
          { label: "Writing the manifest", after: 4 },
        ]}
      />
      <Modal
        open={open}
        title="Export this matter"
        subtitle="An export needs a second approval from another Head of Legal or a member of Management. Once approved, you download it here."
        onClose={() => setOpen(false)}
        footer={
          canChange ? (
            <div className="flex w-full flex-wrap items-center justify-end gap-2">
              {ask.error && !serverReason ? (
                <span className="mr-auto text-sm text-destructive">{ask.error.message}</span>
              ) : null}
              <Button onClick={() => setOpen(false)}>Close</Button>
              <Button variant="primary" loading={ask.busy} disabled={ask.busy} onClick={submit}>
                Ask for approval
              </Button>
            </div>
          ) : (
            <Button onClick={() => setOpen(false)}>Close</Button>
          )
        }
      >
        <div className="space-y-4">
          {canChange ? (
            <Field
              label="Why this export is needed"
              required
              error={error ?? serverReason}
              hint="Between 10 and 500 characters. The approver reads this."
            >
              <Textarea
                ref={field}
                value={reason}
                maxLength={500}
                onChange={(event) => {
                  setReason(event.target.value);
                  setError(null);
                }}
              />
            </Field>
          ) : (
            <Notice tone="info" title="Only the assigned lawyer can ask for an export">
              Only the lawyer assigned to this matter or the Head of Legal can ask for an export.
            </Notice>
          )}

          {requested ? (
            <Notice tone="good" title="Export requested">
              {requested.message}
            </Notice>
          ) : null}

          <div className="space-y-2">
            <div className="text-sm font-medium">Your export requests for this matter</div>
            {exports.loading ? (
              <p className="text-xs text-muted-foreground">Reading your requests</p>
            ) : exports.error ? (
              <p className="text-xs text-destructive">{exports.error.message}</p>
            ) : mine.length === 0 ? (
              <p className="text-xs text-muted-foreground">You have not asked to export this matter.</p>
            ) : (
              <ul className="space-y-2">
                {mine.map((row) => {
                  const shown = statusOf(row);
                  return (
                    <li key={row.id} className="space-y-1.5 rounded-md border p-3 text-sm">
                      <div className="flex flex-wrap items-center gap-2">
                        <Pill tone={shown.tone}>{shown.label}</Pill>
                        <span className="text-xs text-muted-foreground">
                          Asked {formatDateTime(row.created_at)}
                        </span>
                        {row.can_download ? (
                          <Button
                            size="sm"
                            variant="primary"
                            className="ml-auto"
                            loading={save.busy}
                            disabled={save.busy}
                            onClick={() => void save.run(row)}
                          >
                            Download
                          </Button>
                        ) : null}
                      </div>
                      {row.reason ? (
                        <p className="text-xs text-muted-foreground">{row.reason}</p>
                      ) : null}
                      {row.can_download && row.expires_at ? (
                        <p className="text-xs text-muted-foreground">
                          {`The download link is valid for 15 minutes, until ${formatDateTime(row.expires_at)}.`}
                        </p>
                      ) : null}
                    </li>
                  );
                })}
              </ul>
            )}
            {save.error ? (
              <Refusal title="That download was refused" reason={save.error.message} />
            ) : null}
          </div>
        </div>
        <StepUpGate action="Downloading a matter export" state={save} />
      </Modal>
    </>
  );
}
