"use client";

import Link from "next/link";

import { useRoles, useSession } from "@/components/app/session";
import { ContractsToSign } from "@/components/app/signing-delegations";
import {
  Button,
  Card,
  CardBody,
  CardHeader,
  DataTable,
  Empty,
  Kpi,
  MenuItem,
  More,
  PageTitle,
  Pill,
  Row,
  Spinner,
} from "@/components/ui";
import { useApi } from "@/lib/hooks";
import type { OperationalReport, WeeklyUpdate } from "@/lib/types";
import { firstName, relativeHours, titleCase } from "@/lib/utils";

/*
  A dashboard opened forty times a week should say who it belongs to. The hour
  is the browser's, not the server's, because it greets the person reading it.
*/
function greeting(name: string | null | undefined): string {
  const who = firstName(name);
  const hour = new Date().getHours();
  const part = hour < 12 ? "Good morning" : hour < 17 ? "Good afternoon" : "Good evening";
  return who ? `${part}, ${who}` : "Legal delivery";
}

export default function DeliveryDashboard() {
  const { entity, me } = useSession();
  const { has } = useRoles();
  const seesWeekly = has("head_of_legal", "management");
  const report = useApi<OperationalReport>("/reports/operational", [entity]);
  const weekly = useApi<WeeklyUpdate>(seesWeekly ? "/reports/weekly-update" : null, [entity, seesWeekly]);

  if (report.loading) return <Spinner label="Computing from lifecycle events" />;
  if (report.error) {
    return (
      <div className="space-y-6">
        <ContractsToSign />
        <Empty title="This report is not available to you" detail={report.error.message} />
      </div>
    );
  }

  const data = report.data!;
  const maxAgeing = Math.max(1, ...data.ageing.map((bucket) => bucket.count));

  return (
    <div className="space-y-6">
      <PageTitle
        title={greeting(me?.name)}
        actions={
          <>
            <Link href="/workspace/matters" className="no-underline">
              <Button size="sm" variant="primary">
                All matters
              </Button>
            </Link>
            <More>
              <MenuItem href="/workspace/triage">Triage</MenuItem>
              <MenuItem href="/workspace/review">Review queue</MenuItem>
              <MenuItem href="/workspace/metrics">Metrics</MenuItem>
            </More>
          </>
        }
      />

      <ContractsToSign />

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-5">
        <Kpi
          label="Open matters"
          value={data.open_matters}
          detail={`Across ${data.by_owner.length} owners`}
          href="/workspace/matters"
        />
        <Kpi
          label="Past service target"
          value={data.sla_breaches}
          tone={data.sla_breaches ? "bad" : "good"}
          detail={`${data.near_breaches} approaching`}
          href="/workspace/matters?filter=breach"
        />
        <Kpi
          label="Blocked"
          value={data.blocked}
          tone={data.blocked ? "warn" : "neutral"}
          detail="Awaiting someone"
          href="/workspace/matters?filter=waiting"
        />
        <Kpi
          label="Median turnaround"
          value={data.turnaround_median_hours === null ? "Not yet" : relativeHours(data.turnaround_median_hours)}
          detail="Acceptance to execution"
          href="/workspace/metrics"
        />
        {/*
          Library reviews, not obligations. Legal does not work a consultant's
          milestones, so counting them here asked the legal team to answer for
          somebody else's schedule. What an agreement requires is read from the
          agreement, in the archive.
        */}
        <Kpi
          label="Library reviews overdue"
          value={data.reviews_overdue}
          tone={data.reviews_overdue ? "bad" : "good"}
          detail="Clauses past their review date"
          href="/workspace/library"
        />
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader title="Workload by owner" subtitle="Open matters by owner" />
          <DataTable minWidth="20rem" label="Workload by owner">
            <Row cols="minmax(0,1fr) 5.625rem 5.625rem" head>
              <div>Owner</div>
              <div className="text-right">Open</div>
              <div className="text-right">Past target</div>
            </Row>
            {data.by_owner.length === 0 ? (
              <Empty title="No open matters in this entity" />
            ) : (
              data.by_owner.map((owner) => (
                <Row key={owner.owner_name} cols="minmax(0,1fr) 5.625rem 5.625rem">
                  <div className="min-w-0 truncate">
                    {owner.owner_id ? (
                      <Link
                        href={`/workspace/matters?owner=${owner.owner_id}&owner_name=${encodeURIComponent(owner.owner_name)}`}
                      >
                        {owner.owner_name}
                      </Link>
                    ) : (
                      owner.owner_name
                    )}
                  </div>
                  <div className="text-right tabular-nums">{owner.open_matters}</div>
                  <div className="text-right">
                    {owner.breached ? (
                      <Link
                        href={`/workspace/matters?owner=${owner.owner_id}&owner_name=${encodeURIComponent(owner.owner_name)}&filter=breach`}
                        className="no-underline"
                      >
                        <Pill tone="bad" className="h-5">{owner.breached}</Pill>
                      </Link>
                    ) : (
                      <span className="text-muted-foreground">0</span>
                    )}
                  </div>
                </Row>
              ))
            )}
          </DataTable>
        </Card>

        <Card>
          <CardHeader title="Ageing" subtitle="Time since each matter was accepted" />
          <CardBody className="space-y-2.5">
            {data.ageing.map((bucket) => (
              <div key={bucket.label} className="flex items-center gap-3">
                <div className="w-20 shrink-0 text-xs text-muted-foreground">{bucket.label}</div>
                <div className="h-4 flex-1 overflow-hidden rounded-sm bg-muted">
                  <div
                    className="h-full rounded-sm bg-brand"
                    style={{ width: `${(bucket.count / maxAgeing) * 100}%` }}
                  />
                </div>
                <div className="w-8 text-right text-xs tabular-nums">{bucket.count}</div>
              </div>
            ))}
          </CardBody>
        </Card>

        <Card>
          <CardHeader title="By tier" />
          <DataTable minWidth="12rem" label="Open matters by tier">
            {Object.entries(data.by_tier).length === 0 ? (
              <Empty title="Nothing open" />
            ) : (
              Object.entries(data.by_tier)
                .sort(([left], [right]) => left.localeCompare(right))
                .map(([tier, count]) => (
                  <Row key={tier} cols="minmax(0,1fr) 3.75rem">
                    <div>
                      <Link href={`/workspace/matters?tier=${tier}`}>{titleCase(tier)}</Link>
                    </div>
                    <div className="text-right tabular-nums">{count}</div>
                  </Row>
                ))
            )}
          </DataTable>
        </Card>

        {seesWeekly ? (
        <Card>
          <CardHeader
            title="Weekly update"
            subtitle="Review before sharing."
            actions={<Link href="/workspace/capabilities" className="text-xs">AI usage</Link>}
          />
          <CardBody className="space-y-3 text-sm">
            {weekly.loading ? (
              <Spinner />
            ) : weekly.error ? (
              <div className="text-xs text-muted-foreground">{weekly.error.message}</div>
            ) : weekly.data ? (
              <>
                {(
                  [
                    ["Delivery", weekly.data.delivery],
                    ["Blockers", weekly.data.blockers],
                    ["Next actions", weekly.data.next_actions],
                  ] as const
                ).map(([heading, lines]) => (
                  <div key={heading}>
                    <div className="text-xs font-semibold text-muted-foreground">{heading}</div>
                    <ul className="mt-1 space-y-1">
                      {lines.map((line) => (
                        <li key={line} className="flex gap-2 leading-relaxed">
                          <span aria-hidden className="text-muted-foreground">&bull;</span>
                          <span>{line}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                ))}
              </>
            ) : null}
          </CardBody>
        </Card>
        ) : null}
      </div>
    </div>
  );
}
