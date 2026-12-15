"use client";

import * as React from "react";

import {
  Button,
  Card,
  CardBody,
  CardHeader,
  Pill,
} from "@/components/ui";
import { LoadLatest } from "@/components/app/load-latest";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import type { EditConflict, RequestDetail, RequestEdit } from "@/lib/types";
import { formatDateTime } from "@/lib/utils";

export function EditConflicts({
  request,
  canSettle,
  onSettled,
  onLoadLatest,
}: Readonly<{
  request: RequestDetail;
  canSettle: boolean;
  onSettled: () => void;
  onLoadLatest: () => void;
}>) {
  const settle = useAction(
    async (conflict: EditConflict, use: "legal" | "requester") => {
      await api(`/triage/${request.id}/conflicts/${conflict.field}`, {
        method: "POST",
        body: { use, revision: request.revision },
      });
      onSettled();
    },
  );

  if (!request.edit_conflicts.length) return null;

  return (
    <Card id="edit-conflicts" className="scroll-mt-24 border-warning/40">
      <CardHeader
        title="Choose which answer to use"
        subtitle="The requester changed these answers after Legal corrected them. Legal's correction stays in place until you choose. Settle each one before accepting."
      />
      <CardBody className="divide-y">
        {request.edit_conflicts.map((conflict) => (
          <div key={conflict.field} className="space-y-3 py-4 first:pt-0 last:pb-0">
            <h3 className="text-sm font-medium">{conflict.label}</h3>
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="flex flex-col items-start gap-2 rounded-md border p-3">
                <span className="text-xs text-muted-foreground">Legal&apos;s correction</span>
                <span className="min-w-0 break-words text-sm">{conflict.legal_value}</span>
                <Button
                  size="sm"
                  className="mt-auto"
                  disabled={!canSettle || settle.busy}
                  aria-label={`Keep the correction for ${conflict.label}`}
                  onClick={() => void settle.run(conflict, "legal")}
                >
                  Keep the correction
                </Button>
              </div>
              <div className="flex flex-col items-start gap-2 rounded-md border p-3">
                <span className="text-xs text-muted-foreground">Requester&apos;s new answer</span>
                <span className="min-w-0 break-words text-sm">{conflict.requester_value}</span>
                <Button
                  size="sm"
                  className="mt-auto"
                  disabled={!canSettle || settle.busy}
                  aria-label={`Use the new answer for ${conflict.label}`}
                  onClick={() => void settle.run(conflict, "requester")}
                >
                  Use the new answer
                </Button>
              </div>
            </div>
          </div>
        ))}
        {settle.error ? (
          <p role="alert" className="pt-3 text-sm text-destructive">
            {settle.error.message}
          </p>
        ) : null}
        <LoadLatest
          error={settle.error}
          onLoad={() => {
            settle.clearError();
            onLoadLatest();
          }}
        />
      </CardBody>
    </Card>
  );
}

function Edit({ edit }: Readonly<{ edit: RequestEdit }>) {
  const empty =
    !edit.changes.length && !edit.files_added.length && !edit.files_replaced.length;
  return (
    <div className="space-y-3">
      {edit.changes.map((change) => (
        <div key={change.label} className="space-y-1 text-sm">
          <div className="text-muted-foreground">{change.label}</div>
          <div className="grid gap-1 sm:grid-cols-2 sm:gap-4">
            <div className="min-w-0 whitespace-pre-wrap break-words text-muted-foreground">
              <span className="mr-1.5 text-xs">Before:</span>
              <span className="line-through">{change.before}</span>
            </div>
            <div className="min-w-0 whitespace-pre-wrap break-words">
              <span className="mr-1.5 text-xs text-muted-foreground">Now:</span>
              {change.after}
            </div>
          </div>
        </div>
      ))}
      {edit.files_added.length ? (
        <p className="break-words text-sm">
          <span className="text-muted-foreground">Files added: </span>
          {edit.files_added.join(", ")}
        </p>
      ) : null}
      {edit.files_replaced.length ? (
        <p className="break-words text-sm">
          <span className="text-muted-foreground">Files replaced: </span>
          {edit.files_replaced.join(", ")}
        </p>
      ) : null}
      {empty ? (
        <p className="text-sm text-muted-foreground">Sent back with no answer changed.</p>
      ) : null}
    </div>
  );
}

export function RequestEdits({ edits }: Readonly<{ edits: RequestEdit[] }>) {
  if (!edits.length) return null;
  return (
    <Card>
      <CardHeader
        title="Changes by the requester"
        subtitle="Every version since the request was first submitted, newest first."
        actions={<Pill tone="info">Version {edits[0].number}</Pill>}
      />
      <CardBody className="space-y-3">
        {edits.map((edit, index) => (
          <details key={edit.number} open={index === 0} className="rounded-md border p-3">
            <summary className="cursor-pointer text-sm font-medium">
              Version {edit.number}, {formatDateTime(edit.saved_at)}
            </summary>
            <div className="mt-3">
              <Edit edit={edit} />
            </div>
          </details>
        ))}
      </CardBody>
    </Card>
  );
}
