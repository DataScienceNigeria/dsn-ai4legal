"use client";

import * as React from "react";

import { useRoles, useSession } from "@/components/app/session";
import { StepUpGate } from "@/components/app/step-up";
import {
  Button,
  Card,
  CardBody,
  CardHeader,
  Chips,
  DataState,
  Field,
  Pill,
  Refusal,
  Textarea,
} from "@/components/ui";
import { api } from "@/lib/api";
import { useAction, useApi } from "@/lib/hooks";
import type { MergeRequestRow } from "@/lib/types-master";
import { formatDate, titleCase } from "@/lib/utils";

const STATUSES = [
  { id: "all", label: "All" },
  { id: "pending", label: "Pending" },
  { id: "approved", label: "Approved" },
  { id: "rejected", label: "Rejected" },
];

export function CounterpartyMergeRequests() {
  const { has } = useRoles();
  const { me } = useSession();
  const [status, setStatus] = React.useState("all");
  const [reasons, setReasons] = React.useState<Record<string, string>>({});
  const requests = useApi<MergeRequestRow[]>(
    `/counterparty-merges?status=${encodeURIComponent(status)}`,
    [status],
  );

  const decide = useAction(async (id: string, decision: string) => {
    await api(`/counterparty-merges/${id}/decision`, {
      method: "POST",
      body: { decision, reason: (reasons[id] ?? "").trim() },
    });
    requests.reload();
  });

  if (!has("counsel", "head_of_legal")) return null;

  const rows = requests.data ?? [];
  return (
    <div className="space-y-4">
      <Chips options={STATUSES} active={status} onChange={setStatus} label="Merge request status" />
      <StepUpGate action="Approving a counterparty merge" state={decide} />
      {decide.error ? (
        <Refusal title="That merge decision was refused" reason={decide.error.message} />
      ) : null}
      <Card>
        <CardHeader title="Merge requests" subtitle="A different Legal person must approve each merge." />
        <CardBody>
          <DataState
            loading={requests.loading}
            errorMessage={requests.error?.message}
            errorTitle="Merge requests are not available to you"
            isEmpty={rows.length === 0}
            emptyTitle="No merge requests in this status"
          >
            <ul className="space-y-3">
              {rows.map((row) => {
                const proposedByMe = me?.id === row.proposed_by_id;
                const reason = (reasons[row.id] ?? "").trim();
                const reasonError = decide.error?.fieldErrors?.reason;
                return (
                  <li key={row.id} className="rounded-md border p-3 text-sm">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-medium">
                        {`${row.source_legal_name ?? row.source_reference} into ${row.target_legal_name ?? row.target_reference}`}
                      </span>
                      <Pill tone={row.status === "pending" ? "warn" : row.status === "approved" ? "good" : "neutral"}>
                        {titleCase(row.status)}
                      </Pill>
                    </div>
                    <p className="mt-1 text-muted-foreground">{row.reason}</p>
                    <p className="mt-1 text-xs text-muted-foreground">
                      {`Proposed by ${row.proposed_by ?? "a Legal user"} on ${formatDate(row.created_at)}`}
                    </p>
                    {row.status === "pending" ? (
                      <div className="mt-3 space-y-2">
                        <Field
                          label="Reason"
                          required
                          hint="Between 10 and 2000 characters."
                          error={reasonError}
                        >
                          <Textarea
                            rows={2}
                            value={reasons[row.id] ?? ""}
                            onChange={(event) =>
                              setReasons((prev) => ({ ...prev, [row.id]: event.target.value }))
                            }
                          />
                        </Field>
                        <div className="flex flex-wrap items-center gap-2">
                          {proposedByMe ? (
                            <span className="text-sm text-muted-foreground">
                              You proposed this merge.
                            </span>
                          ) : (
                            <Button
                              size="sm"
                              variant="primary"
                              disabled={reason.length < 10 || decide.busy}
                              onClick={() => void decide.run(row.id, "approved")}
                            >
                              Approve
                            </Button>
                          )}
                          <Button
                            size="sm"
                            variant="destructive"
                            disabled={reason.length < 10 || decide.busy}
                            onClick={() => void decide.run(row.id, "rejected")}
                          >
                            Reject
                          </Button>
                          {reason.length < 10 ? (
                            <span className="text-xs text-muted-foreground">
                              Give a reason of at least 10 characters.
                            </span>
                          ) : null}
                        </div>
                      </div>
                    ) : row.decision_reason ? (
                      <p className="mt-2 text-xs text-muted-foreground">
                        {`Decided by ${row.decided_by ?? "a Legal user"}: ${row.decision_reason}`}
                      </p>
                    ) : null}
                  </li>
                );
              })}
            </ul>
          </DataState>
        </CardBody>
      </Card>
    </div>
  );
}
