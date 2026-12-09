"use client";

import Link from "next/link";

import { useSession } from "@/components/app/session";
import { TierPill } from "@/components/app/status";
import {
  Card,
  CardHeader,
  DataTable,
  Empty,
  PageTitle,
  Pagination,
  Pill,
  Row,
  Spinner,
  usePaged,
} from "@/components/ui";
import { useApi } from "@/lib/hooks";
import type { TriageRow } from "@/lib/types";
import { formatDate, relativeHours } from "@/lib/utils";

const EMPTY: TriageRow[] = [];

export default function TriageQueue() {
  const { entity } = useSession();
  const { data, loading, error } = useApi<TriageRow[]>("/triage", [entity]);
  const paged = usePaged(data ?? EMPTY);

  return (
    <div className="space-y-6">
      <PageTitle
        title="Triage"
        subtitle="Review new legal requests and decide what happens next."
      />

      <Card>
        <CardHeader
          title="Awaiting triage"
          subtitle={data ? `${data.length} in ${entity}` : undefined}
        />
        <DataTable minWidth="56rem" label="Awaiting triage">
          <Row
            cols="7.5rem minmax(0,1.4fr) minmax(0,1fr) 5.625rem 5rem 5.625rem 6.875rem"
            head
          >
            <div>Reference</div>
            <div>Request</div>
            <div>Counterparty</div>
            <div>Privacy</div>
            <div>Age</div>
            <div>Suggested</div>
            <div>Needed by</div>
          </Row>

          {loading ? (
            <Spinner />
          ) : error ? (
            <Empty
              title="The queue is not available to you"
              detail={error.message}
            />
          ) : !data?.length ? (
            <Empty title="No requests are waiting for review." />
          ) : (
            paged.pageRows.map((row) => (
              <Link
                key={row.request_id}
                href={`/workspace/triage/${row.request_id}`}
                className="block no-underline text-foreground hover:bg-muted/60"
              >
                <Row cols="7.5rem minmax(0,1.4fr) minmax(0,1fr) 5.625rem 5rem 5.625rem 6.875rem">
                  <div className="whitespace-nowrap font-mono text-2xs text-muted-foreground">
                    {row.reference}
                  </div>
                  <div className="min-w-0">
                    <div className="flex min-w-0 items-center gap-1.5">
                      {row.urgent ? <Pill tone="bad">Urgent</Pill> : null}
                      <span className="truncate font-medium">
                        {row.subject}
                      </span>
                    </div>
                    <div className="truncate text-xs text-muted-foreground">
                      {row.requester_department
                        ? `${row.request_type}, ${row.requester_department}`
                        : row.request_type}
                    </div>
                  </div>
                  <div className="truncate">
                    {row.counterparty ?? "Not stated"}
                  </div>
                  <div>
                    {row.privacy_flag ? (
                      <Pill tone="warn">
                        <span aria-hidden className="mr-1">
                          &#9873;
                        </span>
                        Flagged
                      </Pill>
                    ) : (
                      <span className="text-xs text-muted-foreground">
                        None
                      </span>
                    )}
                  </div>
                  <div className="text-xs text-muted-foreground">
                    {relativeHours(row.age_hours)}
                  </div>
                  <div>
                    <TierPill tier={row.suggested_tier} />
                  </div>
                  <div className="whitespace-nowrap text-xs text-muted-foreground">
                    {formatDate(row.required_date)}
                    {row.counterparty_deadline ? (
                      <div>Theirs {formatDate(row.counterparty_deadline)}</div>
                    ) : null}
                  </div>
                </Row>
              </Link>
            ))
          )}
        </DataTable>
        {paged.total > paged.pageSize ? (
          <div className="border-t px-4 py-3 sm:px-5">
            <Pagination
              page={paged.page}
              pageSize={paged.pageSize}
              total={paged.total}
              noun="requests"
              onPage={paged.setPage}
            />
          </div>
        ) : null}
      </Card>
    </div>
  );
}
