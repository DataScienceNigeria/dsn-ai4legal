"use client";

import { Pill, type Tone } from "@/components/ui";
import type { RequestStatus, RequesterStatus } from "@/lib/types";
import { cn } from "@/lib/utils";

const TONE: Record<RequesterStatus, Tone> = {
  Received: "neutral",
  "Under review": "info",
  "More information required": "warn",
  "In progress": "info",
  "Awaiting internal approval": "info",
  "Awaiting signature": "info",
  Completed: "good",
  Closed: "neutral",
};

export function RequesterStatusPill({ status }: Readonly<{ status: RequesterStatus }>) {
  return <Pill tone={TONE[status] ?? "neutral"}>{status}</Pill>;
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
