"use client";

import Link from "next/link";
import * as React from "react";

import { DrivePaperField } from "@/components/app/drive-paper";
import { RecordClassDialog } from "@/components/app/record-class-action";
import { useRoles, useSession } from "@/components/app/session";
import { ReviewPlaybookSelect, useReviewPlaybooks } from "@/components/app/workbook-import";
import { StepUpGate } from "@/components/app/step-up";
import {
  BlockList,
  GenerationReview,
  generationReasons,
  useReviewGate,
  type GenerationState,
} from "@/components/app/document-review";
import {
  Actions,
  Button,
  Confirm,
  Field,
  Input,
  MenuItem,
  Modal,
  More,
  Notice,
  Refusal,
  Select,
  Spinner,
  WorkingModal,
  Textarea,
} from "@/components/ui";
import { api, postForm, query, upload } from "@/lib/api";
import { useAction, useApi } from "@/lib/hooks";
import type {
  AttachmentBrief,
  ConsultantReview,
  CounterpartyRow,
  DocumentRecord,
  Finding,
  Matter,
  Template,
  UserRow,
} from "@/lib/types";
import { titleCase } from "@/lib/utils";

const TIERS = ["tier_1", "tier_2", "tier_3", "tier_4"];
const MAX_REVIEW_DAYS = 180;
const MAX_SIGNERS = 20;

export function localDay(offsetDays = 0): string {
  const day = new Date();
  day.setDate(day.getDate() + offsetDays);
  const month = String(day.getMonth() + 1).padStart(2, "0");
  const date = String(day.getDate()).padStart(2, "0");
  return `${day.getFullYear()}-${month}-${date}`;
}

function reasonProblem(reason: string): string | null {
  const length = reason.trim().length;
  if (length < 10) return "Give a reason of at least 10 characters.";
  if (length > 500) return "Keep the reason to 500 characters.";
  return null;
}

function reviewDueProblem(due: string): string | null {
  if (!due) return "Choose the date you want it back by.";
  if (due < localDay()) return "Choose today or a later date.";
  if (due > localDay(MAX_REVIEW_DAYS)) return `Choose a date within ${MAX_REVIEW_DAYS} days.`;
  return null;
}

function focusFirst(container: HTMLElement | null, keys: string[]) {
  for (const key of keys) {
    const target = container?.querySelector<HTMLElement>(`[data-field="${key}"]`);
    if (target) {
      target.focus();
      return;
    }
  }
}

export const NOT_ASSIGNED_NOTICE =
  "Only the lawyer assigned to this matter or the Head of Legal can change it. You can read everything here. Ask the Head of Legal to assign it to you.";

/*
  Mirrors the API's assignment rule. A Legal Associate changes a matter only
  when it is assigned to them, or when they are the active delegate of the
  lawyer it is assigned to. The Head of Legal changes any matter.
*/
export function useMatterAssignment(matter: Matter | null) {
  const { me } = useSession();
  const { has } = useRoles();
  const bound = has("counsel") && !has("head_of_legal");
  const lawyer = matter?.responsible_lawyer_id ?? null;
  const direct = Boolean(me && lawyer && lawyer === me.id);
  const people = useApi<UserRow[]>(
    bound && !direct && lawyer ? "/users" : null,
    [bound, direct, lawyer],
  );
  const assigned = (people.data ?? []).find((person) => person.id === lawyer);
  const viaDelegate = Boolean(
    me && assigned && assigned.delegation_active && assigned.delegate_id === me.id,
  );
  return {
    canChange: !bound || direct || viaDelegate,
    checking: bound && !direct && Boolean(lawyer) && people.loading,
    lawyerName: assigned?.name ?? null,
  };
}
const LINK_TYPES = ["related", "supersedes", "amends", "parent", "child"];

type Variable = {
  name: string;
  label?: string;
  mandatory?: boolean;
  type?: string;
  source?: string;
};

function useTemplates(entity: string) {
  const templates = useApi<Template[]>("/templates", [entity]);
  return {
    loaded: templates.data !== null,
    approved: (templates.data ?? []).filter(
      (template) => template.current?.status === "approved",
    ),
  };
}

/*
  What the API would refuse, said before anybody presses the button. The API
  still decides; this only stops the dialog offering an act that cannot land.
*/
function generationBlockers(matter: Matter, chosen: Template | undefined): string[] {
  const blockers: string[] = [];
  if (!matter.counterparty) {
    blockers.push("The matter has no counterparty. Link one before generating.");
  }
  if (!chosen?.current) return blockers;
  if (!chosen.entity_applicability.includes(matter.entity)) {
    blockers.push(`${chosen.name} does not apply to ${matter.entity}.`);
  }
  const effective = chosen.current.effective_date;
  if (effective && effective > new Date().toISOString().slice(0, 10)) {
    blockers.push(`${chosen.current.reference} does not take effect until ${effective}.`);
  }
  return blockers;
}

/*
  A template authored here declares its merge fields. One that arrived as a
  Word file does not: it was written for a person to fill in, so its blanks
  read [Company Name] rather than {{company_name}}. The API derives those from
  the body and says which the matter already answers, so the two kinds of
  template ask the same way and only the remainder is put to anyone.
*/
type MergeField = {
  name: string;
  label: string;
  type: string;
  source: string;
  mandatory: boolean;
  omit: string | null;
  value: string | null;
  filled_from: string | null;
};

const EMAIL_FORMAT = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
const AMOUNT_FORMAT = /^\d[\d,]*(\.\d{1,2})?$/;

export function mergeFieldProblems(
  fields: MergeField[],
  facts: Record<string, string>,
): Record<string, string> {
  const errors: Record<string, string> = {};
  for (const field of fields) {
    if (field.type === "signing") continue;
    const typed = (facts[field.name] ?? "").trim();
    const value = typed || (field.value ?? "");
    if (!value) {
      if (field.mandatory) errors[field.name] = `Enter the ${field.label.toLowerCase()}.`;
      continue;
    }
    if (typed.length > 5000) errors[field.name] = "Keep this to 5,000 characters.";
    else if (field.type === "date" && !/^\d{4}-\d{2}-\d{2}$/.test(value))
      errors[field.name] = "Choose a date.";
    else if (field.type === "money" && !AMOUNT_FORMAT.test(value))
      errors[field.name] = "Use digits, for example 1500000 or 1,500,000.00.";
    else if (field.type === "email" && !EMAIL_FORMAT.test(value))
      errors[field.name] = "Enter an email address, for example name@example.com.";
  }
  return errors;
}

function GenerateDialog({
  matter,
  open,
  onClose,
  onDone,
}: Readonly<{ matter: Matter; open: boolean; onClose: () => void; onDone: () => void }>) {
  const { loaded, approved: templates } = useTemplates(matter.entity);
  const [code, setCode] = React.useState("");
  const [name, setName] = React.useState("");
  const [facts, setFacts] = React.useState<Record<string, string>>({});
  const [autoIssue, setAutoIssue] = React.useState(false);

  const chosen = templates.find((template) => template.code === code);
  const variables = (chosen?.current?.variables ?? []) as unknown as Variable[];
  const dictionary = variables.some((variable) => "source" in variable && variable.source);
  const merge = useApi<MergeField[]>(
    open && dictionary && chosen?.current
      ? `/matters/${matter.id}/template-values${query({ template_reference: chosen.current.reference })}`
      : null,
    [open, chosen?.current?.reference],
  );
  const mergeFields = dictionary ? (merge.data ?? []) : [];
  const [fieldErrors, setFieldErrors] = React.useState<Record<string, string>>({});
  const [review, setReview] = React.useState<GenerationState | null>(null);
  const setFact = React.useCallback(
    (key: string, value: string) => setFacts((previous) => ({ ...previous, [key]: value })),
    [],
  );
  const form = React.useRef<HTMLDivElement>(null);

  const generate = useAction(async () => {
    if (!chosen?.current) return;
    const found = mergeFieldProblems(mergeFields, facts);
    setFieldErrors(found);
    const first = mergeFields.find((field) => found[field.name]);
    if (first) {
      form.current
        ?.querySelector<HTMLElement>(`[data-review-field="${first.name}"], [data-field="${first.name}"]`)
        ?.focus();
      return;
    }
    const body = {
      template_reference: chosen.current.reference,
      matter_id: matter.id,
      facts,
      name: name || undefined,
    };
    if (autoIssue) {
      await api(`/matters/${matter.id}/auto-issue`, {
        method: "POST",
        body: { template_reference: body.template_reference, facts, name: body.name },
      });
    } else {
      await api("/documents/generate", { method: "POST", body });
    }
    onDone();
    onClose();
  });

  const tierOne = matter.risk_tier === "tier_1";
  const blockers = generationBlockers(matter, chosen);
  const reviewed = Boolean(chosen?.current);
  const gate = generationReasons(review);
  const waiting = reviewed ? [...gate.hard, ...gate.review] : [];

  return (
    <Modal
      open={open}
      dismissible={!generate.busy}
      title="Generate a document"
      subtitle="The same template, the same facts and the same clause versions always produce the same document."
      onClose={onClose}
      footer={
        <>
          {Object.keys(fieldErrors).length ? (
            <span role="alert" className="mr-auto text-sm text-destructive">
              {Object.keys(fieldErrors).length} field
              {Object.keys(fieldErrors).length > 1 ? "s need" : " needs"} a value or a correction.
            </span>
          ) : null}
          {!Object.keys(fieldErrors).length && chosen?.current && (blockers.length || waiting.length) ? (
            <span className="mr-auto text-sm text-muted-foreground" data-testid="generate-blocked">
              {blockers.length + waiting.length} thing
              {blockers.length + waiting.length > 1 ? "s block" : " blocks"} generation. See the
              lists above the template.
            </span>
          ) : null}
          <Button onClick={onClose}>Cancel</Button>
          <Button
            variant="primary"
            disabled={!chosen?.current || blockers.length > 0 || waiting.length > 0}
            loading={generate.busy}
            onClick={() => void generate.run()}
          >
            {autoIssue ? "Assemble and issue" : "Assemble the document"}
          </Button>
        </>
      }
    >
      <WorkingModal
        open={generate.busy}
        title={autoIssue ? "Assembling and issuing the document" : "Generating the document"}
        steps={[
          { label: "Filling the template with the matter values", after: 0 },
          { label: "Checking placeholders, numbering and structure", after: 2 },
          { label: "Review agent rereading the document against the matter", after: 4 },
          { label: "Saving the new version", after: 17 },
        ]}
      />

      {loaded && templates.length === 0 ? (
        <Notice tone="warn" title="No template can generate yet">
          There is no approved template version. Approve one under Templates, then come back.
        </Notice>
      ) : null}

      <BlockList
        tone="bad"
        title="Hard blocks, fixed only by correcting the record"
        items={[...blockers, ...(reviewed ? gate.hard : [])]}
      />
      {reviewed ? (
        <BlockList
          tone="warn"
          title="Review blocks, fixed or dismissed by Legal with a reason"
          items={gate.review}
        />
      ) : null}

      <Field label="Template" required hint="Only approved versions can generate.">
        <Select value={code} onChange={(event) => setCode(event.target.value)}>
          <option value="">Choose a template</option>
          {templates.map((template) => (
            <option key={template.code} value={template.code}>
              {template.name}, {template.current?.reference}
            </option>
          ))}
        </Select>
      </Field>

      <Field label="Document name" hint="Left blank, the template name and matter number are used.">
        <Input value={name} onChange={(event) => setName(event.target.value)} />
      </Field>

      <div ref={form}>
        {chosen?.current ? (
          <GenerationReview
            matterId={matter.id}
            templateReference={chosen.current.reference}
            facts={facts}
            onEdit={setFact}
            onState={setReview}
          />
        ) : null}
        {Object.keys(fieldErrors).length ? (
          <ul className="mt-2 space-y-0.5 text-xs text-destructive" role="alert">
            {mergeFields
              .filter((field) => fieldErrors[field.name])
              .map((field) => (
                <li key={field.name}>
                  {field.label}: {fieldErrors[field.name]}
                </li>
              ))}
          </ul>
        ) : null}
      </div>

      {tierOne ? (
        <label className="flex items-start gap-2.5 rounded-md border p-3 text-sm">
          <input
            type="checkbox"
            aria-label="Issue without review"
            checked={autoIssue}
            onChange={(event) => setAutoIssue(event.target.checked)}
            className="mt-0.5"
          />
          <span>
            <span className="font-medium">Issue without review</span>
            <span className="mt-0.5 block text-muted-foreground">
              Tier 1 only, and only when every eligibility condition holds. The API checks them
              again and refuses with reasons if any fails. A sample of issued documents is pulled
              for review each month.
            </span>
          </span>
        </label>
      ) : null}

      {generate.error ? (
        <Refusal
          title="That document was not generated"
          reason={generate.error.message}
          reasons={generate.error.reasons}
        />
      ) : null}
    </Modal>
  );
}

function DraftDialog({
  matterId,
  open,
  onClose,
  onDone,
}: Readonly<{ matterId: string; open: boolean; onClose: () => void; onDone: () => void }>) {
  const [brief, setBrief] = React.useState("");

  const draft = useAction(async () => {
    await api(`/ai/draft/${matterId}${query({ brief })}`, { method: "POST" });
    onDone();
    onClose();
    setBrief("");
  });

  return (
    <Modal
      open={open}
      dismissible={!draft.busy}
      title="Ask for a first draft"
      subtitle="The model drafts from approved clauses and the brief below. Anything it invents is marked novel and cannot be issued without a human decision."
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button
            variant="primary"
            disabled={brief.trim().length < 10 || draft.busy}
            onClick={() => void draft.run()}
          >
            Draft it
          </Button>
        </>
      }
    >
      {draft.busy ? <Spinner label="Drafting from the approved clause library" /> : null}

      <Field
        label="Brief"
        required
        hint="What the agreement has to achieve, who the parties are, and anything unusual about it."
      >
        <Textarea
          value={brief}
          onChange={(event) => setBrief(event.target.value)}
          className="min-h-[9rem]"
        />
      </Field>
      {draft.error ? (
        <Refusal
          title="The draft was refused"
          reason={draft.error.message}
          reasons={draft.error.reasons}
        />
      ) : null}
    </Modal>
  );
}

/*
  Their paper has to reach the platform before it can be measured against
  anything, and until now there was no way to put it there. The review runs
  over the clauses in a document, and the only documents that existed were the
  ones we generated ourselves, so "Review counterparty paper" was reviewing our
  own draft against our own playbook.

  Two ways in, because paper arrives two ways. Most of it comes attached to the
  original request, so that path copies it across without asking anyone to
  find the file again; the rest arrives later by email and is uploaded here.
*/
function PaperDialog({
  matterId,
  attachments,
  open,
  onClose,
  onDone,
}: Readonly<{
  matterId: string;
  attachments: AttachmentBrief[];
  open: boolean;
  onClose: () => void;
  onDone: () => void;
}>) {
  const [file, setFile] = React.useState<File | null>(null);

  const send = useAction(async () => {
    if (!file) return;
    await upload(`/matters/${matterId}/paper`, file);
    setFile(null);
    onDone();
    onClose();
  });

  const adopt = useAction(async (attachmentId: string) => {
    await api(`/matters/${matterId}/paper/from-attachment/${attachmentId}`, { method: "POST" });
    onDone();
    onClose();
  });

  const word = attachments.filter((a) => a.filename.toLowerCase().endsWith(".docx"));
  const failed = send.error ?? adopt.error;

  return (
    <Modal
      open={open}
      title="Add the counterparty's paper"
      subtitle="Their draft is held for comparison only. Nothing in it is house position, and it cannot be approved or signed."
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={!file} loading={send.busy} onClick={() => void send.run()}>
            {send.busy ? "Reading" : "Add the paper"}
          </Button>
        </>
      }
    >
      {word.length ? (
        <Field
          label="It came with the request"
          hint="Copied across as it arrived, so you are reading the bytes the requester sent."
        >
          <div className="space-y-1.5">
            {word.map((attachment) => (
              <Button
                key={attachment.id}
                className="w-full justify-start"
                disabled={adopt.busy} loading={adopt.busy}
                onClick={() => void adopt.run(attachment.id)}
              >
                {attachment.filename}
              </Button>
            ))}
          </div>
        </Field>
      ) : null}

      <Field
        label="Or upload it"
        required={word.length === 0}
        hint="Word only. The review reads it clause by clause, so it needs the document rather than a picture of one."
      >
        <Input
          type="file"
          accept=".docx"
          onChange={(event) => setFile(event.target.files?.[0] ?? null)}
        />
      </Field>

      <DrivePaperField
        matterId={matterId}
        onDone={() => {
          onDone();
          onClose();
        }}
      />

      {failed ? (
        <Refusal
          title="That paper was not added"
          reason={failed.message}
          reasons={Object.values(failed.fieldErrors ?? {})}
        />
      ) : null}
    </Modal>
  );
}

/*
  The step that was missing. A document could be generated and a signature
  could be requested, and nothing in between offered to route it for approval,
  which is the act every one of those approvals binds to. It was reachable only
  by knowing the endpoint existed.
*/
function ApprovalDialog({
  matterId,
  documents,
  open,
  onClose,
  onDone,
}: Readonly<{
  matterId: string;
  documents: DocumentRecord[];
  open: boolean;
  onClose: () => void;
  onDone: () => void;
}>) {
  const { has } = useRoles();
  const [documentId, setDocumentId] = React.useState("");
  const gate = useReviewGate(documentId, "route this document for approval");

  const route = useAction(async () => {
    await api(`/matters/${matterId}/approvals`, {
      method: "POST",
      body: { document_id: documentId },
    });
    onDone();
    onClose();
  });

  /*
    Ours only. Counterparty paper is held for comparison and the API refuses
    it, so offering it here would be offering a refusal.
  */
  const ours = documents.filter((document) => document.document_type !== "counterparty");
  const chosen = ours.find((document) => document.id === documentId);

  return (
    <Modal
      open={open}
      title="Route for approval"
      subtitle="The chain is resolved from configuration, not chosen: entity, agreement type, value band and risk tier decide it, and the chain applied is recorded on the matter."
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button
            variant="primary"
            disabled={!documentId || route.busy || gate.blocked || gate.checking}
            onClick={() => void route.run()}
          >
            {route.busy ? "Routing" : route.error ? "Retry" : "Open the chain"}
          </Button>
        </>
      }
    >
      {ours.length === 0 ? (
        <Notice tone="warn" title="Nothing to route yet">
          Generate a document from an approved template first. Approval binds to a document,
          and there is not one on this matter.
        </Notice>
      ) : (
        <Field
          label="Document"
          required
          hint="Approval binds to this exact document."
        >
          <Select value={documentId} onChange={(event) => setDocumentId(event.target.value)}>
            <option value="">Choose the document</option>
            {ours.map((document) => (
              <option key={document.id} value={document.id}>
                {document.name}, v{document.version}
              </option>
            ))}
          </Select>
        </Field>
      )}

      {chosen ? (
        <Notice tone="info" title="What routing does">
          Every approver decides against this exact document.
          {has("head_of_legal", "auditor") ? (
            <>
              {" "}
              <span className="font-mono text-xs">{chosen.content_hash.slice(0, 12)}</span>
            </>
          ) : null}{" "}
          Regenerating or editing the document changes it and invalidates every approval
          already given, so nobody can approve one version and issue another.
          {chosen.drive_url
            ? " This draft is reviewed in Google Drive, so the latest Drive version is pulled, frozen and checked first. If Drive has changed, that becomes a new version and the chain binds to it."
            : ""}
        </Notice>
      ) : null}

      {gate.notice}

      {route.error ? (
        <Refusal
          title="No approval chain was opened"
          reason={route.error.message}
          reasons={route.error.reasons}
        />
      ) : null}
    </Modal>
  );
}

/*
  Running the comparison, as one deliberate act with three states.

  It used to be a picker that closed the moment the request returned, and a
  reader who clicked the page behind it lost the dialog with no way to tell
  whether anything was still happening. Worse, the findings landed on a screen
  nobody had been sent to, so the work looked like it had simply vanished.

  So: choose the paper, watch it run, and be told where the findings went. The
  dialog cannot be clicked away, because losing it mid-run is exactly the thing
  that left the reader guessing.
*/
function ReviewDialog({
  matterId,
  documents,
  open,
  onClose,
  onDone,
}: Readonly<{
  matterId: string;
  documents: DocumentRecord[];
  open: boolean;
  onClose: () => void;
  onDone: () => void;
}>) {
  const [documentId, setDocumentId] = React.useState("");
  const [raised, setRaised] = React.useState<Finding[] | null>(null);
  const paper = documents.filter((document) => document.document_type === "counterparty");
  const chosen = paper.find((document) => document.id === documentId);
  const playbooks = useReviewPlaybooks(open ? matterId : null);

  const review = useAction(async () => {
    const findings = await api<Finding[]>(
      `/ai/review/${matterId}${query({ document_id: documentId, playbook_id: playbooks.playbookId })}`,
      { method: "POST" },
    );
    setRaised(findings);
    onDone();
  });

  function finish() {
    setRaised(null);
    setDocumentId("");
    onClose();
  }

  const critical = (raised ?? []).filter((finding) => finding.severity === "critical").length;

  if (raised) {
    return (
      <Modal
        open={open}
        dismissible={false}
        title={
          raised.length
            ? `${raised.length} ${raised.length === 1 ? "finding" : "findings"} raised`
            : "Nothing differs from the playbook"
        }
        subtitle={
          raised.length
            ? "Each carries the authority needed to concede it. Nothing is conceded until a named person accepts it."
            : "Their paper matches the house position on every point the playbook covers."
        }
        onClose={finish}
        footer={
          <>
            <Button onClick={finish}>Stay on the matter</Button>
            {raised.length ? (
              <Link href="/workspace/review" className="no-underline" onClick={finish}>
                <Button variant="primary">Go to Review</Button>
              </Link>
            ) : null}
          </>
        }
      >
        <Notice tone={critical ? "bad" : raised.length ? "warn" : "good"} title="What happens next">
          {raised.length ? (
            <>
              {critical ? `${critical} critical. ` : ""}They are on the{" "}
              <strong>Review</strong> screen, under {chosen?.name ?? "this paper"}, with their
              text beside our house position and a suggested response to send back.
            </>
          ) : (
            "There is nothing to work through. The matter can go on to approval."
          )}
        </Notice>
      </Modal>
    );
  }

  return (
    <Modal
      open={open}
      dismissible={!review.busy}
      title="Review counterparty paper"
      subtitle="Each finding is measured against the house position and its pre-approved fallbacks, and carries the authority needed to concede it."
      onClose={onClose}
      footer={
        review.busy ? (
          <span className="text-xs text-muted-foreground">
            This takes a moment. Leaving now would lose it.
          </span>
        ) : (
          <>
            <Button onClick={onClose}>Cancel</Button>
            <Button
              variant="primary"
              disabled={!documentId || Boolean(playbooks.missing)}
              onClick={() => void review.run()}
            >
              Run the review
            </Button>
          </>
        )
      }
    >
      {review.busy ? (
        <div className="space-y-3">
          <Spinner label={`Reading ${chosen?.name ?? "their paper"} against the playbook`} />
          <p className="text-sm leading-relaxed text-muted-foreground">
            Every clause is compared to the house position, and clauses the playbook requires but
            their draft leaves out are reported too. Nothing is conceded here: each difference
            becomes a finding for a named person to decide.
          </p>
        </div>
      ) : paper.length === 0 ? (
        <Notice tone="warn" title="No counterparty paper is on this matter">
          The comparison runs over their draft. Add it first, from the request it came with
          or by uploading it, and the review has something to measure.
        </Notice>
      ) : (
        <Field
          label="Their paper"
          required
          hint="Only counterparty documents are listed. Reviewing our own draft against our own playbook would measure the template against itself."
        >
          <Select value={documentId} onChange={(event) => setDocumentId(event.target.value)}>
            <option value="">Choose the counterparty paper</option>
            {paper.map((document) => (
              <option key={document.id} value={document.id}>
                {document.name}, v{document.version}
              </option>
            ))}
          </Select>
        </Field>
      )}
      {!review.busy && paper.length ? <ReviewPlaybookSelect state={playbooks} /> : null}
      {review.error ? (
        <Refusal
          title="The review was refused"
          reason={review.error.message}
          reasons={review.error.reasons}
        />
      ) : null}
    </Modal>
  );
}

type Signer = { id: string; name: string; email: string; party: string };

function signerProblems(signers: Signer[]): Record<string, string> {
  const errors: Record<string, string> = {};
  if (signers.length === 0) errors.signers = "Add at least one signer.";
  else if (signers.length > MAX_SIGNERS)
    errors.signers = `A signature request takes at most ${MAX_SIGNERS} signers.`;
  signers.forEach((signer, index) => {
    const key = `signers.${index}`;
    const name = signer.name.trim();
    const email = signer.email.trim();
    if (name.length < 2 || name.length > 200) errors[`${key}.name`] = "Give the signer's full name.";
    if (!EMAIL_FORMAT.test(email) || email.length > 320)
      errors[`${key}.email`] = "Give a valid email address.";
    if (signer.party !== "us" && signer.party !== "counterparty")
      errors[`${key}.party`] = "Choose us or counterparty.";
  });
  if (!errors.signers && !signers.some((signer) => signer.party === "us"))
    errors.signers = "Add at least one signer for our side.";
  return errors;
}

function SignatureDialog({
  documents,
  open,
  onClose,
  onDone,
}: Readonly<{
  documents: DocumentRecord[];
  open: boolean;
  onClose: () => void;
  onDone: () => void;
}>) {
  const [documentId, setDocumentId] = React.useState("");
  const [signers, setSigners] = React.useState<Signer[]>([
    { id: crypto.randomUUID(), name: "", email: "", party: "us" },
  ]);
  const [errors, setErrors] = React.useState<Record<string, string>>({});
  const gate = useReviewGate(documentId, "send this document for signature");
  const form = React.useRef<HTMLDivElement>(null);

  const send = useAction(async () => {
    await api("/signature/requests", {
      method: "POST",
      body: {
        document_id: documentId,
        signers: signers.map((signer) => ({
          name: signer.name.trim(),
          email: signer.email.trim(),
          party: signer.party,
        })),
      },
    });
    setErrors({});
    onDone();
    onClose();
  });

  const server = send.error?.fieldErrors ?? {};
  const errorFor = (key: string) => errors[key] || server[key] || null;
  const order = [
    "document_id",
    "signers",
    ...signers.flatMap((_, index) => [
      `signers.${index}.name`,
      `signers.${index}.email`,
      `signers.${index}.party`,
    ]),
  ];

  React.useEffect(() => {
    const keys = Object.keys(server);
    if (keys.length) focusFirst(form.current, order.filter((key) => keys.includes(key)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [send.error]);

  const submit = () => {
    const found = signerProblems(signers);
    if (!documentId) found.document_id = "Choose the approved document.";
    setErrors(found);
    const first = order.filter((key) => found[key]);
    if (first.length) {
      focusFirst(form.current, first);
      return;
    }
    void send.run();
  };

  const update = (index: number, key: keyof Signer, value: string) => {
    setErrors((previous) => {
      const next = { ...previous };
      delete next[`signers.${index}.${key}`];
      delete next.signers;
      return next;
    });
    setSigners((previous) =>
      previous.map((signer, position) =>
        position === index ? { ...signer, [key]: value } : signer,
      ),
    );
  };

  const remove = (index: number) => {
    setErrors({});
    setSigners((previous) => previous.filter((_, position) => position !== index));
  };

  const formLevel =
    send.error && !Object.keys(server).length ? send.error : null;

  return (
    <Modal
      open={open}
      title="Request signature"
      subtitle="A signature request is tied to the approved document. If the document changes afterwards, the request is void."
      onClose={onClose}
      footer={
        <div className="flex w-full flex-wrap items-center justify-end gap-2">
          {Object.keys(server).length ? (
            <span className="mr-auto text-sm text-destructive">{send.error?.message}</span>
          ) : null}
          {gate.blocked ? (
            <span className="mr-auto text-xs text-muted-foreground">
              The document review above blocks signature until it is cleared.
            </span>
          ) : null}
          <Button onClick={onClose}>Cancel</Button>
          <Button
            variant="primary"
            loading={send.busy}
            disabled={send.busy || gate.blocked || gate.checking}
            onClick={submit}
          >
            Send for signature
          </Button>
        </div>
      }
    >
      <div ref={form} className="space-y-4">
        <Field label="Document" required error={errorFor("document_id")}>
          <Select
            data-field="document_id"
            value={documentId}
            onChange={(event) => {
              setDocumentId(event.target.value);
              setErrors((previous) => ({ ...previous, document_id: "" }));
            }}
          >
            <option value="">Choose the approved document</option>
            {documents.map((document) => (
              <option key={document.id} value={document.id}>
                {document.name}, v{document.version}
              </option>
            ))}
          </Select>
        </Field>

        <div className="space-y-3">
          {signers.map((signer, index) => (
            <div key={signer.id} className="space-y-1 rounded-md border p-3">
              <div className="grid gap-2 sm:grid-cols-3">
                <Field label={`Signer ${index + 1}`} required error={errorFor(`signers.${index}.name`)}>
                  <Input
                    data-field={`signers.${index}.name`}
                    value={signer.name}
                    maxLength={200}
                    placeholder="Full name"
                    onChange={(event) => update(index, "name", event.target.value)}
                  />
                </Field>
                <Field label="Email" required error={errorFor(`signers.${index}.email`)}>
                  <Input
                    data-field={`signers.${index}.email`}
                    type="email"
                    maxLength={320}
                    value={signer.email}
                    onChange={(event) => update(index, "email", event.target.value)}
                  />
                </Field>
                <Field
                  label="Party"
                  required
                  error={errorFor(`signers.${index}.party`)}
                  hint={
                    signer.party === "us"
                      ? "Our side signs through the Head of Legal, a member of Management, or someone with a signing delegation for this version. Use their platform email."
                      : null
                  }
                >
                  <Select
                    data-field={`signers.${index}.party`}
                    value={signer.party}
                    onChange={(event) => update(index, "party", event.target.value)}
                  >
                    <option value="us">Us</option>
                    <option value="counterparty">Counterparty</option>
                  </Select>
                </Field>
              </div>
              {signers.length > 1 ? (
                <Button size="sm" variant="ghost" onClick={() => remove(index)}>
                  Remove signer {index + 1}
                </Button>
              ) : null}
            </div>
          ))}
          {errorFor("signers") ? (
            <p data-field="signers" tabIndex={-1} className="text-xs text-destructive">
              {errorFor("signers")}
            </p>
          ) : null}
          {signers.length < MAX_SIGNERS ? (
            <Button
              size="sm"
              onClick={() =>
                setSigners((previous) => [
                  ...previous,
                  { id: crypto.randomUUID(), name: "", email: "", party: "counterparty" },
                ])
              }
            >
              Add another signer
            </Button>
          ) : (
            <p className="text-xs text-muted-foreground">
              A signature request takes at most {MAX_SIGNERS} signers.
            </p>
          )}
        </div>

        {gate.notice}

        {formLevel ? (
          <Refusal
            title="That request was refused"
            reason={formLevel.message}
            reasons={formLevel.reasons}
          />
        ) : null}
      </div>
      <StepUpGate action="Issuing a signature request" state={send} />
    </Modal>
  );
}

function checkWetInk({
  documentId,
  signatureDate,
  signatories,
  reason,
  signedFile,
}: {
  documentId: string;
  signatureDate: string;
  signatories: string;
  reason: string;
  signedFile: File | null;
}): Record<string, string> {
  const errors: Record<string, string> = {};
  if (!documentId) errors.approved_document_id = "Choose the approved draft.";
  if (!signedFile) errors.signed_file = "Upload the signed file.";
  else if (!/\.(pdf|docx?)$/i.test(signedFile.name)) {
    errors.signed_file = "The signed file must be a PDF or Word document.";
  }
  const today = new Date().toISOString().slice(0, 10);
  if (!signatureDate) errors.signature_date = "Give the signature date.";
  else if (signatureDate > today) errors.signature_date = "The signature date cannot be in the future.";
  const names = signatories
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
  if (names.length < 1 || names.length > 20) {
    errors.signatories = "Name between 1 and 20 signatories, one per line.";
  } else if (names.some((name) => name.length < 2 || name.length > 200)) {
    errors.signatories = "Each signatory name must be between 2 and 200 characters.";
  }
  const cleanReason = reason.trim();
  if (cleanReason.length < 10 || cleanReason.length > 2000) {
    errors.reason = "Give a reason between 10 and 2000 characters.";
  }
  return errors;
}

function WetInkDialog({
  matterId,
  documents,
  open,
  onClose,
  onDone,
}: Readonly<{
  matterId: string;
  documents: DocumentRecord[];
  open: boolean;
  onClose: () => void;
  onDone: () => void;
}>) {
  const [documentId, setDocumentId] = React.useState("");
  const [signatureDate, setSignatureDate] = React.useState("");
  const [signatories, setSignatories] = React.useState("");
  const [reason, setReason] = React.useState("");
  const [signedFile, setSignedFile] = React.useState<File | null>(null);
  const [clientErrors, setClientErrors] = React.useState<Record<string, string>>({});

  const record = useAction(async () => {
    const errors = checkWetInk({ documentId, signatureDate, signatories, reason, signedFile });
    setClientErrors(errors);
    if (Object.keys(errors).length > 0 || !signedFile) return;
    const body = new FormData();
    body.append("approved_document_id", documentId);
    body.append("signed_file", signedFile);
    body.append("signature_date", signatureDate);
    body.append("signatories", signatories);
    body.append("reason", reason);
    await postForm(`/matters/${matterId}/execute-wet-ink`, body);
    onDone();
    onClose();
  });

  const serverErrors = record.error?.problem.field_errors ?? {};
  const errorFor = (name: string) => clientErrors[name] ?? serverErrors[name];
  const ready = documentId && signatureDate && signatories.trim() && reason.trim() && signedFile;

  return (
    <Modal
      open={open}
      title="Record wet-ink execution"
      subtitle="Signing happened outside the platform. The record says so, permanently, and the copy held here is marked as not authoritative."
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={!ready || record.busy} onClick={() => void record.run()}>
            Record the execution
          </Button>
        </>
      }
    >
      <Field label="Approved draft" required error={errorFor("approved_document_id")}>
        <Select value={documentId} onChange={(event) => setDocumentId(event.target.value)}>
          <option value="">Choose the approved draft</option>
          {documents.map((document) => (
            <option key={document.id} value={document.id}>
              {document.name}, v{document.version}
            </option>
          ))}
        </Select>
      </Field>
      <Field
        label="Signed file"
        required
        hint="The copy signed on paper, as PDF or Word, scanned for unsafe content."
        error={errorFor("signed_file")}
      >
        <Input
          type="file"
          accept=".pdf,.doc,.docx"
          onChange={(event) => setSignedFile(event.target.files?.[0] ?? null)}
        />
      </Field>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Date signed" required error={errorFor("signature_date")}>
          <Input
            type="date"
            value={signatureDate}
            onChange={(event) => setSignatureDate(event.target.value)}
          />
        </Field>
        <Field label="Signatories" required hint="One name per line." error={errorFor("signatories")}>
          <Textarea
            value={signatories}
            rows={3}
            onChange={(event) => setSignatories(event.target.value)}
          />
        </Field>
      </div>
      <Field
        label="Why it was signed outside the platform"
        required
        error={errorFor("reason")}
      >
        <Textarea value={reason} onChange={(event) => setReason(event.target.value)} />
      </Field>
      {record.error ? (
        <Refusal title="That record was refused" reason={record.error.message} reasons={record.error.reasons} />
      ) : null}
      <StepUpGate action="Recording a wet-ink execution" state={record} />
    </Modal>
  );
}

function GovernanceDialog({
  matter,
  open,
  onClose,
  onDone,
}: Readonly<{ matter: Matter; open: boolean; onClose: () => void; onDone: () => void }>) {
  const users = useApi<UserRow[]>(open ? "/users" : null);
  const matters = useApi<{ id: string; number: string; title: string }[]>(open ? "/matters" : null);

  const [tier, setTier] = React.useState(matter.risk_tier);
  const [tierReason, setTierReason] = React.useState("");
  const [owner, setOwner] = React.useState(matter.responsible_lawyer_id ?? "");
  const [ownerReason, setOwnerReason] = React.useState("");
  const [linked, setLinked] = React.useState("");
  const [linkType, setLinkType] = React.useState("related");

  const setTierAction = useAction(async () => {
    await api(`/matters/${matter.id}/tier`, {
      method: "POST",
      body: { tier, reason: tierReason },
    });
    onDone();
    setTierReason("");
  });

  const reassign = useAction(async () => {
    await api(`/matters/${matter.id}/reassign`, {
      method: "POST",
      body: { owner_id: owner, reason: ownerReason },
    });
    onDone();
    setOwnerReason("");
  });

  const link = useAction(async () => {
    await api(`/matters/${matter.id}/links`, {
      method: "POST",
      body: { linked_matter_id: linked, link_type: linkType },
    });
    onDone();
    setLinked("");
  });

  const error = setTierAction.error ?? reassign.error ?? link.error;

  return (
    <Modal
      open={open}
      title="Governance"
      subtitle="Tier, ownership and the links between matters. Each change carries a reason and lands on the audit trail."
      onClose={onClose}
    >
      {error ? <Refusal title="That change was refused" reason={error.message} reasons={error.reasons} /> : null}

      <div className="space-y-3 rounded-md border p-4">
        <div className="text-sm font-semibold">Override the tier</div>
        <p className="text-sm text-muted-foreground">
          The tier is derived by rule. Overriding it is allowed, never silent, and only upward
          without the head of legal.
        </p>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Tier">
            <Select value={tier} onChange={(event) => setTier(event.target.value)}>
              {TIERS.map((value) => (
                <option key={value} value={value}>
                  {titleCase(value)}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Reason" required>
            <Input value={tierReason} onChange={(event) => setTierReason(event.target.value)} />
          </Field>
        </div>
        <Button
          disabled={!tierReason.trim() || tier === matter.risk_tier || setTierAction.busy}
          onClick={() => void setTierAction.run()}
        >
          Record the override
        </Button>
      </div>

      <div className="space-y-3 rounded-md border p-4">
        <div className="text-sm font-semibold">Reassign</div>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Responsible lawyer">
            <Select value={owner} onChange={(event) => setOwner(event.target.value)}>
              <option value="">Choose a colleague</option>
              {(users.data ?? []).map((user) => (
                <option key={user.id} value={user.id}>
                  {user.name}, {user.workload} of {user.workload_ceiling}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Reason" required>
            <Input value={ownerReason} onChange={(event) => setOwnerReason(event.target.value)} />
          </Field>
        </div>
        <Button disabled={!owner || !ownerReason.trim() || reassign.busy} onClick={() => void reassign.run()}>
          Reassign the matter
        </Button>
      </div>

      <div className="space-y-3 rounded-md border p-4">
        <div className="text-sm font-semibold">Link a related matter</div>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Matter">
            <Select value={linked} onChange={(event) => setLinked(event.target.value)}>
              <option value="">Choose a matter</option>
              {(matters.data ?? [])
                .filter((row) => row.id !== matter.id)
                .map((row) => (
                  <option key={row.id} value={row.id}>
                    {row.number}, {row.title}
                  </option>
                ))}
            </Select>
          </Field>
          <Field label="Relationship">
            <Select value={linkType} onChange={(event) => setLinkType(event.target.value)}>
              {LINK_TYPES.map((value) => (
                <option key={value} value={value}>
                  {titleCase(value)}
                </option>
              ))}
            </Select>
          </Field>
        </div>
        <Button disabled={!linked || link.busy} onClick={() => void link.run()}>
          Link it
        </Button>
      </div>
    </Modal>
  );
}

/*
  A matter can be opened before anyone knows who the other side is, and until
  it is linked the counterparty record carries none of this matter's history.
  Replacing an existing link asks for a reason, because that is a change of
  fact rather than the filling in of a blank.
*/
export function LinkCounterparty({
  matter,
  onDone,
}: Readonly<{ matter: Matter; onDone: () => void }>) {
  const [open, setOpen] = React.useState(false);
  const [chosen, setChosen] = React.useState("");
  const [reason, setReason] = React.useState("");
  const counterparties = useApi<CounterpartyRow[]>(open ? "/counterparties" : null, [open]);

  const link = useAction(async () => {
    await api(`/matters/${matter.id}/counterparty`, {
      method: "POST",
      body: { counterparty_id: chosen, reason: reason.trim() || null },
    });
    onDone();
    setOpen(false);
    setChosen("");
    setReason("");
  });

  const linked = matter.counterparty !== null;
  const errors = link.error?.fieldErrors ?? {};

  return (
    <>
      <Button size="sm" variant={linked ? "ghost" : "primary"} onClick={() => setOpen(true)}>
        {linked ? "Change" : "Link a counterparty"}
      </Button>
      <Modal
        open={open}
        title={linked ? "Change the counterparty" : "Link a counterparty"}
        subtitle="The counterparty record carries the history, the risk assessment and the positions previously agreed. Until this matter is linked, none of that reaches it."
        width="sm"
        onClose={() => setOpen(false)}
        footer={
          <>
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button
              variant="primary"
              disabled={!chosen || link.busy || (linked && !reason.trim())}
              onClick={() => void link.run()}
            >
              {link.busy ? "Linking" : "Link it"}
            </Button>
          </>
        }
      >
        {link.error ? (
          <Refusal
            title="That link was refused"
            reason={link.error.message}
            reasons={Object.values(errors)}
          />
        ) : null}

        <Field
          label="Counterparty"
          required
          hint="A counterparty is one identity across both organisations. What is separated is the matter, not the company it is with."
          error={errors.counterparty_id}
        >
          <Select value={chosen} onChange={(event) => setChosen(event.target.value)}>
            <option value="">
              {counterparties.loading ? "Loading" : "Choose a counterparty"}
            </option>
            {(counterparties.data ?? []).map((row) => (
              <option key={row.id} value={row.id}>
                {row.legal_name}, {row.reference}
              </option>
            ))}
          </Select>
        </Field>

        {linked ? (
          <Field label="Why it is changing" required error={errors.reason}>
            <Textarea value={reason} onChange={(event) => setReason(event.target.value)} />
          </Field>
        ) : null}
      </Modal>
    </>
  );
}


/*
  Sending a draft to external counsel, stage 3 of the guide.

  Asking is what grants access. A consultant who has not been asked about a
  matter cannot open it, so there is no separate permission step to forget and
  none to forget to withdraw.

  The brief has a floor for a reason that is not pedantry: "please review" is
  how a consultant bills for reading a whole agreement to answer a question
  about one clause, and it is also how the comments come back about the wrong
  thing.
*/
export function ConsultantDialog({
  matter,
  documents,
  open,
  onClose,
  onDone,
}: Readonly<{
  matter: Matter;
  documents: DocumentRecord[];
  open: boolean;
  onClose: () => void;
  onDone: () => void;
}>) {
  const users = useApi<UserRow[]>(open ? "/users" : null, [open]);
  const [consultant, setConsultant] = React.useState("");
  const [documentId, setDocumentId] = React.useState("");
  const [brief, setBrief] = React.useState("");
  const [due, setDue] = React.useState("");
  const [errors, setErrors] = React.useState<Record<string, string>>({});
  const form = React.useRef<HTMLDivElement>(null);

  const send = useAction(async () => {
    await api(`/matters/${matter.id}/consultant-review`, {
      method: "POST",
      body: {
        consultant_id: consultant,
        document_id: documentId || null,
        brief: brief.trim(),
        due_date: due,
      },
    });
    setBrief("");
    setDue("");
    setErrors({});
    onClose();
    onDone();
  });

  const server = send.error?.fieldErrors ?? {};
  const errorFor = (key: string) => errors[key] || server[key] || null;
  const order = ["consultant_id", "document_id", "brief", "due_date"];

  const submit = () => {
    const found: Record<string, string> = {};
    if (!consultant) found.consultant_id = "Choose the consultant.";
    if (brief.trim().length < 25)
      found.brief = "Write at least 25 characters naming the clause and the question.";
    const dueProblem = reviewDueProblem(due);
    if (dueProblem) found.due_date = dueProblem;
    setErrors(found);
    const first = order.filter((key) => found[key]);
    if (first.length) {
      focusFirst(form.current, first);
      return;
    }
    void send.run();
  };

  const clear = (key: string) =>
    setErrors((previous) => {
      const next = { ...previous };
      delete next[key];
      return next;
    });

  const counsel = (users.data ?? []).filter(
    (person) => person.active && person.roles.includes("consultant"),
  );
  const formLevel = send.error && !Object.keys(server).length ? send.error : null;

  return (
    <Modal
      open={open}
      title="Send this to external counsel"
      subtitle="They read it and comment. Nothing they write changes the document, and they see this matter and nothing else."
      width="lg"
      onClose={onClose}
      footer={
        <div className="flex w-full flex-wrap items-center justify-end gap-2">
          {Object.keys(server).length ? (
            <span className="mr-auto text-sm text-destructive">{send.error?.message}</span>
          ) : null}
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" loading={send.busy} disabled={send.busy} onClick={submit}>
            Send it
          </Button>
        </div>
      }
    >
      <div ref={form} className="space-y-4">
        {counsel.length === 0 && !users.loading ? (
          <Notice tone="warn" title="Nobody holds the consultant role">
            External counsel has to be on the platform before a draft can go to them.
            Administration, People.
          </Notice>
        ) : null}

        <Field label="Which consultant" required error={errorFor("consultant_id")}>
          <Select
            data-field="consultant_id"
            value={consultant}
            onChange={(event) => {
              setConsultant(event.target.value);
              clear("consultant_id");
            }}
          >
            <option value="">Choose</option>
            {counsel.map((person) => (
              <option key={person.id} value={person.id}>
                {person.name}
              </option>
            ))}
          </Select>
        </Field>

        <Field
          label="Which document"
          hint="Optional. Leave it blank to ask about the matter as a whole."
          error={errorFor("document_id")}
        >
          <Select
            data-field="document_id"
            value={documentId}
            onChange={(event) => setDocumentId(event.target.value)}
          >
            <option value="">The matter as a whole</option>
            {documents.map((document) => (
              <option key={document.id} value={document.id}>
                {document.name}
              </option>
            ))}
          </Select>
        </Field>

        <Field
          label="What do you want them to look at"
          required
          error={errorFor("brief")}
          hint="Name the clause and the question, in at least 25 characters. A brief that says only review is one that comes back about something else, at their hourly rate."
        >
          <Textarea
            data-field="brief"
            value={brief}
            onChange={(event) => {
              setBrief(event.target.value);
              clear("brief");
            }}
            className="min-h-[7rem] leading-relaxed"
          />
        </Field>

        <Field
          label="Wanted by"
          required
          error={errorFor("due_date")}
          hint={`From today to ${MAX_REVIEW_DAYS} days ahead. The consultant's access ends at the end of this date, or earlier when you assess their review.`}
        >
          <Input
            data-field="due_date"
            type="date"
            min={localDay()}
            max={localDay(MAX_REVIEW_DAYS)}
            value={due}
            onChange={(event) => {
              setDue(event.target.value);
              clear("due_date");
            }}
          />
        </Field>

        {formLevel ? (
          <Refusal
            title="That was not sent"
            reason={formLevel.message}
            reasons={formLevel.reasons}
          />
        ) : null}
      </div>
    </Modal>
  );
}

/*
  More time for external counsel. Their access to the matter runs to the end
  of the due date and stops when the review is assessed, so extending the date
  is the only way to keep it open.
*/
export function ExtendConsultantReview({
  review,
  onDone,
}: Readonly<{ review: ConsultantReview; onDone: () => void }>) {
  const [open, setOpen] = React.useState(false);
  const [due, setDue] = React.useState(review.due_date ?? "");
  const [reason, setReason] = React.useState("");
  const [errors, setErrors] = React.useState<Record<string, string>>({});
  const form = React.useRef<HTMLDivElement>(null);

  const extend = useAction(async () => {
    await api(`/consultant-reviews/${review.id}/extend`, {
      method: "POST",
      body: { due_date: due, reason: reason.trim() },
    });
    setOpen(false);
    setReason("");
    setErrors({});
    onDone();
  });

  const server = extend.error?.fieldErrors ?? {};
  const errorFor = (key: string) => errors[key] || server[key] || null;

  const submit = () => {
    const found: Record<string, string> = {};
    const dueProblem = reviewDueProblem(due);
    if (dueProblem) found.due_date = dueProblem;
    const why = reasonProblem(reason);
    if (why) found.reason = why;
    setErrors(found);
    const first = ["due_date", "reason"].filter((key) => found[key]);
    if (first.length) {
      focusFirst(form.current, first);
      return;
    }
    void extend.run();
  };

  const formLevel = extend.error && !Object.keys(server).length ? extend.error : null;

  return (
    <>
      <Button size="sm" onClick={() => setOpen(true)}>
        Extend
      </Button>
      <Modal
        open={open}
        title={`Give ${review.consultant_name ?? "the consultant"} more time`}
        subtitle="Their access to this matter ends at the end of the due date, or when you assess their review. A new date moves that end."
        width="sm"
        onClose={() => setOpen(false)}
        footer={
          <div className="flex w-full flex-wrap items-center justify-end gap-2">
            {formLevel ? (
              <span className="mr-auto text-sm text-destructive">{formLevel.message}</span>
            ) : Object.keys(server).length ? (
              <span className="mr-auto text-sm text-destructive">{extend.error?.message}</span>
            ) : null}
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button variant="primary" loading={extend.busy} disabled={extend.busy} onClick={submit}>
              Extend
            </Button>
          </div>
        }
      >
        <div ref={form} className="space-y-4">
          <Field
            label="New due date"
            required
            error={errorFor("due_date")}
            hint={`From today to ${MAX_REVIEW_DAYS} days ahead.`}
          >
            <Input
              data-field="due_date"
              type="date"
              min={localDay()}
              max={localDay(MAX_REVIEW_DAYS)}
              value={due}
              onChange={(event) => {
                setDue(event.target.value);
                setErrors((previous) => ({ ...previous, due_date: "" }));
              }}
            />
          </Field>
          <Field
            label="Reason"
            required
            error={errorFor("reason")}
            hint="Between 10 and 500 characters. Recorded in the audit trail."
          >
            <Textarea
              data-field="reason"
              value={reason}
              maxLength={500}
              onChange={(event) => {
                setReason(event.target.value);
                setErrors((previous) => ({ ...previous, reason: "" }));
              }}
            />
          </Field>
        </div>
        <StepUpGate action="Extending a consultant review" state={extend} />
      </Modal>
    </>
  );
}

export function MatterActions({
  matter,
  documents,
  attachments = [],
  /*
    The lifecycle track opens these too, so the dialogs live here and the id to
    open is passed in. Two places offering the same act, one where you are
    reading and one where the acts are listed, and one implementation of it.
  */
  requested = "",
  onRequestHandled,
  onChanged,
  canChange = true,
}: Readonly<{
  matter: Matter;
  documents: DocumentRecord[];
  attachments?: AttachmentBrief[];
  requested?: string;
  onRequestHandled?: () => void;
  onChanged: () => void;
  canChange?: boolean;
}>) {
  const { has, readOnly } = useRoles();
  const [dialog, setDialog] = React.useState<string | null>(null);
  const close = React.useCallback(() => {
    setDialog(null);
    onRequestHandled?.();
  }, [onRequestHandled]);

  React.useEffect(() => {
    if (requested) setDialog(requested);
  }, [requested]);

  const restrict = useAction(async (reason: string) => {
    await api(`/matters/${matter.id}/restrict`, {
      method: "POST",
      body: { restricted: !matter.restricted, reason },
    });
    onChanged();
    close();
  });

  if (readOnly || !has("counsel", "head_of_legal") || !canChange) return null;

  const canSign = has("counsel", "head_of_legal");

  /*
    One filled button, and it follows the state the matter is actually in. The
    row used to carry seven of equal weight, which is the same as carrying
    none: nothing among them said which one this matter was waiting for.
  */
  const ours = documents.filter((document) => document.document_type !== "counterparty");

  return (
    <>
      {/*
        No mutating primary button. It became Generate, then Route for
        approval, then Request a signature, which is three buttons wearing one
        position: the reader has to read it each visit to find out what it is
        now, and pressing it from memory does something they did not intend.
        The act that moves the matter on lives on the lifecycle track, where it
        is labelled with the stage it belongs to. This menu holds everything
        else, in one order that does not change.
      */}
      <Actions>
        <More label="Actions">
          <MenuItem onClick={() => setDialog("generate")}>Generate a document</MenuItem>
          <MenuItem onClick={() => setDialog("draft")}>Propose a first draft</MenuItem>
          <MenuItem onClick={() => setDialog("paper")}>Add counterparty paper</MenuItem>
          <MenuItem onClick={() => setDialog("review")}>Review counterparty paper</MenuItem>
          <MenuItem onClick={() => setDialog("consultant")}>Send to external counsel</MenuItem>
          {ours.length ? (
            <MenuItem onClick={() => setDialog("approval")}>Route for approval</MenuItem>
          ) : null}
          {canSign && documents.length > 0 ? (
            <>
              <MenuItem onClick={() => setDialog("signature")}>Request a signature</MenuItem>
              <MenuItem onClick={() => setDialog("wetink")}>Record a wet ink execution</MenuItem>
            </>
          ) : null}
          <MenuItem onClick={() => setDialog("governance")}>Governance</MenuItem>
          {has("head_of_legal") ? (
            <MenuItem onClick={() => setDialog("record-class")}>Change record type</MenuItem>
          ) : null}
          <MenuItem
            tone={matter.restricted ? "default" : "destructive"}
            onClick={() => setDialog("restrict")}
          >
            {matter.restricted ? "Lift the restriction" : "Restrict this matter"}
          </MenuItem>
        </More>
      </Actions>

      <GenerateDialog
        matter={matter}
        open={dialog === "generate"}
        onClose={close}
        onDone={onChanged}
      />
      <DraftDialog matterId={matter.id} open={dialog === "draft"} onClose={close} onDone={onChanged} />
      <ApprovalDialog
        matterId={matter.id}
        documents={documents}
        open={dialog === "approval"}
        onClose={close}
        onDone={onChanged}
      />
      <PaperDialog
        matterId={matter.id}
        attachments={attachments}
        open={dialog === "paper"}
        onClose={close}
        onDone={onChanged}
      />
      <ReviewDialog
        matterId={matter.id}
        documents={documents}
        open={dialog === "review"}
        onClose={close}
        onDone={onChanged}
      />
      <SignatureDialog
        documents={documents}
        open={dialog === "signature"}
        onClose={close}
        onDone={onChanged}
      />
      <WetInkDialog
        matterId={matter.id}
        documents={documents}
        open={dialog === "wetink"}
        onClose={close}
        onDone={onChanged}
      />
      <GovernanceDialog
        matter={matter}
        open={dialog === "governance"}
        onClose={close}
        onDone={onChanged}
      />
      <ConsultantDialog
        matter={matter}
        documents={documents}
        open={dialog === "consultant"}
        onClose={close}
        onDone={onChanged}
      />
      <RecordClassDialog
        kind="matter"
        recordId={matter.id}
        current={matter.record_class}
        open={dialog === "record-class"}
        onClose={close}
        onDone={onChanged}
      />
      <StepUpGate action="Changing the restriction on a matter" state={restrict} />
      <Confirm
        open={dialog === "restrict"}
        title={matter.restricted ? "Lift the restriction on this matter" : "Restrict this matter"}
        detail={
          matter.restricted
            ? "Everyone with the ordinary permission sees this matter again."
            : "Only named users see a restricted matter. Everyone else is told it exists and nothing more."
        }
        confirmLabel={matter.restricted ? "Lift it" : "Restrict it"}
        destructive={!matter.restricted}
        reasonLabel="Reason"
        busy={restrict.busy}
        error={restrict.error?.message}
        onCancel={close}
        onConfirm={(reason) => void restrict.run(reason)}
      />
    </>
  );
}
