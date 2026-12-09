"use client";

import { Pill } from "@/components/ui";
import { REQUESTER_STATUS_TONE } from "@/lib/copy";
import type { RequestStatus, RequesterStatus } from "@/lib/types-status";
import { cn, formatDate } from "@/lib/utils";

export function RequesterStatusPill({ status }: Readonly<{ status: RequesterStatus }>) {
  return <Pill tone={REQUESTER_STATUS_TONE[status] ?? "neutral"}>{status}</Pill>;
}

export function NextAction({ request }: Readonly<{ request: RequestStatus }>) {
  if (!request.next_action_by) return null;
  const yours = request.next_action_by === "You";
  return (
    <span className={cn("text-xs", yours ? "font-medium text-warning-foreground dark:text-warning" : "text-muted-foreground")}>
      Next action by: {request.next_action_by}
    </span>
  );
}

export function RequestDateLines({ request }: Readonly<{ request: RequestStatus }>) {
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs xl:justify-end">
      {request.date_state === "overdue" && request.overdue_since ? (
        <p className="flex items-center gap-1.5 font-medium text-destructive">
          <span aria-hidden>▲</span> Overdue since {formatDate(request.overdue_since)}
        </p>
      ) : request.agreed_date ? (
        <p className="text-muted-foreground">Agreed completion date: {formatDate(request.agreed_date)}</p>
      ) : (
        <p className="text-muted-foreground">Completion date not yet confirmed</p>
      )}
      {request.revised && request.revised_at ? (
        <p className="text-muted-foreground">Revised on {formatDate(request.revised_at)}</p>
      ) : null}
      {request.requested_date ? (
        <p className="text-muted-foreground">Your requested date: {formatDate(request.requested_date)}</p>
      ) : null}
    </div>
  );
}

export function RequestTimeline({ request }: Readonly<{ request: RequestStatus }>) {
  return (
    <ol className="flex flex-wrap items-center gap-1.5" aria-label="Progress">
      {request.timeline.map((entry) => (
        <li
          key={entry.stage}
          aria-current={entry.current ? "step" : undefined}
          className={cn(
            "rounded-md border px-2.5 py-1 text-xs",
            entry.current && "border-brand bg-brand/10 font-medium text-brand",
            !entry.current && entry.done && "text-foreground",
            !entry.current && !entry.done && "text-muted-foreground",
          )}
        >
          {entry.label}
        </li>
      ))}
    </ol>
  );
}
