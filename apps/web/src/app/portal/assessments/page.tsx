"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import * as React from "react";

import {
  Button,
  Card,
  CardBody,
  CardHeader,
  Empty,
  Field,
  Input,
  Modal,
  Mono,
  Notice,
  PageTitle,
  Pill,
  Refusal,
  Spinner,
  Pagination,
} from "@/components/ui";
import { filterBySearch, ListSearch } from "@/components/app/list-search";
import { api, postForm } from "@/lib/api";
import { useAction, useApi } from "@/lib/hooks";
import type { Assessment, DpiaImport } from "@/lib/types";
import { formatDate } from "@/lib/utils";

const PAGE_SIZE = 20;

const DECISION_TONE: Record<string, "good" | "warn" | "bad"> = {
  go_ahead: "good",
  modify: "warn",
  stop: "bad",
};

const DECISION_LABEL: Record<string, string> = {
  go_ahead: "Go ahead",
  modify: "Modify first",
  stop: "Stopped",
};

function state(assessment: Assessment): {
  label: string;
  tone: "neutral" | "info" | "good" | "warn" | "bad";
} {
  if (assessment.final_decision) {
    return {
      label:
        DECISION_LABEL[assessment.final_decision] ?? assessment.final_decision,
      tone: DECISION_TONE[assessment.final_decision] ?? "neutral",
    };
  }
  if (assessment.submitted_at) return { label: "With legal", tone: "info" };
  return { label: "Draft", tone: "neutral" };
}

/*
  A department lead's data protection assessments.

  Theirs and nobody else's. A team lead is not legal, and a list of every
  product in the organisation under assessment is not theirs to read; the API
  scopes it to what they raised.
*/
/*
  A DPIA that was already written on the Word template.

  Several projects filled the manual template before the platform existed, and
  asking their leads to answer fifty-nine questions a second time is how a form
  gets abandoned.

  Two steps on purpose. The document is read and the result shown, and only then
  is the assessment created. An import that silently produced a half-filled
  record is one somebody would submit without reading it, and the whole value of
  the import is that it saves typing rather than saving attention.
*/
function ImportTemplate() {
  const router = useRouter();
  const [open, setOpen] = React.useState(false);
  const [name, setName] = React.useState("");
  const [found, setFound] = React.useState<DpiaImport | null>(null);
  const input = React.useRef<HTMLInputElement>(null);

  const read = useAction(async (file: File) => {
    const form = new FormData();
    form.append("file", file);
    const result = await postForm<DpiaImport>(
      "/assessments/dpia/read-template",
      form,
    );
    setFound(result);
    if (!name.trim()) {
      const guess = String(result.answers.project_name ?? "").trim();
      setName(guess || file.name.replace(/\.docx$/i, ""));
    }
  });

  const create = useAction(async () => {
    if (!found) return;
    const created = await api<Assessment>("/assessments/dpia/import", {
      method: "POST",
      body: {
        project_name: name.trim(),
        answers: found.answers,
        imported_fields: found.imported_fields,
        imported_from: found.filename,
      },
    });
    router.push(`/portal/assessments/${created.id}`);
  });

  function reset() {
    setOpen(false);
    setFound(null);
    setName("");
  }

  return (
    <>
      <Button onClick={() => setOpen(true)}>Upload an assessment</Button>
      <Modal
        open={open}
        title="Upload a DPIA you have already written"
        subtitle="The Word template, filled in. What it holds is read into the form so you do not type it twice."
        width="lg"
        onClose={reset}
        footer={
          <>
            <Button onClick={reset}>Cancel</Button>
            {found ? (
              <Button
                variant="primary"
                disabled={name.trim().length < 3 || create.busy}
                onClick={() => void create.run()}
              >
                Open it with these answers
              </Button>
            ) : null}
          </>
        }
      >
        {read.error ? (
          <Refusal
            title="That document was not read"
            reason={read.error.message}
            reasons={read.error.reasons}
          />
        ) : null}
        {create.error ? (
          <Refusal title="That was not created" reason={create.error.message} />
        ) : null}

        {found === null ? (
          <>
            <Notice tone="info" title="What gets read, and what does not">
              Written answers are lifted out and put under the question they
              belong to. Anything the reader cannot identify with confidence is
              left blank for you, and questions that ask you to pick from a list
              are always left blank: the template writes its options out in
              full, so a choice cannot be read from it without guessing.
            </Notice>
            <input
              ref={input}
              type="file"
              accept=".docx"
              className="hidden"
              onChange={(event) => {
                const file = event.target.files?.[0];
                if (file) void read.run(file);
              }}
            />
            <Button
              variant="primary"
              disabled={read.busy}
              loading={read.busy}
              onClick={() => input.current?.click()}
            >
              {read.busy ? "Reading the document" : "Choose a .docx"}
            </Button>
          </>
        ) : (
          <>
            <Notice
              tone={found.found > found.total / 3 ? "good" : "warn"}
              title={`${found.found} of ${found.total} answers were read`}
            >
              {found.note}
            </Notice>

            <Field label="Project or product name" required>
              <Input
                value={name}
                onChange={(event) => setName(event.target.value)}
              />
            </Field>

            {found.missing.length > 0 ? (
              <div>
                <div className="mb-1 text-sm font-medium">
                  {`${found.missing.length} still to answer`}
                </div>
                <ul className="ml-5 max-h-40 list-disc space-y-0.5 overflow-y-auto text-xs leading-relaxed text-muted-foreground">
                  {found.missing.map((label) => (
                    <li key={label}>{label}</li>
                  ))}
                </ul>
              </div>
            ) : null}

            {found.unmatched.length > 0 ? (
              <div>
                <div className="mb-1 text-sm font-medium">
                  Text the reader could not place
                </div>
                <p className="mb-1 text-xs text-muted-foreground">
                  Nothing in your document is thrown away silently. These
                  passages did not sit under a question the form asks, so they
                  are shown rather than imported.
                </p>
                <ul className="ml-5 max-h-32 list-disc space-y-1 overflow-y-auto text-xs leading-relaxed text-muted-foreground">
                  {found.unmatched.map((text) => (
                    <li key={text}>{text.slice(0, 180)}</li>
                  ))}
                </ul>
              </div>
            ) : null}
          </>
        )}
      </Modal>
    </>
  );
}

export default function PortalAssessments() {
  const router = useRouter();
  const mine = useApi<Assessment[]>("/assessments/mine");
  const [opening, setOpening] = React.useState(false);
  const [name, setName] = React.useState("");

  const start = useAction(async () => {
    const created = await api<Assessment>("/assessments/dpia", {
      method: "POST",
      body: { project_name: name.trim() },
    });
    router.push(`/portal/assessments/${created.id}`);
  });

  const all = mine.data ?? [];
  const [term, setTerm] = React.useState("");
  const [page, setPage] = React.useState(1);
  const listTop = React.useRef<HTMLDivElement>(null);
  const filtered = filterBySearch(all, term, (assessment) => [
    assessment.title,
    assessment.reference,
    state(assessment).label,
  ]);
  const rows = filtered.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);

  return (
    <div className="space-y-6">
      <PageTitle
        title="Data protection assessments"
        subtitle="Start an assessment before a project collects, uses, shares or stores personal data."
        actions={
          <div className="flex flex-wrap gap-2">
            <ImportTemplate />
            <Button variant="primary" onClick={() => setOpening(true)}>
              Start an assessment
            </Button>
          </div>
        }
      />

      {mine.loading ? (
        <Spinner />
      ) : all.length === 0 ? (
        <Empty
          title="You have not started an assessment."
          detail="Start one before development begins if the project will collect or process personal data."
        />
      ) : (
        <div ref={listTop} className="scroll-mt-24 space-y-3">
          <ListSearch
            value={term}
            onChange={(value) => {
              setTerm(value);
              setPage(1);
            }}
            label="Search my assessments"
            placeholder="Search by project, reference or status"
          />
          {term.trim() ? (
            <p className="text-sm text-muted-foreground" aria-live="polite">
              {filtered.length === 0
                ? `No assessment matches "${term.trim()}".`
                : `${filtered.length} ${filtered.length === 1 ? "assessment matches" : "assessments match"}.`}
            </p>
          ) : null}
          {rows.map((assessment) => {
            const shown = state(assessment);
            return (
              <Card key={assessment.id}>
                <CardBody className="flex flex-wrap items-center gap-x-4 gap-y-2">
                  <div className="min-w-0 flex-1">
                    <Link
                      href={`/portal/assessments/${assessment.id}`}
                      className="block truncate font-medium no-underline hover:underline"
                    >
                      {assessment.title}
                    </Link>
                    <div className="mt-0.5 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                      <Mono>{assessment.reference}</Mono>
                      {assessment.submitted_at ? (
                        <span>
                          Submitted {formatDate(assessment.submitted_at)}
                        </span>
                      ) : (
                        <span>Not yet submitted</span>
                      )}
                      {assessment.review_date ? (
                        <span>
                          Review due {formatDate(assessment.review_date)}
                        </span>
                      ) : null}
                    </div>
                  </div>
                  <Pill tone={shown.tone}>{shown.label}</Pill>
                  <Link
                    href={`/portal/assessments/${assessment.id}`}
                    className="no-underline"
                  >
                    <Button size="sm">
                      {assessment.submitted_at ? "Read it" : "Continue"}
                    </Button>
                  </Link>
                </CardBody>
              </Card>
            );
          })}
          <Pagination
            page={page}
            pageSize={PAGE_SIZE}
            total={filtered.length}
            noun="assessments"
            onPage={(next) => {
              setPage(next);
              listTop.current?.scrollIntoView({ block: "start" });
            }}
          />
        </div>
      )}

      <Card>
        <CardHeader
          title="When an assessment is needed"
          subtitle="Start an assessment before development begins if any of the following applies."
        />
        <CardBody>
          <ul className="ml-5 list-disc space-y-1.5 text-sm leading-relaxed marker:text-muted-foreground">
            <li>
              It collects personal data from people, or receives it from
              somewhere that did.
            </li>
            <li>
              It profiles people, scores them, or makes a decision about them
              automatically.
            </li>
            <li>
              It handles health, biometric, financial or other sensitive data.
            </li>
            <li>It monitors behaviour or location systematically.</li>
            <li>
              It sends personal data outside Nigeria, including to a cloud
              region abroad.
            </li>
            <li>
              The people whose data it uses are children, patients, or otherwise
              vulnerable.
            </li>
          </ul>
        </CardBody>
      </Card>

      <Modal
        open={opening}
        title="Start a data protection assessment"
        subtitle="Name the thing being built. Everything else can be filled in over time, and is saved as you type."
        onClose={() => setOpening(false)}
        footer={
          <>
            <Button onClick={() => setOpening(false)}>Cancel</Button>
            <Button
              variant="primary"
              disabled={name.trim().length < 3 || start.busy}
              onClick={() => void start.run()}
            >
              Start it
            </Button>
          </>
        }
      >
        {start.error ? (
          <Refusal
            title="That could not be started"
            reason={start.error.message}
          />
        ) : null}
        <Field label="Project or product name" required>
          <Input
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="EqualyzAI Voice Agents"
          />
        </Field>
        <Notice tone="info" title="It does not have to be finished today">
          Thirteen sections, and several need somebody else on your team to
          answer. Everything is saved as you write it, and nothing reaches the
          legal team until you submit.
        </Notice>
      </Modal>
    </div>
  );
}
