"use client";

import { useRouter } from "next/navigation";
import * as React from "react";

import { ConfirmDraft } from "@/components/app/confirm-draft";
import {
  NextAction,
  RequestDateLines,
  RequesterStatusPill,
  RequestTimeline,
} from "@/components/app/requester-status";
import { RequesterChanges } from "@/components/app/requested-changes";
import {
  Button,
  Card,
  CardBody,
  Chips,
  Empty,
  Mono,
  Notice,
  PageTitle,
  Pagination,
  Spinner,
} from "@/components/ui";
import { useApi } from "@/lib/hooks";
import type { RequestStatus } from "@/lib/types-status";
import { formatDateTime } from "@/lib/utils";
import { filterBySearch, ListSearch } from "@/components/app/list-search";

/*
  Sorting matters here more than on a list Legal reads, because a requester
  opens this page for one of two reasons: something is waiting on them, or they
  want to know where a particular request got to. Waiting on you first is the
  default for the first reason; the dates serve the second.
*/
const ORDERS = [
  { id: "waiting", label: "Waiting on me" },
  { id: "updated", label: "Last updated" },
  { id: "raised", label: "Recently raised" },
  { id: "expected", label: "Due soonest" },
] as const;

type Order = (typeof ORDERS)[number]["id"];

const PAGE_SIZE = 20;

function sortRequests(rows: RequestStatus[], order: Order): RequestStatus[] {
  const when = (value: string | null) =>
    value ? new Date(value).getTime() : 0;

  return [...rows].sort((a, b) => {
    if (order === "waiting") {
      const waits = (row: RequestStatus) =>
        Number(Boolean(row.awaiting_confirmation) || row.returned);
      const mine = waits(b) - waits(a);
      if (mine !== 0) return mine;
      return when(b.last_update) - when(a.last_update);
    }
    if (order === "expected") {
      // A request with no date is not the most urgent thing on the page, so it
      // sorts last rather than first, which is where an empty value lands if
      // nobody thinks about it.
      const left = a.agreed_date
        ? when(a.agreed_date)
        : Number.POSITIVE_INFINITY;
      const right = b.agreed_date
        ? when(b.agreed_date)
        : Number.POSITIVE_INFINITY;
      return left - right;
    }
    if (order === "raised") {
      return (
        when(b.timeline[0]?.occurred_at ?? null) -
        when(a.timeline[0]?.occurred_at ?? null)
      );
    }
    return when(b.last_update) - when(a.last_update);
  });
}

export default function MyRequests() {
  const router = useRouter();
  const { data, loading, error, reload } =
    useApi<RequestStatus[]>("/requests/mine");
  const [order, setOrder] = React.useState<Order>("waiting");
  const [page, setPage] = React.useState(1);
  const [term, setTerm] = React.useState("");
  const listTop = React.useRef<HTMLDivElement>(null);

  const all = React.useMemo(
    () => sortRequests(data ?? [], order),
    [data, order],
  );
  const sorted = React.useMemo(
    () =>
      filterBySearch(all, term, (row) => [
        row.subject,
        row.reference,
        row.matter_number,
        row.status,
        row.owner_first_name,
      ]),
    [all, term],
  );
  const rows = sorted.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);

  React.useEffect(() => {
    const anchor = globalThis.location?.hash.replace("#request-", "");
    if (!anchor) return;
    const position = all.findIndex((request) => String(request.id) === anchor);
    if (position >= 0) setPage(Math.floor(position / PAGE_SIZE) + 1);
  }, [all]);
  const waiting = (data ?? []).filter(
    (request) => request.awaiting_confirmation || request.returned,
  ).length;

  return (
    <div className="space-y-6">
      <PageTitle
        title="My requests"
        subtitle={
          waiting
            ? `${waiting} of these is waiting on you. Everything else is with Legal.`
            : "View your legal requests and their current status."
        }
        actions={
          <div className="flex flex-wrap items-center gap-3">
            {(data ?? []).length > 1 ? (
              <Chips
                options={[...ORDERS]}
                active={order}
                onChange={(id) => {
                  setOrder(id as Order);
                  setPage(1);
                }}
                label="Order"
              />
            ) : null}
            <Button variant="primary" onClick={() => router.push("/portal")}>
              Raise a request
            </Button>
          </div>
        }
      />

      {loading && !data ? (
        <Spinner />
      ) : error ? (
        <Empty
          title="Your requests could not be loaded"
          detail={error.message}
        />
      ) : !data?.length ? (
        <Empty title="You have no legal requests." />
      ) : (
        <div ref={listTop} className="scroll-mt-24 space-y-4">
          <ListSearch
            value={term}
            onChange={(value) => {
              setTerm(value);
              setPage(1);
            }}
            label="Search my requests"
            placeholder="Search by subject, reference or status"
          />
          {term.trim() ? (
            <p className="text-sm text-muted-foreground" aria-live="polite">
              {sorted.length === 0
                ? `No request matches "${term.trim()}".`
                : `${sorted.length} ${sorted.length === 1 ? "request matches" : "requests match"}.`}
            </p>
          ) : null}
          {rows.map((request) => (
            <Card
              key={request.reference}
              id={`request-${request.id}`}
              className="scroll-mt-24"
            >
              <CardBody className="space-y-4">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <div>
                    <div className="text-sm font-semibold">
                      {request.subject}
                    </div>
                    <Mono>{request.reference}</Mono>
                  </div>
                  <div className="flex flex-col items-end gap-1 text-right">
                    <RequesterStatusPill status={request.status} />
                    <NextAction request={request} />
                    <div className="text-xs text-muted-foreground">
                      {request.owner_first_name
                        ? `With ${request.owner_first_name}, `
                        : ""}
                      updated {formatDateTime(request.last_update)}
                    </div>
                  </div>
                </div>

                <div className="flex flex-col gap-3 xl:flex-row xl:items-center xl:justify-between">
                  <RequestTimeline request={request} />
                  <RequestDateLines request={request} />
                </div>

                {/*
                  The one place a requester acts rather than watches. Everything
                  else on this page reports what Legal is doing; this is the
                  step that is theirs, and it is the reason the page is worth
                  opening.
                */}
                {request.legal_note ? (
                  <Notice
                    tone={request.returned ? "warn" : "info"}
                    title={
                      request.returned
                        ? "Legal needs more information"
                        : "Legal's answer"
                    }
                  >
                    <p className="whitespace-pre-line">{request.legal_note}</p>
                    {request.returned && request.request_type_code ? (
                      <div className="mt-3">
                        <Button
                          size="sm"
                          variant="primary"
                          onClick={() =>
                            router.push(
                              `/portal/new/${request.request_type_code}?request=${request.id}`,
                            )
                          }
                        >
                          Update and resubmit
                        </Button>
                      </div>
                    ) : null}
                  </Notice>
                ) : null}

                {request.editable && !request.returned && request.request_type_code ? (
                  <div className="flex flex-wrap items-center gap-3">
                    <Button
                      size="sm"
                      onClick={() =>
                        router.push(
                          `/portal/new/${request.request_type_code}?request=${request.id}`,
                        )
                      }
                    >
                      Edit request
                    </Button>
                    <p className="text-xs text-muted-foreground">
                      You can edit this until Legal accepts it.
                    </p>
                  </div>
                ) : null}

                <RequesterChanges request={request} onChanged={reload} />

                {request.can_raise_again && request.request_type_code ? (
                  <div>
                    <Button
                      size="sm"
                      onClick={() =>
                        router.push(
                          `/portal/new/${request.request_type_code}?from=${request.id}`,
                        )
                      }
                    >
                      Raise again
                    </Button>
                  </div>
                ) : null}

                {request.awaiting_confirmation ? (
                  <ConfirmDraft
                    requestId={request.id}
                    waiting={request.awaiting_confirmation}
                  />
                ) : null}
              </CardBody>
            </Card>
          ))}
          <Pagination
            page={page}
            pageSize={PAGE_SIZE}
            total={sorted.length}
            noun="requests"
            onPage={(next) => {
              setPage(next);
              listTop.current?.scrollIntoView({ block: "start" });
            }}
          />
        </div>
      )}
    </div>
  );
}
