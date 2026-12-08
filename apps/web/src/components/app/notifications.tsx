"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import * as React from "react";

import { Icon } from "@/components/app/icons";
import { useSession } from "@/components/app/session";
import { Notice } from "@/components/ui";
import { api } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import type { NotificationItem, NotificationPage } from "@/lib/types";
import { cn, relativeHours } from "@/lib/utils";

const KIND_LABEL: Record<string, string> = {
  matter_assigned: "Assigned",
  matter_reassigned: "Reassigned",
  approval_waiting: "Approval",
  approval_decided: "Approval",
  approval_invalidated: "Re-approval",
  findings_raised: "Review",
  request_returned: "Request",
  request_resubmitted: "Request",
  proposal_change_added: "Proposal",
  proposal_withdrawn: "Proposal",
  proposal_replaced: "Proposal",
  urgent_request: "Urgent",
  privacy_flag: "Privacy",
  dpia_submitted: "Assessment",
  dpia_decided: "Assessment",
  contract_issue: "Issue",
  contract_issue_resolved: "Issue",
  change_request: "Change",
  change_determined: "Change",
  consultant_review: "Counsel",
  consultant_returned: "Counsel",
};

export const UNAVAILABLE_LINE = "This record is no longer available to you, or it has moved.";
const LANDED_EVENT = "dsn-lai:notification-landed";
export const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function withNotification(href: string, id: string): string {
  const [path, hash] = href.split("#");
  const joined = `${path}${path.includes("?") ? "&" : "?"}n=${id}`;
  return hash ? `${joined}#${hash}` : joined;
}

function age(iso: string): string {
  const hours = (Date.now() - new Date(iso).getTime()) / 3_600_000;
  return hours < 1 ? "just now" : `${relativeHours(hours)} ago`;
}

/*
  The bell. Work routed to a person was announced only through the outbox,
  which carries mail to an external connector the platform may not be cleared
  or configured to use, so nothing reached them inside the product.

  Scoped to the working entity like everything else. Switching organisation
  changes what is in the bell, because the work behind it belongs to one
  organisation and clearing it in the other would be a different queue.
*/
export function Notifications({ entity }: Readonly<{ entity: string }>) {
  const router = useRouter();
  const pathname = usePathname();
  const [open, setOpen] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const box = React.useRef<HTMLDivElement>(null);
  const page = useApi<NotificationPage>("/workspace/notifications", [entity]);

  React.useEffect(() => setOpen(false), [entity]);

  React.useEffect(() => {
    if (!open) return;
    function away(event: MouseEvent) {
      if (!box.current?.contains(event.target as Node)) setOpen(false);
    }
    function escape(event: KeyboardEvent) {
      if (event.key === "Escape") setOpen(false);
    }
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("mousedown", away);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);

  React.useEffect(() => {
    const again = () => page.reload();
    globalThis.addEventListener(LANDED_EVENT, again);
    return () => globalThis.removeEventListener(LANDED_EVENT, again);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const unread = page.data?.unread ?? 0;
  const outstanding = page.data?.outstanding ?? 0;
  const items = page.data?.notifications ?? [];
  const pinned = items.filter((item) => item.outstanding);
  const rest = items.filter((item) => !item.outstanding);

  function openItem(item: NotificationItem) {
    setOpen(false);
    if (item.href && item.available) {
      router.push(withNotification(item.href, item.id));
      return;
    }
    router.push(`${pathname}?n=${item.id}`);
  }

  async function dismiss(item: NotificationItem) {
    setBusy(true);
    try {
      await api(`/workspace/notifications/${encodeURIComponent(item.id)}/dismiss`, {
        method: "POST",
      });
      page.reload();
    } finally {
      setBusy(false);
    }
  }

  async function markRead(item: NotificationItem) {
    setBusy(true);
    try {
      await api(`/workspace/notifications/${encodeURIComponent(item.id)}/read`, { method: "POST" });
      page.reload();
    } finally {
      setBusy(false);
    }
  }

  async function clearAll() {
    setBusy(true);
    try {
      await api("/workspace/notifications/read-all", { method: "POST" });
      page.reload();
    } finally {
      setBusy(false);
    }
  }

  function row(item: NotificationItem) {
    return (
      <li key={item.id} className="group relative" data-notification={item.id}>
        <button
          type="button"
          onClick={() => openItem(item)}
          className={cn(
            "flex w-full flex-col gap-1 px-3.5 py-2.5 pr-20 text-left transition-colors hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset",
            !item.read_at && "bg-brand/[0.06]",
          )}
        >
          <span className="flex items-center gap-2">
            {!item.read_at ? (
              <>
                <span aria-hidden className="h-1.5 w-1.5 shrink-0 rounded-full bg-brand" />
                <span className="sr-only">Unread</span>
              </>
            ) : (
              <Icon name="check" className="h-3 w-3 shrink-0 text-muted-foreground" />
            )}
            <span className="text-2xs uppercase tracking-wide text-muted-foreground">
              {item.available
                ? (KIND_LABEL[item.kind] ?? item.kind.replace(/_/g, " "))
                : "Unavailable"}
            </span>
            <span className="ml-auto shrink-0 text-2xs text-muted-foreground">
              {age(item.created_at)}
            </span>
          </span>
          <span
            className={cn(
              "text-sm font-medium leading-snug",
              !item.available && "font-normal italic text-muted-foreground",
            )}
          >
            {item.title}
          </span>
          {item.body ? (
            <span className="line-clamp-2 text-xs leading-relaxed text-muted-foreground">
              {item.body}
            </span>
          ) : null}
        </button>
        <span className="absolute right-2.5 top-2.5">
          {item.outstanding ? (
            item.read_at ? null : (
              <button
                type="button"
                disabled={busy}
                onClick={() => void markRead(item)}
                className="rounded px-1.5 py-0.5 text-2xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50"
              >
                Mark read
              </button>
            )
          ) : (
            <button
              type="button"
              disabled={busy}
              aria-label={`Dismiss ${item.title}`}
              onClick={() => void dismiss(item)}
              className="rounded px-1.5 py-0.5 text-2xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50"
            >
              Dismiss
            </button>
          )}
        </span>
      </li>
    );
  }

  return (
    <div ref={box} className="relative">
      <button
        type="button"
        aria-label={`Notifications, ${unread} unread, ${outstanding} needing action`}
        aria-expanded={open}
        onClick={() => setOpen((was) => !was)}
        className="relative flex h-9 w-9 items-center justify-center rounded-md border border-border bg-card text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-1 focus-visible:ring-offset-background"
      >
        <Icon name="bell" className="h-[1.15rem] w-[1.15rem]" />
        {unread > 0 ? (
          <span className="absolute -right-1 -top-1 flex h-[1.1rem] min-w-[1.1rem] items-center justify-center rounded-full bg-destructive px-1 text-2xs font-semibold tabular-nums text-destructive-foreground ring-2 ring-card">
            {unread > 9 ? "9+" : unread}
          </span>
        ) : null}
      </button>

      {open ? (
        <div className="absolute right-0 z-40 mt-1.5 w-[min(24rem,calc(100vw-2rem))] overflow-hidden rounded-lg border bg-popover shadow-lg">
          <div className="flex items-center justify-between gap-3 border-b px-3.5 py-2.5">
            <span className="flex items-center gap-2 text-sm font-medium">
              <span data-count="unread">{unread ? `${unread} unread` : "Nothing unread"}</span>
              <span aria-hidden className="text-border">
                |
              </span>
              <span
                data-count="outstanding"
                className={cn(
                  outstanding
                    ? "text-warning-foreground dark:text-warning"
                    : "text-muted-foreground",
                )}
              >
                {outstanding} need{outstanding === 1 ? "s" : ""} action
              </span>
            </span>
            {unread > 0 ? (
              <button
                type="button"
                disabled={busy}
                onClick={() => void clearAll()}
                className="text-xs text-muted-foreground underline underline-offset-2 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50"
              >
                Mark all read
              </button>
            ) : null}
          </div>

          {items.length === 0 ? (
            <p className="px-3.5 py-6 text-sm leading-relaxed text-muted-foreground">
              Nothing yet in {entity}. Work assigned to you, an approval reaching you and
              findings raised on your matters arrive here.
            </p>
          ) : (
            <div className="max-h-[28rem] overflow-y-auto">
              {pinned.length ? (
                <section aria-label="Needs action" className="border-b bg-warning/[0.06]">
                  <h3 className="px-3.5 pb-1 pt-2.5 text-2xs font-semibold uppercase tracking-wide text-muted-foreground">
                    Needs action
                  </h3>
                  <ul className="pb-1">{pinned.map(row)}</ul>
                </section>
              ) : null}
              {rest.length ? (
                <section aria-label="Everything else">
                  {pinned.length ? (
                    <h3 className="px-3.5 pb-1 pt-2.5 text-2xs font-semibold uppercase tracking-wide text-muted-foreground">
                      Everything else
                    </h3>
                  ) : null}
                  <ul className="py-1">{rest.map(row)}</ul>
                </section>
              ) : null}
            </div>
          )}
        </div>
      ) : null}
    </div>
  );
}

export function SessionNotifications() {
  const { me, entity } = useSession();
  if (!me) return null;
  return <Notifications entity={entity} />;
}

/*
  Where a notification lands. The bell adds ?n= to the link it opens; this
  marks that notification read only once the destination has rendered, scrolls
  to the item the notification is about and highlights it. When the record is
  no longer there for this person, the page says so in one plain line.
*/
export function NotificationLanding() {
  const params = useSearchParams();
  const pathname = usePathname();
  const raw = params.get("n");
  const id = raw && UUID_PATTERN.test(raw) ? raw : null;
  const [gone, setGone] = React.useState(false);

  React.useEffect(() => {
    setGone(false);
    if (!id) return;
    let cancelled = false;
    const timer = globalThis.setTimeout(async () => {
      try {
        const path = `/workspace/notifications/${encodeURIComponent(id)}/read`;
        const result = await api<NotificationItem>(path, {
          method: "POST",
        });
        if (!cancelled && !result.available) setGone(true);
      } catch {
        if (!cancelled) setGone(true);
      }
      globalThis.dispatchEvent(new Event(LANDED_EVENT));
    }, 400);
    return () => {
      cancelled = true;
      globalThis.clearTimeout(timer);
    };
  }, [id, pathname]);

  React.useEffect(() => {
    const section = globalThis.location.hash.slice(1);
    if (!section) return;
    let tries = 0;
    const seek = globalThis.setInterval(() => {
      tries += 1;
      const element = document.getElementById(section);
      if (element) {
        globalThis.clearInterval(seek);
        element.scrollIntoView({ behavior: "smooth", block: "center" });
        element.classList.add("notification-target");
        globalThis.setTimeout(() => element.classList.remove("notification-target"), 4000);
      } else if (tries > 40) {
        globalThis.clearInterval(seek);
      }
    }, 150);
    return () => globalThis.clearInterval(seek);
  }, [id, pathname, params]);

  if (!gone) return null;
  return (
    <div className="mb-4" role="status">
      <Notice tone="neutral">{UNAVAILABLE_LINE}</Notice>
    </div>
  );
}
