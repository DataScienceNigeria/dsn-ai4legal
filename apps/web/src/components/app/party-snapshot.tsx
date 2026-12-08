"use client";

import type { PartySnapshot } from "@/lib/counterparty";
import { formatDate, titleCase } from "@/lib/utils";

const SOURCE_LABEL: Record<PartySnapshot["source"], string> = {
  execution: "Party details at signing",
  import: "Party details as recorded when the signed agreement was imported",
  migration: "Taken from the register at migration, not at signing",
};

export function PartySnapshotPanel({
  snapshot,
  current,
}: Readonly<{ snapshot: PartySnapshot | null; current: string | null }>) {
  if (!snapshot) return null;
  const rows: [string, string | null][] = [
    ["Legal name", snapshot.legal_name],
    [
      "Type",
      snapshot.counterparty_type ? titleCase(snapshot.counterparty_type) : null,
    ],
    ["Registration number", snapshot.registration_number],
    ["Registered address", snapshot.registered_address],
    [
      "Signatory",
      [snapshot.signatory_name, snapshot.signatory_title]
        .filter(Boolean)
        .join(", ") || null,
    ],
  ];
  return (
    <details
      className="rounded-md border bg-card p-3 text-sm"
      data-testid="party-snapshot"
    >
      <summary className="cursor-pointer font-medium">
        {SOURCE_LABEL[snapshot.source]}
        <span className="ml-2 text-xs font-normal text-muted-foreground">
          {`taken ${formatDate(snapshot.taken_at)}`}
        </span>
      </summary>
      <dl className="mt-2 grid gap-1 sm:grid-cols-[12rem_minmax(0,1fr)]">
        {rows.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-muted-foreground">{label}</dt>
            <dd>{value ?? "Not recorded"}</dd>
          </div>
        ))}
      </dl>
      {current && current !== snapshot.legal_name ? (
        <p className="mt-2 text-xs text-muted-foreground">
          {`The register now names this party "${current}". The agreement keeps the name above.`}
        </p>
      ) : null}
    </details>
  );
}
