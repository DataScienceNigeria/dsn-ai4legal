"use client";

import { useRouter } from "next/navigation";

import { Attachments } from "@/components/app/attachments";
import { RequesterStatusPill } from "@/components/app/requester-status";
import { Button, Card, CardBody, Mono, Notice, PageTitle, Spinner } from "@/components/ui";
import { useApi, useQueryParams, useRouteParams } from "@/lib/hooks";
import type { RequestStatus } from "@/lib/types";
import { formatDate } from "@/lib/utils";

export default function Submitted() {
  const { requestId } = useRouteParams<{ requestId: string }>();
  const router = useRouter();
  const refused = useQueryParams().get("refused");
  const { data, loading } = useApi<RequestStatus>(`/requests/${requestId}/status`);

  if (loading) return <Spinner />;
  if (!data) return null;

  return (
    <div className="space-y-6">
      <PageTitle title="Request received" subtitle="Keep your reference to follow it." />

      <Card>
        <CardBody className="space-y-3">
          <div className="flex items-baseline justify-between gap-3">
            <span className="text-sm text-muted-foreground">Your reference</span>
            <Mono className="text-sm">{data.reference}</Mono>
          </div>
          <div className="flex items-baseline justify-between gap-3">
            <span className="text-sm text-muted-foreground">Status</span>
            <RequesterStatusPill status={data.status} />
          </div>
          {data.next_action_by ? (
            <div className="flex items-baseline justify-between gap-3">
              <span className="text-sm text-muted-foreground">Next action by</span>
              <span className="text-sm">{data.next_action_by}</span>
            </div>
          ) : null}
          {data.expected_date ? (
            <div className="flex items-baseline justify-between gap-3">
              <span className="text-sm text-muted-foreground">Expected by</span>
              <span className="text-sm">{formatDate(data.expected_date)}</span>
            </div>
          ) : null}
        </CardBody>
      </Card>

      {/*
        A file refused on the way in is named here rather than swallowed. The
        request itself stood, so the message says which file and leaves the
        attachment panel below to try again.
      */}
      {refused ? (
        <Notice tone="warn" title="Some files did not go up">
          {refused}. Your request was received without them. Attach them again below.
        </Notice>
      ) : null}

      <Attachments requestId={requestId} />

      <Card>
        <CardBody className="space-y-3">
          <p className="text-sm leading-relaxed text-muted-foreground">
            Attach any other documents above. You will be notified if anything is needed from you.
          </p>
          <div className="flex flex-col gap-2 sm:flex-row">
            <Button variant="primary" onClick={() => router.push("/portal/status")}>
              Track this request
            </Button>
            <Button onClick={() => router.push("/portal")}>Raise another request</Button>
          </div>
        </CardBody>
      </Card>
    </div>
  );
}
