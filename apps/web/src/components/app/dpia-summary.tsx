import { Pill } from "@/components/ui";
import type { DpiaAnswerSummary } from "@/lib/types";

function GapGroup({
  title,
  count,
  tone,
  children,
}: Readonly<{
  title: string;
  count: number;
  tone: "bad" | "warn" | "neutral";
  children: React.ReactNode;
}>) {
  return (
    <details className="group border-t first:border-t-0">
      <summary className="flex cursor-pointer list-none items-center gap-3 px-4 py-2.5 text-sm hover:bg-foreground/[0.04] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring [&::-webkit-details-marker]:hidden">
        <span
          aria-hidden
          className="text-muted-foreground transition-transform group-open:rotate-90"
        >
          ›
        </span>
        <span className="flex-1 font-medium">{title}</span>
        <Pill tone={tone}>{count}</Pill>
        <span className="w-10 text-right text-xs text-muted-foreground group-open:hidden">Show</span>
        <span className="hidden w-10 text-right text-xs text-muted-foreground group-open:inline">
          Hide
        </span>
      </summary>
      <div className="px-4 pb-3 pl-10 text-sm leading-relaxed">{children}</div>
    </details>
  );
}

function sentence(label: string): string {
  return /[.?!]$/.test(label) ? label : `${label}.`;
}

/*
  The answers that are not a confirmed Yes, No or written answer, kept apart
  from the rest so a gap is never read as a low-risk answer.
*/
export function AnswerSummary({ summary }: Readonly<{ summary: DpiaAnswerSummary }>) {
  const { unanswered, uncertain, not_applicable: notApplicable, review_flags: flags } = summary;
  if (!unanswered.length && !uncertain.length && !notApplicable.length && !flags.length) {
    return null;
  }
  const list = "list-disc space-y-0.5 pl-5 md:columns-2 md:gap-8 [&>li]:break-inside-avoid";
  return (
    <section aria-label="Gaps in this assessment" className="overflow-hidden rounded-lg border">
      {flags.length ? (
        <div className="flex flex-wrap items-center gap-2 border-b bg-warning/10 px-4 py-2.5">
          <span className="text-sm font-semibold">Needs Privacy or Legal review</span>
          {flags.map((flag) => (
            <Pill key={flag} tone="warn">
              {flag}
            </Pill>
          ))}
        </div>
      ) : null}
      {unanswered.length ? (
        <GapGroup title="Unanswered" count={unanswered.length} tone="bad">
          <ul className={list}>
            {unanswered.map((label) => (
              <li key={label}>{label}</li>
            ))}
          </ul>
        </GapGroup>
      ) : null}
      {uncertain.length ? (
        <GapGroup title='Answered "I do not know"' count={uncertain.length} tone="warn">
          <ul className={list}>
            {uncertain.map((label) => (
              <li key={label}>{label}</li>
            ))}
          </ul>
        </GapGroup>
      ) : null}
      {notApplicable.length ? (
        <GapGroup title="Marked not applicable" count={notApplicable.length} tone="neutral">
          <ul className="list-disc space-y-0.5 pl-5">
            {notApplicable.map((item) => (
              <li key={item.label}>
                {sentence(item.label)}{" "}
                <span className="text-muted-foreground">
                  {item.reason ? `Reason: ${item.reason}` : "No reason given."}
                </span>
              </li>
            ))}
          </ul>
        </GapGroup>
      ) : null}
    </section>
  );
}
