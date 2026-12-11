"use client";

import * as React from "react";

import { useRoles } from "@/components/app/session";
import { StepUpGate } from "@/components/app/step-up";
import { Button, Field, Pill, Refusal, Textarea } from "@/components/ui";
import { api } from "@/lib/api";
import { useAction, useApi } from "@/lib/hooks";
import type { LegalHoldRow } from "@/lib/types-master";
import { formatDate } from "@/lib/utils";

export function LegalHoldPanel({
  objectType,
  objectId,
  objectReference,
}: Readonly<{ objectType: string; objectId: string; objectReference?: string | null }>) {
  const { has } = useRoles();
  const holds = useApi<LegalHoldRow[]>("/holds?status=active", []);
  const [placing, setPlacing] = React.useState(false);
  const [reason, setReason] = React.useState("");
  const [releaseReason, setReleaseReason] = React.useState<Record<string, string>>({});

  const active = (holds.data ?? []).find(
    (row) => row.object_type === objectType && row.object_id === objectId,
  );

  const place = useAction(async () => {
    await api("/holds", {
      method: "POST",
      body: { object_type: objectType, object_id: objectId, reason: reason.trim() },
    });
    setPlacing(false);
    setReason("");
    holds.reload();
  });

  const release = useAction(async (id: string) => {
    await api(`/holds/${id}/release`, {
      method: "POST",
      body: { reason: (releaseReason[id] ?? "").trim() },
    });
    holds.reload();
  });

  if (!has("counsel", "head_of_legal")) return null;
  const isHead = has("head_of_legal");

  return (
    <div className="space-y-2 rounded-md border p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">Legal hold</span>
        {active ? <Pill tone="bad">On hold</Pill> : <Pill tone="neutral">No hold</Pill>}
        {objectReference ? <span className="text-muted-foreground">{objectReference}</span> : null}
      </div>
      {active ? (
        <p className="text-muted-foreground">
          {`${active.reason} Placed by ${active.issued_by ?? "Legal"} on ${formatDate(active.issued_at)}.`}
        </p>
      ) : null}
      {!isHead ? (
        <p className="text-xs text-muted-foreground">
          Only the Head of Legal places or releases a legal hold.
        </p>
      ) : active ? (
        <>
          <Field label="Release reason" required>
            <Textarea
              rows={2}
              value={releaseReason[active.id] ?? ""}
              onChange={(event) =>
                setReleaseReason((prev) => ({ ...prev, [active.id]: event.target.value }))
              }
            />
          </Field>
          <Button
            size="sm"
            disabled={(releaseReason[active.id] ?? "").trim().length < 10 || release.busy}
            onClick={() => void release.run(active.id)}
          >
            Release the hold
          </Button>
          {(releaseReason[active.id] ?? "").trim().length < 10 ? (
            <span className="ml-2 text-xs text-muted-foreground">
              Give a release reason of at least 10 characters.
            </span>
          ) : null}
        </>
      ) : placing ? (
        <>
          <Field label="Hold reason" required error={place.error?.fieldErrors?.reason}>
            <Textarea rows={2} value={reason} onChange={(event) => setReason(event.target.value)} />
          </Field>
          <div className="flex gap-2">
            <Button size="sm" variant="primary" disabled={reason.trim().length < 10 || place.busy} onClick={() => void place.run()}>
              Place the hold
            </Button>
            <Button size="sm" onClick={() => setPlacing(false)}>Cancel</Button>
          </div>
        </>
      ) : (
        <Button size="sm" variant="destructive" onClick={() => setPlacing(true)}>
          Place a legal hold
        </Button>
      )}
      {place.error ? <Refusal title="That hold was refused" reason={place.error.message} /> : null}
      {release.error ? <Refusal title="That release was refused" reason={release.error.message} /> : null}
      <StepUpGate action="Releasing a legal hold" state={release} />
    </div>
  );
}
