"use client";

import { useParams, useRouter, useSearchParams } from "next/navigation";
import * as React from "react";

import { UUID_PATTERN } from "@/components/app/notifications";
import { useSession } from "@/components/app/session";
import {
  Button,
  Card,
  CardBody,
  CardHeader,
  Confirm,
  Field,
  Input,
  Notice,
  NumberInput,
  PageTitle,
  Refusal,
  Select,
  Spinner,
  Textarea,
} from "@/components/ui";
import { api, upload } from "@/lib/api";
import { useAction, useApi } from "@/lib/hooks";
import type { BriefSection, FieldDefinition, RequestType } from "@/lib/types";
import { cn } from "@/lib/utils";

type Answers = Record<string, string | boolean>;

type ExistingRequest = {
  id: string;
  reference: string;
  entity: string;
  status: string;
  editable: boolean;
  revision: number;
  personal_data: boolean;
  special_category_data: boolean;
  third_party_confidential: boolean;
  leaves_nigeria: boolean;
  answers: Answers;
  attachments: { id: string; filename: string; size_bytes: number }[];
};

function inputType(type: string): string {
  if (type === "date") return "date";
  return "text";
}

/*
  Questions render conditionally, and optional detail sits behind progressive
  disclosure, so no request type shows more than a dozen fields at once.
*/
function visible(field: FieldDefinition, answers: Answers, expanded: boolean): boolean {
  if (field.progressive && !expanded) return false;
  if (!field.condition) return true;
  const value = answers[field.condition];
  return Boolean(value) && value !== "false" && value !== "no";
}

const ENTITY_NAMES: Record<string, string> = {
  DSN: "Data Science Nigeria",
  EAI: "EqualyzAI",
};

const ENTITY_HINTS: Record<string, string> = {
  data_sharing:
    "Choose the organisation that will sign the agreement or carry out the activity. This cannot be changed after submission.",
  something_else:
    "Choose the organisation that will carry out the activity. This cannot be changed after submission.",
};

const ENTITY_HINT =
  "Choose the organisation that will sign the agreement. This cannot be changed after submission.";

const COUNTERPARTY_PAPER = "their_paper";

export function LegacyRequest() {
  const { code } = useParams<{ code: string }>();
  const router = useRouter();
  const { me, entity, setEntity } = useSession();
  const asked = useSearchParams().get("request");
  const editing = asked && UUID_PATTERN.test(asked) ? asked : null;
  const existing = useApi<ExistingRequest>(
    editing ? `/requests/${encodeURIComponent(editing)}` : null,
  );

  const types = useApi<RequestType[]>(`/requests/types?retired=${encodeURIComponent(code)}`);
  const sections = useApi<BriefSection[]>("/requests/brief-sections");
  const type = types.data?.find((item) => item.code === code);

  const [raisingFor, setRaisingFor] = React.useState(entity);
  const [answers, setAnswers] = React.useState<Answers>({});
  const [expanded, setExpanded] = React.useState(false);
  const [abandoning, setAbandoning] = React.useState(false);
  const [files, setFiles] = React.useState<File[]>([]);
  const [refusedAfterResubmit, setRefusedAfterResubmit] = React.useState<string[]>([]);
  const chooser = React.useRef<HTMLInputElement>(null);
  const [declaration, setDeclaration] = React.useState({
    personal_data: false,
    special_category_data: false,
    third_party_confidential: false,
    leaves_nigeria: false,
  });

  React.useEffect(() => {
    const held = existing.data;
    if (!held) return;
    setRaisingFor(held.entity);
    setAnswers(held.answers ?? {});
    setExpanded(true);
    setDeclaration({
      personal_data: held.personal_data,
      special_category_data: held.special_category_data,
      third_party_confidential: held.third_party_confidential,
      leaves_nigeria: held.leaves_nigeria,
    });
  }, [existing.data]);

  const submit = useAction(async () => {
    const created = await api<{ id: string; reference: string }>(
      editing ? `/requests/${encodeURIComponent(editing)}` : "/requests",
      {
      method: editing ? "PUT" : "POST",
      body: {
        revision: existing.data?.revision,
        request_type_code: code,
        entity: raisingFor,
        subject: String(answers.subject ?? answers.counterparty ?? type?.business_label ?? ""),
        purpose: String(answers.purpose ?? ""),
        proposed_counterparty: answers.counterparty ? String(answers.counterparty) : null,
        required_date: answers.required_date ? String(answers.required_date) : null,
        value_amount: answers.value_amount ? Number(answers.value_amount) : null,
        ...declaration,
        answers,
      },
      },
    );
    /*
      The files go up after the request exists, because each attachment hangs
      off a request that has a reference. One at a time and in order: a refused
      file names itself, and a batch that fails halfway leaves the request
      standing with whatever did land rather than losing the brief as well.
    */
    const refused: string[] = [];
    for (const file of files) {
      try {
        await upload(`/requests/${created.id}/attachments`, file);
      } catch {
        refused.push(file.name);
      }
    }
    if (editing) {
      if (refused.length > 0) setRefusedAfterResubmit(refused);
      else router.push("/portal/status");
      return created;
    }
    if (refused.length > 0) {
      router.push(
        `/portal/submitted/${created.id}?refused=${encodeURIComponent(refused.join(", "))}`,
      );
      return created;
    }
    router.push(`/portal/submitted/${created.id}`);
    return created;
  });

  React.useEffect(() => {
    if (!editing) setRaisingFor(entity);
  }, [entity, editing]);

  // Hooks run before any early return, so the field list is read from the
  // request type where there is one and is empty where there is not.
  const fields = React.useMemo(() => type?.fields ?? [], [type]);
  /*
    The brief's groups, in the guide's order, holding only the fields that are
    visible right now. A group with nothing showing is not rendered at all: an
    empty card with a heading reads as a section somebody forgot to fill in.

    Fields a request type asked for before the brief existed carry no group.
    They are what the requester came to answer, so they lead, under the first
    heading.
  */
  const groups = React.useMemo(() => {
    const order = sections.data ?? [];
    const known = new Set(order.map((section) => section.key));
    const owner = (field: FieldDefinition) =>
      field.section && known.has(field.section) ? field.section : "brief";
    const shown = fields.filter((field) => visible(field, answers, expanded));
    return order
      .map((section) => ({
        ...section,
        title: section.key === "brief" ? "About the request" : `${section.letter}. ${section.title}`,
        intent: section.key === "brief" ? "Provide the main details." : section.intent,
        fields: shown.filter((field) => owner(field) === section.key),
        held: fields.filter((field) => owner(field) === section.key).length,
      }))
      .filter((group) => group.held > 0);
  }, [fields, answers, expanded, sections.data]);

  if (types.loading || existing.loading) return <Spinner />;
  if (!type) return <Refusal title="That request type is not available" />;
  if (editing && (existing.error || !existing.data)) {
    return (
      <Refusal
        title="That request is not available to you"
        reason={existing.error?.message}
      />
    );
  }
  if (refusedAfterResubmit.length > 0) {
    return (
      <div className="space-y-4">
        <Notice tone="bad" title="Resubmitted, but some files were refused">
          {`Legal has the updated request. These files did not pass the scan and were not stored: ${refusedAfterResubmit.join(", ")}.`}
        </Notice>
        <Button onClick={() => router.push("/portal/status")}>Back to my requests</Button>
      </div>
    );
  }
  if (editing && existing.data && !existing.data.editable) {
    return (
      <Refusal
        title="This request is with Legal"
        reason="This request was raised through the earlier form, so it can be edited only when Legal returns it to you for information."
      />
    );
  }

  const anyPrivacy = Object.values(declaration).some(Boolean);
  const entities = me?.entities ?? [];
  const fieldErrors = submit.error?.fieldErrors ?? {};
  const hasProgressive = fields.some((field) => field.progressive);
  const counterpartyPaper = type.code === COUNTERPARTY_PAPER;



  return (
    <div className="space-y-6">
      <PageTitle
        title={type.business_label}
        subtitle={
          editing && existing.data
            ? `Updating ${existing.data.reference}. Answer what Legal asked for, then resubmit.`
            : undefined
        }
      />

      {submit.error ? (
        <Refusal
          title="This request cannot be submitted yet"
          reason={submit.error.message}
          reasons={Object.values(fieldErrors)}
        />
      ) : null}

      <Card>
        <CardHeader
          title="Which organisation is making this request?"
          subtitle={ENTITY_HINTS[type.code] ?? ENTITY_HINT}
        />
        <CardBody>
          {editing ? (
            <p className="text-sm text-muted-foreground">
              {ENTITY_NAMES[raisingFor] ?? raisingFor}. The organisation cannot be changed after
              submission.
            </p>
          ) : entities.length > 1 ? (
            <div className="grid gap-2 sm:grid-cols-2">
              {entities.map((code) => (
                <label
                  key={code}
                  htmlFor={`entity-${code}`}
                  className={cn(
                    "grid cursor-pointer grid-cols-[auto_minmax(0,1fr)] items-start gap-x-3 gap-y-0.5 rounded-md border p-3.5 text-sm transition-colors sm:p-4",
                    raisingFor === code
                      ? "border-heading bg-heading/[0.07]"
                      : "hover:bg-foreground/[0.04]",
                  )}
                >
                  <input
                    id={`entity-${code}`}
                    type="radio"
                    name="entity"
                    value={code}
                    checked={raisingFor === code}
                    onChange={() => {
                      setRaisingFor(code);
                      setEntity(code);
                    }}
                    className="row-span-2 mt-0.5 h-4 w-4 shrink-0 accent-[hsl(var(--brand))]"
                  />
                  <span className="min-w-0 font-medium">{ENTITY_NAMES[code] ?? code}</span>
                  <span className="col-start-2 text-xs text-muted-foreground">{code}</span>
                </label>
              ))}
            </div>
          ) : (
            <p className="text-sm text-muted-foreground">
              {ENTITY_NAMES[raisingFor] ?? raisingFor}. Your account is on one organisation, so
              there is nothing to choose.
            </p>
          )}
        </CardBody>
      </Card>

      {/*
        The Contract Brief, section 3 of the guide, in its own nine groups.

        Twenty-five fields in one column is a form nobody finishes, and the
        guide's own lettering is what the legal team already uses when they ask
        for something missing, so a group carries its letter. Only the groups
        Legal cannot start without are asked plainly; the rest sit behind
        optional detail.
      */}
      {groups.map((group) => (
      <Card key={group.key}>
        <CardHeader
          title={group.title}
          subtitle={group.intent}
          actions={
            group.fields.length === 0 ? (
              <Button size="sm" variant="ghost" onClick={() => setExpanded(true)}>
                {`Open ${group.held} questions`}
              </Button>
            ) : null
          }
        />
        {group.fields.length === 0 ? null : (
        <CardBody className="space-y-4">
          {group.fields.map((field) => (
            <Field
                key={field.name}
                label={field.label}
                required={field.mandatory}
                hint={field.help_text}
                error={fieldErrors[field.name]}
              >
                {field.type === "text" ? (
                  <Textarea
                    value={String(answers[field.name] ?? "")}
                    onChange={(event) =>
                      setAnswers((prev) => ({ ...prev, [field.name]: event.target.value }))
                    }
                  />
                ) : field.type === "boolean" ? (
                  <Select
                    value={String(answers[field.name] ?? "")}
                    onChange={(event) =>
                      setAnswers((prev) => ({ ...prev, [field.name]: event.target.value }))
                    }
                  >
                    <option value="">Not stated</option>
                    <option value="true">Yes</option>
                    <option value="false">No</option>
                  </Select>
                ) : (
                  <div className="flex items-start gap-2">
                    {field.type === "number" ? (
                      <NumberInput
                        value={String(answers[field.name] ?? "")}
                        onValueChange={(raw) =>
                          setAnswers((prev) => ({ ...prev, [field.name]: raw }))
                        }
                      />
                    ) : (
                      <Input
                        type={inputType(field.type)}
                        value={String(answers[field.name] ?? "")}
                        onChange={(event) =>
                          setAnswers((prev) => ({ ...prev, [field.name]: event.target.value }))
                        }
                        className="flex-1"
                      />
                    )}
                    {field.unit ? (
                      <span className="shrink-0 pt-2.5 text-sm text-muted-foreground">{field.unit}</span>
                    ) : null}
                  </div>
                )}
            </Field>
          ))}
        </CardBody>
        )}
      </Card>
      ))}

      {hasProgressive && !expanded ? (
        <Button variant="ghost" size="sm" onClick={() => setExpanded(true)}>
          Add the rest of the brief
        </Button>
      ) : null}

      {/*
        Section I of the guide asks what already exists and says to attach it.
        A brief written in Word, a term sheet the other side sent, a scope
        document: most requests arrive with one, and until now the only way to
        hand it over was to email it separately, which is how a request and the
        document that explains it end up in two different places.
      */}
      <Card>
        <CardHeader
          title="Documents"
          subtitle={
            counterpartyPaper
              ? "Attach any supporting brief, term sheet or scope document."
              : "Attach any draft, brief, term sheet or scope document."
          }
        />
        <CardBody className="space-y-3">
          <input
            ref={chooser}
            type="file"
            multiple
            className="hidden"
            onChange={(event) => {
              const chosen = Array.from(event.target.files ?? []);
              setFiles((previous) => {
                const held = new Set(previous.map((one) => `${one.name}:${one.size}`));
                return [
                  ...previous,
                  ...chosen.filter((one) => !held.has(`${one.name}:${one.size}`)),
                ];
              });
              event.target.value = "";
            }}
          />
          <Button size="sm" onClick={() => chooser.current?.click()}>
            Choose files
          </Button>

          {existing.data && existing.data.attachments.length > 0 ? (
            <div className="space-y-1.5">
              <p className="text-xs text-muted-foreground">Already attached</p>
              {existing.data.attachments.map((file) => (
                <div
                  key={file.id}
                  className="flex items-center gap-3 rounded-md border px-3 py-2 text-sm"
                >
                  <span className="min-w-0 flex-1 truncate">{file.filename}</span>
                  <span className="shrink-0 text-xs text-muted-foreground">
                    {Math.max(1, Math.round(file.size_bytes / 1024))} KB
                  </span>
                </div>
              ))}
            </div>
          ) : null}

          {files.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              {counterpartyPaper
                ? "No files attached. Attach the contract before submitting this request."
                : "No files attached. Attach the relevant document if one is available."}
            </p>
          ) : (
            <div className="space-y-1.5">
              {files.map((file) => (
                <div
                  key={`${file.name}:${file.size}`}
                  className="flex items-center gap-3 rounded-md border px-3 py-2 text-sm"
                >
                  <span className="min-w-0 flex-1 truncate">{file.name}</span>
                  <span className="shrink-0 text-xs text-muted-foreground">
                    {Math.max(1, Math.round(file.size / 1024))} KB
                  </span>
                  <button
                    type="button"
                    className="shrink-0 text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                    onClick={() =>
                      setFiles((previous) =>
                        previous.filter(
                          (one) => `${one.name}:${one.size}` !== `${file.name}:${file.size}`,
                        ),
                      )
                    }
                  >
                    Remove
                  </button>
                </div>
              ))}
              <p className="text-xs text-muted-foreground">
                Every file is scanned before it is stored. One that fails is refused and named,
                and the request stands with whatever else went up.
              </p>
            </div>
          )}
        </CardBody>
      </Card>

      <Card>
        <CardHeader
          title="Does this involve any of the following?"
          subtitle="Select all that apply. Legal will review any data protection issues."
        />
        <CardBody className="space-y-2">
          {(
            [
              ["personal_data", "Personal data about identifiable people"],
              ["special_category_data", "Sensitive personal data, such as health or biometric data"],
              ["third_party_confidential", "Confidential information belonging to another person or organisation"],
              ["leaves_nigeria", "Personal data that will be transferred outside Nigeria"],
            ] as const
          ).map(([key, label]) => (
            <label
              key={key}
              className="flex cursor-pointer items-start gap-3 rounded-md border p-3.5 text-sm hover:bg-muted/40 sm:p-4"
            >
              <input
                type="checkbox"
                checked={declaration[key]}
                onChange={(event) =>
                  setDeclaration((prev) => ({ ...prev, [key]: event.target.checked }))
                }
                className="mt-0.5 h-4 w-4 shrink-0 accent-[hsl(var(--brand))]"
              />
              <span className="leading-relaxed">{label}</span>
            </label>
          ))}

          {anyPrivacy ? (
            <Notice tone="warn" title="A privacy review will be triggered">
              This does not slow your request down. It routes a parallel review so the answer you
              get is one the organisation can stand behind.
            </Notice>
          ) : null}
        </CardBody>
      </Card>

      <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
        <Button
          variant="primary"
          disabled={submit.busy} loading={submit.busy}
          onClick={() => void submit.run()}
          className="w-full sm:w-auto"
        >
          {submit.busy
            ? files.length > 0
              ? "Submitting and attaching"
              : "Submitting"
            : editing
              ? "Resubmit to Legal"
              : "Submit the request"}
        </Button>
        <Button
          disabled={submit.busy} loading={submit.busy}
          onClick={() => setAbandoning(true)}
          className="w-full sm:w-auto"
        >
          Cancel
        </Button>
        <span className="text-sm text-muted-foreground">
          {editing
            ? `Resubmitting for ${ENTITY_NAMES[raisingFor] ?? raisingFor} as ${me?.name}. Legal is notified.`
            : `Submitting for ${ENTITY_NAMES[raisingFor] ?? raisingFor} as ${me?.name}. You will receive an acknowledgement after submission.`}
        </span>
      </div>

      <Confirm
        open={abandoning}
        title={editing ? "Leave without resubmitting?" : "Leave this request?"}
        detail={
          editing
            ? "Your changes are discarded. The request stays with you until you resubmit it."
            : "Nothing has been sent to Legal, so there is nothing to withdraw. What you have typed is discarded and you go back to the list of request types."
        }
        confirmLabel="Discard and go back"
        destructive
        onCancel={() => setAbandoning(false)}
        onConfirm={() => router.push(editing ? "/portal/status" : "/portal")}
      />
    </div>
  );
}
