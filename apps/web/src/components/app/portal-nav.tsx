"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import * as React from "react";

import { Icon } from "@/components/app/icons";
import { useSession } from "@/components/app/session";
import { SignOutButton } from "@/components/app/sign-out";
import { cn } from "@/lib/utils";

/*
  The portal is a place people arrive at, finish something and leave. Every one
  of those exits has to be on the page: back to the workspace for anyone who
  has one, and a sign-out for anyone who does not, because a requester who has
  finished should not have to close the tab to leave.
*/
const WORKSPACE_ROLES = new Set([
  "counsel",
  "head_of_legal",
  "admin",
  "auditor",
  "management",
]);

/*
  What a department lead does here.

  They are not legal staff, so nothing in this rail reaches the workspace. Each
  entry is somewhere they can actually go, which is the whole test a navigation
  has to pass: an item that leads to a refusal is worse than no item.
*/
const SIDE_LINKS = [
  {
    href: "/portal",
    icon: "plus" as const,
    label: "Raise a request",
    detail: "Use Legal's services",
  },
  {
    href: "/portal/status",
    icon: "matters" as const,
    label: "My requests",
    detail: "View your requests and their status",
  },
  {
    href: "/portal/contracts",
    icon: "archive" as const,
    label: "My agreements",
    detail: "View signed agreements and request a change",
  },
  {
    href: "/portal/assessments",
    icon: "assessments" as const,
    label: "Data protection",
    detail: "Start or view an assessment",
  },
];

export function PortalNav() {
  const { me } = useSession();
  const pathname = usePathname();

  const hasWorkspace = (me?.roles ?? []).some((role) => WORKSPACE_ROLES.has(role));

  return (
    <nav className="flex items-center gap-1 sm:gap-2" aria-label="Portal">
      {me?.name ? (
        <span className="hidden text-sm text-muted-foreground sm:inline">{me.name}</span>
      ) : null}

      {hasWorkspace ? (
        <Link
          href="/workspace"
          title="Back to the workspace"
          className="whitespace-nowrap rounded-md border px-2.5 py-1.5 text-sm text-muted-foreground no-underline transition-colors hover:bg-foreground/[0.06] hover:text-foreground"
        >
          <span className="hidden sm:inline">Back to my workspace</span>
          <span className="sm:hidden">Workspace</span>
        </Link>
      ) : null}

      <Link
        href="/account"
        title="Account settings"
        className="whitespace-nowrap rounded-md border px-2.5 py-1.5 text-sm text-muted-foreground no-underline transition-colors hover:bg-foreground/[0.06] hover:text-foreground"
      >
        <span className="hidden sm:inline">Account</span>
        <span className="sr-only sm:hidden">Account settings</span>
        <Icon name="key" className="h-4 w-4 sm:hidden" />
      </Link>
      <SignOutButton size="sm" variant="destructive">
        <Icon name="signout" className="h-4 w-4" />
        <span className="hidden sm:inline">Sign out</span>
        <span className="sr-only sm:hidden">Sign out</span>
      </SignOutButton>
    </nav>
  );
}


/*
  The rail. On a narrow screen it becomes a row above the content rather than
  disappearing behind a control: three destinations fit across a phone, and a
  menu that has to be opened to find out what is in it is a menu nobody opens.
*/
const CONFIRMATIONS = {
  href: "/portal/confirmations",
  icon: "check" as const,
  label: "Confirmations",
  detail: "Drafts waiting on your part of the approval",
};

const CONFIRMING_ROLES = new Set(["finance", "procurement"]);

export function PortalSideNav() {
  const pathname = usePathname();
  const { me } = useSession();
  const links = (me?.roles ?? []).some((role) => CONFIRMING_ROLES.has(role))
    ? [CONFIRMATIONS, ...SIDE_LINKS]
    : SIDE_LINKS;

  return (
    <nav
      aria-label="Portal sections"
      className="w-full min-w-0 max-w-full shrink-0 lg:w-60"
    >
      <ul className="flex gap-1.5 overflow-x-auto pb-1 lg:sticky lg:top-6 lg:flex-col lg:gap-1 lg:overflow-visible lg:pb-0">
        {links.map((link) => {
          const active =
            pathname === link.href ||
            (link.href !== "/portal" && pathname.startsWith(`${link.href}/`));
          return (
            <li key={link.href} className="shrink-0 lg:min-w-0 lg:shrink">
              <Link
                href={link.href}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "flex min-h-11 items-center gap-2.5 whitespace-nowrap rounded-lg px-3 py-2.5 no-underline transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-1 focus-visible:ring-offset-background lg:items-start lg:whitespace-normal",
                  active
                    ? "bg-heading/10 font-medium text-heading shadow-[inset_0_-2px_0_currentColor] lg:shadow-[inset_3px_0_0_currentColor]"
                    : "text-muted-foreground hover:bg-foreground/[0.06] hover:text-foreground",
                )}
              >
                <Icon name={link.icon} className="mt-0.5 h-4 w-4 shrink-0" />
                <span className="min-w-0">
                  <span className={cn("block text-sm", active && "font-medium")}>
                    {link.label}
                  </span>
                  <span className="hidden text-xs leading-snug text-muted-foreground lg:block">
                    {link.detail}
                  </span>
                </span>
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
