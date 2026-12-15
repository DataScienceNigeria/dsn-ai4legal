"use client";

import Link from "next/link";
import * as React from "react";

import {
  Button,
  Card,
  CardBody,
  CardHeader,
  KeyValue,
  Mono,
  Pill,
} from "@/components/ui";
import { download, view } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import type { AnswerSection, ProposedRoute, RequestDetail } from "@/lib/types";
import {
  cn,
  formatDate,
  formatDateTime,
  formatMoney,
  titleCase,
} from "@/lib/utils";

const DECLARED: [keyof RequestDetail, string][] = [
  ["personal_data", "Personal data"],
  ["special_category_data", "Special-category data"],
  ["third_party_confidential", "Third-party confidential"],
  ["leaves_nigeria", "Leaves Nigeria"],
];

/*
  Label beside value, not above it. A stack of headings with one short answer
  under each reads as a form someone is still filling in; a list of statements
  reads as the request.
*/
function Detail({
  label,
  stacked = false,
  children,
}: Readonly<{ label: string; stacked?: boolean; children: React.ReactNode }>) {
  return (
    <div
      className={
        stacked
          ? "grid gap-y-1"
          : "grid gap-x-3 gap-y-0.5 sm:grid-cols-[minmax(0,10rem)_minmax(0,1fr)]"
      }
    >
      <dt className="text-sm text-muted-foreground">{label}</dt>
      <dd className="min-w-0 text-sm">{children}</dd>
    </div>
  );
}

/*
  The paper the requester sent is often the whole point of the request, so it
  is readable from here rather than only listable. The fetch has to carry the
  token, so it cannot be a plain link: the file is pulled as a blob and opened
  in its own tab, and Save is offered beside it for a type the browser will not
  render.
*/
function Attachments({ request }: Readonly<{ request: RequestDetail }>) {
  const [failed, setFailed] = React.useState<string | null>(null);

  const open = useAction(async (id: string) => {
    setFailed(null);
    try {
      await view(`/requests/${request.id}/attachments/${id}`);
    } catch (exception) {
      setFailed(
        exception instanceof Error
          ? exception.message
          : "That file could not be opened.",
      );
    }
  });

  const save = useAction(async (id: string, filename: string) => {
    await download(`/requests/${request.id}/attachments/${id}`, filename);
  });

  if (!request.attachments.length) {
    return <span className="text-muted-foreground">Nothing was attached.</span>;
  }

  return (
    <>
      <ul className="space-y-1.5">
        {request.attachments.map((file) => (
          <li key={file.id} className="flex flex-wrap items-center gap-2">
            <Pill tone={file.scan_status === "clean" ? "good" : "warn"}>
              {titleCase(file.scan_status)}
            </Pill>
            {file.replaced_at ? <Pill tone="neutral">Replaced</Pill> : null}
            <button
              type="button"
              onClick={() => void open.run(file.id)}
              className="min-w-0 flex-1 truncate text-left text-brand underline underline-offset-2 hover:text-foreground"
            >
              {file.filename}
            </button>
            <span className="shrink-0 text-xs text-muted-foreground">
              {Math.max(1, Math.round(file.size_bytes / 1024))} KB
            </span>
            <Button
              size="sm"
              variant="ghost"
              disabled={save.busy}
              loading={save.busy}
              onClick={() => void save.run(file.id, file.filename)}
            >
              Save
            </Button>
          </li>
        ))}
      </ul>
      {(failed ?? save.error) ? (
        <p className="mt-1.5 text-xs text-destructive">
          {failed ?? save.error?.message}
        </p>
      ) : null}
    </>
  );
}

function normalise(value: string | number | null): string {
  return String(value ?? "")
    .trim()
    .toLowerCase();
}

/*
  An answer that repeats something already on the page is dropped. The intake
  form writes the counterparty, the needed-by date, the value and the purpose
  into their own columns as well as into the answers, so rendering the answers
  verbatim showed each of them twice and invited the reader to check whether
  the two copies agreed.
*/
function extraAnswers(request: RequestDetail) {
  const shown = new Set(
    [
      request.purpose,
      request.proposed_counterparty,
      request.required_date,
      request.value_amount,
      request.subject,
    ]
      .map(normalise)
      .filter(Boolean),
  );
  return request.answers.filter(
    (answer) => !shown.has(normalise(answer.value)),
  );
}

/*
  The same request, read on two screens that already say different things about
  it. In triage nothing else on the page carries the facts, so the left column
  states them. On a matter the record card and the header have already said the
  organisation, the counterparty, the value and the title, and repeating them
  would make the reader check whether the two copies agree. `facts` is what
  that difference amounts to.

  Two columns, not one. The facts are short lines and the prose is long ones,
  and a single column made the short lines run the width of the display with
  the label and the value at opposite ends of it.
*/
const ABOUT = "about";

function NumberedSection({
  section,
  position,
}: Readonly<{ section: AnswerSection; position: number }>) {
  return (
    <section className="mb-6 break-inside-avoid space-y-2.5 last:mb-0">
      <h3 className="text-sm font-semibold">
        {section.number ?? position}. {section.title}
      </h3>
      <dl className="space-y-2.5">
        {section.answers.map((answer, answerIndex) => (
          <div
            key={answer.name}
            className="grid grid-cols-[2rem_minmax(0,1fr)] gap-x-1 gap-y-0.5 sm:grid-cols-[2rem_minmax(0,3fr)_minmax(0,2fr)] sm:gap-x-4"
          >
            <span className="text-sm tabular-nums text-muted-foreground">
              {answer.number ?? `${position}.${answerIndex + 1}`}
            </span>
            <dt className="text-sm text-muted-foreground">{answer.label}</dt>
            <dd
              className={cn(
                "col-start-2 min-w-0 whitespace-pre-wrap break-words text-sm sm:col-start-3",
                answer.name === "urgency_reason" && "text-destructive",
              )}
            >
              {answer.value}
            </dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function AnswerColumns({ sections }: Readonly<{ sections: AnswerSection[] }>) {
  return (
    <div className="gap-x-10 lg:columns-2">
      {sections.map((section, index) => (
        <NumberedSection
          key={section.key}
          section={section}
          position={index + 1}
        />
      ))}
    </div>
  );
}

function Route({ route }: Readonly<{ route: ProposedRoute }>) {
  return (
    <Detail label="Proposed route" stacked>
      <div className="space-y-1">
        <div className="font-medium">
          {route.template ??
            (route.template_candidates.length
              ? route.template_candidates.join(" or ")
              : route.agreement_label)}
        </div>
        <ul className="list-disc space-y-0.5 pl-5 text-muted-foreground">
          {route.reasons.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
          {route.also_consider.map((item) => (
            <li key={item.agreement_type}>Also consider: {item.label}</li>
          ))}
        </ul>
      </div>
    </Detail>
  );
}

function Fact({
  label,
  wide = false,
  children,
}: Readonly<{ label: string; wide?: boolean; children: React.ReactNode }>) {
  return (
    <div className={cn("min-w-0", wide && "sm:col-span-2")}>
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="mt-0.5 break-words text-sm">{children}</dd>
    </div>
  );
}

function GuidedBanner({
  request,
  flags,
}: Readonly<{
  request: RequestDetail;
  flags: [keyof RequestDetail, string][];
}>) {
  return (
    <CardBody className="space-y-5">
      <h3 className="text-sm font-semibold">About the request</h3>
      {request.raised_from_reference && request.raised_from_id ? (
        <p className="text-sm">
          Raised again from{" "}
          <Link
            href={`/workspace/triage/${request.raised_from_id}`}
            className="text-brand underline underline-offset-2 hover:text-foreground"
          >
            {request.raised_from_reference}
          </Link>
        </p>
      ) : null}
      <dl className="grid gap-x-6 gap-y-4 sm:grid-cols-2 lg:grid-cols-4">
        <Fact label="Requester">{request.requester_name ?? "Unknown"}</Fact>
        <Fact label="Department">
          {request.requester_department ?? "Not stated"}
        </Fact>
        <Fact label="Email">{request.requester_email ?? "Unknown"}</Fact>
        <Fact label="Organisation">{request.entity}</Fact>
        <Fact label="Raised">{formatDateTime(request.submitted_at)}</Fact>
        <Fact label="Legal to complete by">
          {request.required_date
            ? formatDate(request.required_date)
            : "Not stated"}
        </Fact>
        <Fact label="Counterparty deadline">
          {request.counterparty_deadline
            ? formatDate(request.counterparty_deadline)
            : "None given"}
        </Fact>
        <Fact label="Urgent">
          {request.urgent ? (
            <span className="whitespace-pre-wrap text-destructive">
              Yes: {request.urgency_reason}
            </span>
          ) : (
            "No"
          )}
        </Fact>
        <Fact label="Counterparty">
          {request.proposed_counterparty ?? "None named"}
        </Fact>
        <Fact label="Value">
          {request.value_amount === null
            ? "Not stated"
            : formatMoney(request.value_amount, request.value_currency)}
        </Fact>
      </dl>

      <div className="grid gap-x-8 gap-y-4 border-t pt-5 lg:grid-cols-2">
        <dl className="space-y-4">
          <Fact label="Purpose, in their words">
            <span className="whitespace-pre-wrap leading-relaxed">
              {request.purpose ?? "Not stated"}
            </span>
          </Fact>
          <Fact label="Declared data">
            {flags.length ? (
              <span className="flex flex-wrap gap-1.5">
                {flags.map(([key, label]) => (
                  <Pill key={String(key)} tone="warn">
                    {label}
                  </Pill>
                ))}
              </span>
            ) : (
              <span className="text-muted-foreground">Nothing declared.</span>
            )}
          </Fact>
        </dl>
        <dl className="space-y-4">
          {request.proposed_route ? (
            <Route route={request.proposed_route} />
          ) : null}
          <Fact label="Attachments">
            <Attachments request={request} />
          </Fact>
        </dl>
      </div>
    </CardBody>
  );
}

export function RequestPanel({
  request,
  title,
  subtitle,
  facts = true,
}: Readonly<{
  request: RequestDetail;
  title?: string;
  subtitle?: string;
  facts?: boolean;
}>) {
  const flags = DECLARED.filter(([key]) => request[key]);
  const about = request.sections.find((section) => section.key === ABOUT);
  const rest = facts
    ? request.sections.filter((section) => section.key !== ABOUT)
    : request.sections;
  const value =
    request.value_amount === null
      ? "Not stated"
      : formatMoney(request.value_amount, request.value_currency);
  const factRows: [string, string][] = [
    ["Organisation", request.entity],
    ["Raised", formatDateTime(request.submitted_at)],
    [
      "Needed by",
      request.required_date ? formatDate(request.required_date) : "Not stated",
    ],
    ["Counterparty", request.proposed_counterparty ?? "None named"],
    ["Value", value],
    ["Requester", request.requester_name ?? "Unknown"],
    ["Department", request.requester_department ?? "Not stated"],
    ["Email", request.requester_email ?? "Unknown"],
  ];

  const supplied = (
    <dl className="space-y-2.5">
      {request.purpose ? (
        <Detail label="Purpose, in their words" stacked>
          <span className="whitespace-pre-wrap leading-relaxed">
            {request.purpose}
          </span>
        </Detail>
      ) : null}

      {!about && request.urgent ? (
        <Detail label="Urgent">
          <span className="whitespace-pre-wrap text-destructive">
            {request.urgency_reason ?? "Marked urgent"}
          </span>
        </Detail>
      ) : null}

      {!about && request.counterparty_deadline ? (
        <Detail label="Counterparty deadline">
          {formatDate(request.counterparty_deadline)}
        </Detail>
      ) : null}

      {request.proposed_route ? <Route route={request.proposed_route} /> : null}

      {extraAnswers(request).map((answer) => (
        <Detail key={answer.name} label={answer.label}>
          <span className="whitespace-pre-wrap">{answer.value}</span>
        </Detail>
      ))}

      <Detail label="Declared data">
        {flags.length ? (
          <span className="flex flex-wrap gap-1.5">
            {flags.map(([key, label]) => (
              <Pill key={String(key)} tone="warn">
                {label}
              </Pill>
            ))}
          </span>
        ) : (
          <span className="text-muted-foreground">
            Nothing declared. The requester answered no to all four questions.
          </span>
        )}
      </Detail>

      <Detail label="Attachments">
        <Attachments request={request} />
      </Detail>
    </dl>
  );

  const guided = rest.length ? (
    <CardBody className="space-y-5 border-t">
      <AnswerColumns sections={rest} />
      {request.original_sections.length ? (
        <details className="rounded-md border p-3">
          <summary className="cursor-pointer text-sm font-medium">
            Answers as first submitted
          </summary>
          <div className="mt-3">
            <AnswerColumns sections={request.original_sections} />
          </div>
        </details>
      ) : null}
    </CardBody>
  ) : null;

  return (
    <Card>
      <CardHeader
        title={title ?? request.subject}
        subtitle={
          subtitle ??
          `${request.request_type}, raised by ${request.requester_name ?? "an unknown account"}`
        }
        actions={<Mono>{request.reference}</Mono>}
      />
      {facts && about ? (
        <GuidedBanner request={request} flags={flags} />
      ) : facts ? (
        <CardBody className="grid gap-x-8 gap-y-5 lg:grid-cols-2">
          <KeyValue rows={factRows} />
          <div className="lg:border-l lg:pl-8">{supplied}</div>
        </CardBody>
      ) : (
        <CardBody className="space-y-5">
          <KeyValue
            rows={[
              ["Raised", formatDateTime(request.submitted_at)],
              ["By", request.requester_name ?? "Unknown"],
              ["Department", request.requester_department ?? "Not stated"],
              ["Email", request.requester_email ?? "Unknown"],
              [
                "They asked for it by",
                request.required_date
                  ? formatDate(request.required_date)
                  : "No date given",
              ],
            ]}
          />
          <div className="border-t pt-5">{supplied}</div>
        </CardBody>
      )}
      {guided}
    </Card>
  );
}
