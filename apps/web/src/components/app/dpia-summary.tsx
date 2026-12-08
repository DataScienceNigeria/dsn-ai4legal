import { Notice, Pill } from "@/components/ui";
import type { DpiaAnswerSummary } from "@/lib/types";

/*
  The answers that are not a confirmed Yes, No or written answer, kept apart
  from the rest so a gap is never read as a low-risk answer.
*/
export function AnswerSummary({ summary }: Readonly<{ summary: DpiaAnswerSummary }>) {
  const { unanswered, uncertain, not_applicable: notApplicable, review_flags: flags } = summary;
  if (!unanswered.length && !uncertain.length && !notApplicable.length && !flags.length) {
    return null;
  }
  return (
    <div className="space-y-3">
      {flags.length ? (
        <Notice tone="warn" title="Needs Privacy or Legal review">
          <div className="flex flex-wrap gap-1.5">
            {flags.map((flag) => (
              <Pill key={flag} tone="warn">
                {flag}
              </Pill>
            ))}
          </div>
        </Notice>
      ) : null}
      {unanswered.length ? (
        <Notice tone="bad" title={`Unanswered (${unanswered.length})`}>
          <ul className="list-disc space-y-0.5 pl-5">
            {unanswered.map((label) => (
              <li key={label}>{label}</li>
            ))}
          </ul>
        </Notice>
      ) : null}
      {uncertain.length ? (
        <Notice tone="warn" title={`Answered "I do not know" (${uncertain.length})`}>
          <ul className="list-disc space-y-0.5 pl-5">
            {uncertain.map((label) => (
              <li key={label}>{label}</li>
            ))}
          </ul>
        </Notice>
      ) : null}
      {notApplicable.length ? (
        <Notice tone="neutral" title={`Marked not applicable (${notApplicable.length})`}>
          <ul className="list-disc space-y-0.5 pl-5">
            {notApplicable.map((item) => (
              <li key={item.label}>
                {item.label}
                <span className="text-muted-foreground">
                  {item.reason ? `. Reason: ${item.reason}` : ". No reason given."}
                </span>
              </li>
            ))}
          </ul>
        </Notice>
      ) : null}
    </div>
  );
}
