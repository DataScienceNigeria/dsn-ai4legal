"use client";

import { useRouter } from "next/navigation";
import * as React from "react";
import { useSession } from "@/components/app/session";
import {
  Button,
  Card,
  CardBody,
  CardHeader,
  Empty,
  inputClass,
  Notice,
  NumberInput,
  PageTitle,
  Spinner,
  Textarea,
} from "@/components/ui";
import { api, ApiError, postForm } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import {
  type AnswerValue,
  type Answers,
  blank,
  type IntakeDefinition,
  localToday,
  type Question,
  readable,
  answerOf,
  validateIntake,
  visibleAnswers,
} from "@/lib/intake";
import type { DraftAnswerValue, DraftSaved, RequestDraft } from "@/lib/types-drafts";
import type { RequestType } from "@/lib/types";
import { cn, formatDate, formatDateTime } from "@/lib/utils";

const ENTITY_NAMES: Record<string, string> = {
  DSN: "Data Science Nigeria",
  EAI: "EqualyzAI",
};
const FILE_FIELDS = ["counterparty_draft", "supporting_documents"] as const;
const FILE_FIELD_SET: ReadonlySet<string> = new Set(FILE_FIELDS);
const MAX_FILES = 20;

type HeldAttachment = {
  id: string;
  filename: string;
  purpose: string | null;
  size_bytes: number;
};
type ExistingRequest = {
  id: string;
  reference: string;
  entity: string;
  status: string;
  editable: boolean;
  returned: boolean;
  revision: number;
  answers: Answers;
  guided: boolean;
  attachments: HeldAttachment[];
};
type Created = { id: string; reference: string };
type Name = { id: string; legal_name: string };
type AgreementName = {
  id: string;
  name: string;
  reference: string;
  effective_date: string | null;
};

function agreementLabel(row: AgreementName) {
  const parts = [row.name, row.reference];
  if (row.effective_date) parts.push(`effective ${formatDate(row.effective_date)}`);
  return parts.join(", ");
}

function errorId(name: string) {
  return `intake-${name}-error`;
}

function ChoiceGroup({
  question,
  value,
  onChange,
  invalid,
}: Readonly<{
  question: Question;
  value: AnswerValue | undefined;
  onChange: (value: AnswerValue) => void;
  invalid: boolean;
}>) {
  const multi = question.type === "multi";
  const chosen = Array.isArray(value) ? value : value ? [value] : [];
  const options = [
    ...(question.options ?? []),
    ...(question.unavailable ? [question.unavailable] : []),
  ];
  return (
    <div className="grid gap-2 sm:grid-cols-2">
      {options.map((option, index) => {
        const id = `intake-${question.name}-${option.value}`;
        const on = chosen.includes(option.value);
        return (
          <label
            key={option.value}
            htmlFor={id}
            className={cn(
              "flex cursor-pointer items-start gap-3 rounded-md border p-3 text-sm transition-colors",
              on
                ? "border-heading bg-heading/[0.07]"
                : "hover:bg-foreground/[0.04]",
            )}
          >
            <input
              id={id}
              name={question.name}
              type={multi ? "checkbox" : "radio"}
              value={option.value}
              checked={on}
              data-first={index === 0 ? question.name : undefined}
              aria-invalid={invalid || undefined}
              aria-describedby={invalid ? errorId(question.name) : undefined}
              onChange={() => {
                if (!multi) return onChange(option.value);
                onChange(
                  on
                    ? chosen.filter((item) => item !== option.value)
                    : [...chosen, option.value],
                );
              }}
              className="mt-0.5 h-4 w-4 shrink-0 accent-[hsl(var(--brand))]"
            />
            <span>{option.label}</span>
          </label>
        );
      })}
    </div>
  );
}

function CounterpartyPicker({
  question,
  entity,
  value,
  onChange,
  names,
  remember,
  invalid,
  source = "counterparty",
}: Readonly<{
  source?: "counterparty" | "agreement";
  question: Question;
  entity: string;
  value: string;
  onChange: (value: string) => void;
  names: Record<string, string>;
  remember: (found: Name[]) => void;
  invalid: boolean;
}>) {
  const [search, setSearch] = React.useState("");
  const [found, setFound] = React.useState<Name[]>([]);
  const [failed, setFailed] = React.useState<string | null>(null);

  React.useEffect(() => {
    const timer = globalThis.setTimeout(async () => {
      try {
        const query = `entity=${entity}&search=${encodeURIComponent(search.slice(0, 100))}`;
        const rows =
          source === "agreement"
            ? (await api<AgreementName[]>(`/requests/agreement-names?${query}`)).map(
                (row) => ({ id: row.id, legal_name: agreementLabel(row) }),
              )
            : await api<Name[]>(`/requests/counterparty-names?${query}`);
        setFound(rows);
        remember(rows);
        setFailed(null);
      } catch (error) {
        setFailed(
          error instanceof Error
            ? error.message
            : "The list could not be loaded.",
        );
      }
    }, 250);
    return () => globalThis.clearTimeout(timer);
  }, [entity, search, remember, source]);

  const notListed = question.unavailable?.value ?? "not_listed";
  return (
    <div className="space-y-2">
      <input
        id={`intake-${question.name}`}
        data-first={question.name}
        className={cn(inputClass, "h-10 w-full")}
        placeholder={
          source === "agreement" ? "Search by name or reference" : "Search by name"
        }
        maxLength={100}
        value={search}
        aria-invalid={invalid || undefined}
        aria-describedby={invalid ? errorId(question.name) : undefined}
        onChange={(event) => setSearch(event.target.value)}
      />
      {failed ? <p className="text-xs text-destructive">{failed}</p> : null}
      <div className="max-h-56 space-y-1 overflow-y-auto rounded-md border p-1">
        {[
          {
            id: notListed,
            legal_name: question.unavailable?.label ?? "Not listed",
          },
          ...found,
        ].map((row) => (
          <label
            key={row.id}
            className={cn(
              "flex cursor-pointer items-center gap-3 rounded px-2 py-1.5 text-sm",
              value === row.id
                ? "bg-heading/[0.07]"
                : "hover:bg-foreground/[0.04]",
            )}
          >
            <input
              type="radio"
              name={question.name}
              checked={value === row.id}
              onChange={() => onChange(row.id)}
              className="h-4 w-4 accent-[hsl(var(--brand))]"
            />
            <span>{row.legal_name}</span>
          </label>
        ))}
        {found.length === 0 ? (
          <p className="p-2 text-sm text-muted-foreground">
            {source === "agreement"
              ? "No signed agreement of your organisation matches that search."
              : "No counterparty your organisation has worked with matches that name."}
          </p>
        ) : null}
      </div>
      {value && value !== notListed ? (
        <p className="text-xs text-muted-foreground">
          Selected:{" "}
          {names[value] ?? (source === "agreement" ? "an agreement" : "a counterparty")}
        </p>
      ) : null}
    </div>
  );
}

function FilePicker({
  question,
  files,
  held,
  replacing,
  onReplace,
  onAdd,
  onRemove,
  invalid,
}: Readonly<{
  question: Question;
  files: File[];
  held: HeldAttachment[];
  replacing: string[];
  onReplace: (id: string) => void;
  onAdd: (files: File[]) => void;
  onRemove: (index: number) => void;
  invalid: boolean;
}>) {
  const chooser = React.useRef<HTMLInputElement>(null);
  return (
    <div className="space-y-2">
      <input
        ref={chooser}
        type="file"
        multiple
        className="hidden"
        onChange={(event) => {
          onAdd(Array.from(event.target.files ?? []));
          event.target.value = "";
        }}
      />
      <Button
        type="button"
        variant="default"
        data-first={question.name}
        aria-invalid={invalid || undefined}
        aria-describedby={invalid ? errorId(question.name) : undefined}
        onClick={() => chooser.current?.click()}
      >
        Choose files
      </Button>
      <p className="text-xs text-muted-foreground">
        Files are not kept in a draft. Add them before you submit.
      </p>
      <ul className="space-y-1 text-sm">
        {held.map((file) => {
          const replaced = replacing.includes(file.id);
          return (
            <li
              key={file.id}
              className="flex items-center gap-2 text-muted-foreground"
            >
              <span
                className={cn("min-w-0 flex-1 truncate", replaced && "line-through")}
              >
                {file.filename}
              </span>
              <span className="text-xs">
                {replaced ? "will be replaced" : "already attached"}
              </span>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                aria-label={`${replaced ? "Keep" : "Mark as replaced"}: ${file.filename}`}
                onClick={() => onReplace(file.id)}
              >
                {replaced ? "Keep" : "Mark as replaced"}
              </Button>
            </li>
          );
        })}
        {files.map((file, index) => (
          <li key={`${file.name}-${index}`} className="flex items-center gap-2">
            <span className="min-w-0 flex-1 truncate">{file.name}</span>
            <span className="text-xs text-muted-foreground">
              {Math.max(1, Math.round(file.size / 1024))} KB
            </span>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => onRemove(index)}
            >
              Remove
            </Button>
          </li>
        ))}
      </ul>
    </div>
  );
}

function pickedName(answers: Answers | null | undefined): Record<string, string> {
  const id = answers?.existing_counterparty;
  const name = answers?.counterparty_legal_name;
  return typeof id === "string" && id && typeof name === "string" && name
    ? { [id]: name }
    : {};
}

export function GuidedRequest({
  type,
  editing,
  raisedFrom,
}: Readonly<{
  type: RequestType;
  editing: string | null;
  raisedFrom: string | null;
}>) {
  const router = useRouter();
  const { me, entity, setEntity } = useSession();
  const definition = useApi<IntakeDefinition>("/requests/form");
  const existing = useApi<ExistingRequest>(
    editing ? `/requests/${encodeURIComponent(editing)}` : null,
  );
  const raised = useApi<ExistingRequest>(
    raisedFrom ? `/requests/${encodeURIComponent(raisedFrom)}` : null,
  );
  const draftsOff = Boolean(editing || raisedFrom);

  const [raisingFor, setRaisingFor] = React.useState(entity);
  const [answers, setAnswers] = React.useState<Answers>({});
  const [files, setFiles] = React.useState<Record<string, File[]>>({});
  const [replacing, setReplacing] = React.useState<string[]>([]);
  const [errors, setErrors] = React.useState<Record<string, string>>({});
  const [formError, setFormError] = React.useState<string | null>(null);
  const [reviewing, setReviewing] = React.useState(false);
  const [sending, setSending] = React.useState(false);
  const [names, setNames] = React.useState<Record<string, string>>({});
  const [draftNotice, setDraftNotice] = React.useState<RequestDraft | null>(null);
  const [draftSection, setDraftSection] = React.useState<string | null>(null);
  const [draftStatus, setDraftStatus] = React.useState<"idle" | "saving" | "saved" | "failed">(
    "idle",
  );
  const [draftSavedAt, setDraftSavedAt] = React.useState<string | null>(null);
  const summaryRef = React.useRef<HTMLDivElement>(null);
  const focusSummary = React.useRef(false);
  const dirtyRef = React.useRef(false);
  const draftReadyRef = React.useRef(false);
  const [draftReady, setDraftReady] = React.useState(false);
  const noticeRef = React.useRef<RequestDraft | null>(null);
  const submittedRef = React.useRef(false);
  const queueRef = React.useRef<Promise<unknown>>(Promise.resolve());
  const latestRef = React.useRef<{ answers: Answers; section: string | null }>({
    answers: {},
    section: null,
  });
  const prevSectionRef = React.useRef<string | null>(null);

  function focusField(name: string) {
    const target = document.querySelector<HTMLElement>(
      `[data-first="${name}"], #intake-${name}`,
    );
    target?.focus();
    target?.scrollIntoView({ block: "center" });
  }

  const remember = React.useCallback((found: Name[]) => {
    setNames((current) => ({
      ...current,
      ...Object.fromEntries(found.map((row) => [row.id, row.legal_name])),
    }));
  }, []);

  React.useEffect(() => {
    if (!editing && !raisedFrom) setRaisingFor(entity);
  }, [entity, editing, raisedFrom]);

  React.useEffect(() => {
    const held = existing.data;
    if (!held) return;
    setAnswers(held.answers ?? {});
    setRaisingFor(held.entity);
    setNames((current) => ({ ...current, ...pickedName(held.answers) }));
  }, [existing.data]);

  React.useEffect(() => {
    const source = raised.data;
    if (!source) return;
    setAnswers(source.answers ?? {});
    setRaisingFor(source.entity);
    setNames((current) => ({ ...current, ...pickedName(source.answers) }));
  }, [raised.data]);

  React.useEffect(() => {
    if (draftsOff) return undefined;
    let cancelled = false;
    void (async () => {
      try {
        const draft = await api<RequestDraft>(
          `/requests/drafts/${encodeURIComponent(type.code)}`,
        );
        if (!cancelled) setDraftNotice(draft);
      } catch {
        // No draft yet, or the draft could not be loaded. Autosave still
        // starts once the person types, and its status line reports failure.
      } finally {
        if (!cancelled) {
          draftReadyRef.current = true;
          setDraftReady(true);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [draftsOff, type.code]);

  const writeDraft = React.useCallback(async () => {
    const snapshot = latestRef.current.answers;
    const section = latestRef.current.section;
    const draftAnswers: Record<string, DraftAnswerValue> = {};
    for (const [name, value] of Object.entries(snapshot)) {
      if (!FILE_FIELD_SET.has(name)) draftAnswers[name] = value;
    }
    setDraftStatus("saving");
    try {
      const saved = await api<DraftSaved>(
        `/requests/drafts/${encodeURIComponent(type.code)}`,
        { method: "PUT", body: { answers: draftAnswers, section } },
      );
      if (latestRef.current.answers === snapshot) dirtyRef.current = false;
      setDraftSavedAt(saved.updated_at);
      setDraftStatus("saved");
    } catch {
      setDraftStatus("failed");
    }
  }, [type.code]);

  const enqueue = React.useCallback((task: () => Promise<unknown>) => {
    const next = queueRef.current.then(task, task);
    queueRef.current = next.catch(() => undefined);
    return next;
  }, []);

  const saveDraft = React.useCallback(async () => {
    const blocked = () =>
      draftsOff ||
      !draftReadyRef.current ||
      !dirtyRef.current ||
      noticeRef.current !== null ||
      submittedRef.current;
    if (blocked()) return;
    await enqueue(async () => {
      if (blocked()) return;
      await writeDraft();
    });
  }, [draftsOff, enqueue, writeDraft]);

  React.useEffect(() => {
    latestRef.current = { answers, section: draftSection };
    noticeRef.current = draftNotice;
  });

  React.useEffect(() => {
    if (draftsOff || !draftReady || draftNotice || !dirtyRef.current) return undefined;
    const timer = globalThis.setTimeout(() => {
      void saveDraft();
    }, 1500);
    return () => globalThis.clearTimeout(timer);
  }, [answers, draftSection, draftReady, draftNotice, draftsOff, saveDraft]);

  React.useEffect(() => {
    const previous = prevSectionRef.current;
    prevSectionRef.current = draftSection;
    if (draftsOff) return;
    if (previous !== null && draftSection !== previous && dirtyRef.current) {
      void saveDraft();
    }
  }, [draftSection, draftsOff, saveDraft]);

  React.useEffect(() => {
    if (draftsOff) return undefined;
    const onVisible = () => {
      if (document.visibilityState === "hidden" && dirtyRef.current) void saveDraft();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, [draftsOff, saveDraft]);

  const questions = definition.data?.questions ?? [];
  const held = existing.data?.attachments ?? [];
  const staying = held.filter((file) => !replacing.includes(file.id));
  const fileCounts = Object.fromEntries(
    FILE_FIELDS.map((name) => [
      name,
      (files[name]?.length ?? 0) +
        staying.filter((file) => file.purpose === name).length,
    ]),
  );
  const { shown, kept } = visibleAnswers(questions, answers, type.code);

  React.useEffect(() => {
    if (!focusSummary.current) return;
    focusSummary.current = false;
    const first = questions.find((question) => errors[question.name])?.name;
    if (first && shown.has(first)) focusField(first);
    else if (Object.keys(errors).length > 0) summaryRef.current?.focus();
  });

  if (definition.loading || existing.loading || raised.loading)
    return <Spinner />;
  if (definition.error || !definition.data)
    return (
      <Empty
        title="The form could not be loaded"
        detail={definition.error?.message}
      />
    );
  if (existing.error)
    return (
      <Empty
        title="That request could not be loaded"
        detail={existing.error.message}
      />
    );
  if (raised.error)
    return (
      <Empty
        title="That request could not be loaded"
        detail={raised.error.message}
      />
    );
  if (
    raised.data &&
    raised.data.status !== "Closed" &&
    raised.data.status !== "closed_without_matter"
  )
    return (
      <Empty
        title={`${raised.data.reference} cannot be raised again`}
        detail="Only a request Legal has closed can be raised again."
      />
    );
  if (existing.data && !existing.data.editable)
    return (
      <Empty
        title={`${existing.data.reference} cannot be edited`}
        detail="A request can be edited until Legal accepts or closes it. Contact the Legal team if something in it needs to change."
      />
    );

  const form = definition.data;
  const entities = me?.entities ?? [];

  function set(name: string, value: AnswerValue) {
    dirtyRef.current = true;
    const question = questions.find((item) => item.name === name);
    if (question) setDraftSection(question.section);
    setAnswers((current) => ({ ...current, [name]: value }));
    setErrors((current) => {
      if (!current[name]) return current;
      const next = { ...current };
      delete next[name];
      return next;
    });
  }

  function continueDraft() {
    if (!draftNotice) return;
    const restored: Answers = {};
    for (const [name, value] of Object.entries(draftNotice.answers)) {
      if (FILE_FIELD_SET.has(name)) continue;
      if (!questions.some((question) => question.name === name)) continue;
      if (typeof value === "string") restored[name] = value;
      else if (Array.isArray(value))
        restored[name] = value.filter((item) => typeof item === "string");
      else if (typeof value === "number" || typeof value === "boolean")
        restored[name] = String(value);
    }
    dirtyRef.current = false;
    setAnswers(restored);
    setDraftSection(draftNotice.section);
    setDraftNotice(null);
    setDraftStatus("idle");
    const section = draftNotice.section;
    if (section) {
      globalThis.setTimeout(() => {
        document
          .getElementById(`intake-section-${section}`)
          ?.scrollIntoView({ block: "start" });
      }, 0);
    }
  }

  async function startAgain() {
    setDraftNotice(null);
    try {
      await api(`/requests/drafts/${encodeURIComponent(type.code)}`, {
        method: "DELETE",
      });
    } catch {
      // The notice stays dismissed for this visit either way.
    }
  }

  function addFiles(name: string, added: File[]) {
    const total =
      Object.values(files).reduce((sum, list) => sum + list.length, 0) +
      staying.length;
    if (total + added.length > MAX_FILES) {
      setErrors((current) => ({
        ...current,
        [name]: `Attach at most ${MAX_FILES} files in total.`,
      }));
      return;
    }
    setFiles((current) => ({
      ...current,
      [name]: [...(current[name] ?? []), ...added],
    }));
    set(name, "");
  }

  function check(): boolean {
    const found = validateIntake(form, type.code, answers, fileCounts);
    setErrors(found);
    if (Object.keys(found).length === 0) {
      setFormError(null);
      return true;
    }
    setFormError(
      `${Object.keys(found).length} ${Object.keys(found).length === 1 ? "answer needs" : "answers need"} attention before you can continue.`,
    );
    focusSummary.current = true;
    return false;
  }

  async function submit() {
    setSending(true);
    setFormError(null);
    const body = new FormData();
    body.append("answers", JSON.stringify(kept));
    if (existing.data) {
      body.append("revision", String(existing.data.revision));
      body.append("answering_return", String(existing.data.returned));
      body.append("replaced_files", JSON.stringify(replacing));
    }
    for (const name of FILE_FIELDS) {
      if (!shown.has(name)) continue;
      for (const file of files[name] ?? []) body.append(name, file);
    }
    try {
      let created: Created;
      if (existing.data) {
        created = await postForm<Created>(
          `/requests/${existing.data.id}/intake`,
          body,
          "PUT",
        );
      } else {
        body.append("request_type_code", type.code);
        body.append("entity", raisingFor);
        if (raisedFrom) body.append("raised_from", raisedFrom);
        created = await postForm<Created>("/requests/intake", body);
      }
      if (!existing.data && !raisedFrom) {
        submittedRef.current = true;
        try {
          await queueRef.current;
          await api(`/requests/drafts/${encodeURIComponent(type.code)}`, {
            method: "DELETE",
          });
        } catch {
          // The request is sent either way. A leftover draft is offered
          // again next time and can be started again from there.
        }
      }
      router.push(
        existing.data
          ? `/portal/status#request-${created.id}`
          : `/portal/submitted/${created.id}`,
      );
    } catch (error) {
      const problem = error instanceof ApiError ? error.problem : null;
      const fieldErrors = (problem?.field_errors ?? {}) as Record<
        string,
        string
      >;
      setErrors(fieldErrors);
      const elsewhere = Object.entries(fieldErrors)
        .filter(([name]) => !shown.has(name))
        .map(([, message]) => message);
      const message =
        problem?.message ??
        (error instanceof Error ? error.message : "The request was not sent.");
      setFormError([message, ...elsewhere].join(" "));
      if (Object.keys(fieldErrors).some((name) => shown.has(name))) {
        setReviewing(false);
        focusSummary.current = true;
      }
    } finally {
      setSending(false);
    }
  }

  function control(question: Question) {
    const value = answers[question.name];
    const invalid = Boolean(errors[question.name]);
    const common = {
      id: `intake-${question.name}`,
      "aria-invalid": invalid || undefined,
      "aria-describedby": invalid ? errorId(question.name) : undefined,
    };
    const text = typeof value === "string" ? value : "";
    switch (question.type) {
      case "choice":
      case "multi":
        return (
          <ChoiceGroup
            question={question}
            value={value}
            onChange={(v) => set(question.name, v)}
            invalid={invalid}
          />
        );
      case "counterparty":
      case "agreement":
        return (
          <CounterpartyPicker
            source={question.type}
            question={question}
            entity={raisingFor}
            value={text || question.default || ""}
            onChange={(v) => set(question.name, v)}
            names={names}
            remember={remember}
            invalid={invalid}
          />
        );
      case "file":
        return (
          <FilePicker
            question={question}
            files={files[question.name] ?? []}
            held={held.filter((file) => file.purpose === question.name)}
            replacing={replacing}
            onReplace={(id) => {
              setReplacing((current) =>
                current.includes(id)
                  ? current.filter((item) => item !== id)
                  : [...current, id],
              );
              set(question.name, "");
            }}
            onAdd={(added) => addFiles(question.name, added)}
            onRemove={(index) =>
              setFiles((current) => ({
                ...current,
                [question.name]: (current[question.name] ?? []).filter(
                  (_, i) => i !== index,
                ),
              }))
            }
            invalid={invalid}
          />
        );
      case "textarea":
        return (
          <Textarea
            {...common}
            rows={3}
            maxLength={form.limits.textarea}
            value={text}
            onChange={(event) => set(question.name, event.target.value)}
          />
        );
      case "number": {
        const unknown =
          question.unavailable && value === question.unavailable.value;
        return (
          <div className="space-y-2">
            <NumberInput
              {...common}
              value={unknown ? "" : text}
              disabled={Boolean(unknown)}
              onValueChange={(raw) => set(question.name, raw)}
            />
            {question.unavailable ? (
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={Boolean(unknown)}
                  onChange={() =>
                    set(
                      question.name,
                      unknown ? "" : question.unavailable!.value,
                    )
                  }
                  className="h-4 w-4 accent-[hsl(var(--brand))]"
                />
                {question.unavailable.label}
              </label>
            ) : null}
          </div>
        );
      }
      case "date": {
        const after = question.after ? answers[question.after] : undefined;
        const min =
          question.min === "today"
            ? localToday()
            : typeof after === "string"
              ? after
              : undefined;
        return (
          <input
            {...common}
            type="date"
            min={min}
            className={cn(inputClass, "h-10 w-full sm:w-56")}
            value={text}
            onChange={(event) => set(question.name, event.target.value)}
          />
        );
      }
      default: {
        const unknown =
          question.unavailable && value === question.unavailable.value;
        return (
          <div className="space-y-2">
            <input
              {...common}
              type={question.type === "email" ? "email" : "text"}
              maxLength={
                question.type === "email" ? form.limits.email : form.limits.text
              }
              className={cn(inputClass, "h-10 w-full")}
              value={unknown ? "" : text}
              disabled={Boolean(unknown)}
              onChange={(event) => set(question.name, event.target.value)}
            />
            {question.unavailable ? (
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={Boolean(unknown)}
                  onChange={() =>
                    set(
                      question.name,
                      unknown ? "" : question.unavailable!.value,
                    )
                  }
                  className="h-4 w-4 accent-[hsl(var(--brand))]"
                />
                {question.unavailable.label}
              </label>
            ) : null}
          </div>
        );
      }
    }
  }

  const sections = form.sections
    .map((section) => ({
      ...section,
      questions: questions.filter(
        (q) => q.section === section.key && shown.has(q.name),
      ),
    }))
    .filter((section) => section.questions.length > 0);
  const label = existing.data
    ? `Updating ${existing.data.reference}`
    : type.business_label;
  const templateLine =
    form.template_lines[type.code]?.[raisingFor] ?? type.description;

  if (reviewing) {
    return (
      <div className="space-y-6">
        <PageTitle
          title="Check your request"
          subtitle={`${label}. Nothing is sent until you submit.`}
        />
        <Card>
          <CardBody className="space-y-1 text-sm">
            <div>
              <span className="text-muted-foreground">Organisation: </span>
              {ENTITY_NAMES[raisingFor] ?? raisingFor}
            </div>
            <div>
              <span className="text-muted-foreground">Requester: </span>
              {me?.name} ({me?.email})
            </div>
          </CardBody>
        </Card>
        {sections.map((section, sectionIndex) => (
          <Card key={section.key}>
            <CardHeader
              title={`${sectionIndex + 1}. ${section.title}`}
              actions={
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setReviewing(false)}
                >
                  Change
                </Button>
              }
            />
            <CardBody>
              <dl className="divide-y text-sm">
                {section.questions.map((question, questionIndex) => {
                  const value =
                    question.type === "file"
                      ? undefined
                      : answerOf(question, answers);
                  const shownValue =
                    question.type === "file"
                      ? [
                          ...staying
                            .filter((f) => f.purpose === question.name)
                            .map((f) => f.filename),
                          ...(files[question.name] ?? []).map((f) => f.name),
                        ].join(", ")
                      : blank(value)
                        ? ""
                        : readable(question, value as AnswerValue, names);
                  return (
                    <div
                      key={question.name}
                      className="grid gap-1 py-2 sm:grid-cols-[minmax(0,2fr)_minmax(0,3fr)] sm:gap-4"
                    >
                      <dt className="text-muted-foreground">
                        <span className="mr-1.5 tabular-nums">
                          {sectionIndex + 1}.{questionIndex + 1}
                        </span>
                        {question.label}
                      </dt>
                      <dd className="whitespace-pre-wrap break-words">
                        {shownValue || "Not answered"}
                      </dd>
                    </div>
                  );
                })}
              </dl>
            </CardBody>
          </Card>
        ))}
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
          <Button variant="primary" onClick={submit} disabled={sending}>
            {sending
              ? "Sending"
              : existing.data
                ? existing.data.returned
                  ? "Resubmit to Legal"
                  : "Save changes"
                : "Submit to Legal"}
          </Button>
          <Button
            variant="default"
            onClick={() => setReviewing(false)}
            disabled={sending}
          >
            Back to the form
          </Button>
          {formError ? (
            <p role="alert" className="text-sm text-destructive">
              {formError}
            </p>
          ) : (
            <p className="text-sm text-muted-foreground">
              {existing.data
                ? "Legal is told what you changed. Your request number stays the same."
                : "A request number is created once Legal has your request."}
            </p>
          )}
        </div>
      </div>
    );
  }

  return (
    <form
      noValidate
      className="space-y-6"
      onBlur={() => {
        if (dirtyRef.current) void saveDraft();
      }}
      onSubmit={(event) => {
        event.preventDefault();
        if (check()) {
          setReviewing(true);
          globalThis.scrollTo({ top: 0 });
        }
      }}
    >
      <PageTitle title={label} subtitle={templateLine ?? undefined} />

      {raised.data ? (
        <Notice tone="info">
          <p>
            This starts a new request from {raised.data.reference}, which Legal
            closed. Your answers are copied. Attach the files again.
          </p>
        </Notice>
      ) : null}

      {draftNotice && !existing.data && !raisedFrom ? (
        <Notice tone="info">
          <p>You have a saved draft from {formatDateTime(draftNotice.updated_at)}.</p>
          <div className="mt-3 flex flex-wrap gap-2">
            <Button type="button" variant="primary" size="sm" onClick={continueDraft}>
              Continue the draft
            </Button>
            <Button type="button" size="sm" onClick={() => void startAgain()}>
              Start again
            </Button>
          </div>
        </Notice>
      ) : null}

      {!existing.data && !raisedFrom && draftStatus !== "idle" ? (
        <output className="block text-xs text-muted-foreground">
          {draftStatus === "saving"
            ? "Saving..."
            : draftStatus === "saved"
              ? `Draft saved at ${formatDateTime(draftSavedAt)}.`
              : "Draft not saved. Check your connection."}
        </output>
      ) : null}

      {Object.keys(errors).length > 0 ? (
        <div
          ref={summaryRef}
          tabIndex={-1}
          className="rounded-lg border border-destructive/30 bg-destructive/5 p-4 focus:outline-none"
        >
          <h2 className="text-sm font-semibold text-destructive">
            Some answers need attention
          </h2>
          <ul className="mt-2 space-y-1 text-sm">
            {questions
              .filter((question) => errors[question.name] && shown.has(question.name))
              .map((question) => (
                <li key={question.name}>
                  <button
                    type="button"
                    className="text-left text-destructive underline underline-offset-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                    onClick={() => focusField(question.name)}
                  >
                    {question.label}: {errors[question.name]}
                  </button>
                </li>
              ))}
            {Object.entries(errors)
              .filter(([name]) => !shown.has(name))
              .map(([name, message]) => (
                <li key={name}>{message}</li>
              ))}
          </ul>
        </div>
      ) : null}

      <Card>
        <CardHeader title="Which organisation is making this request?" />
        <CardBody>
          {existing.data || raisedFrom || entities.length <= 1 ? (
            <p className="text-sm text-muted-foreground">
              {ENTITY_NAMES[raisingFor] ?? raisingFor}
            </p>
          ) : (
            <div className="grid gap-2 sm:grid-cols-2">
              {entities.map((code) => (
                <label
                  key={code}
                  className={cn(
                    "flex cursor-pointer items-center gap-3 rounded-md border p-3 text-sm",
                    raisingFor === code
                      ? "border-heading bg-heading/[0.07]"
                      : "hover:bg-foreground/[0.04]",
                  )}
                >
                  <input
                    type="radio"
                    name="entity"
                    checked={raisingFor === code}
                    onChange={() => {
                      setRaisingFor(code);
                      setEntity(code);
                      set("existing_counterparty", "");
                      set("existing_contract", "");
                    }}
                    className="h-4 w-4 accent-[hsl(var(--brand))]"
                  />
                  {ENTITY_NAMES[code] ?? code}
                </label>
              ))}
            </div>
          )}
          <p className="mt-2 text-xs text-muted-foreground">
            Requested by {me?.name}, {me?.email}.
          </p>
        </CardBody>
      </Card>

      {sections.map((section, sectionIndex) => (
        <Card key={section.key} id={`intake-section-${section.key}`}>
          <CardHeader
            title={`${sectionIndex + 1}. ${section.title}`}
            subtitle={section.intent}
          />
          <CardBody className="space-y-5">
            {section.questions.map((question, questionIndex) => {
              const group = [
                "choice",
                "multi",
                "counterparty",
                "agreement",
                "file",
              ].includes(question.type);
              const Wrapper = group ? "fieldset" : "div";
              return (
                <Wrapper key={question.name} className="space-y-1.5">
                  {group ? (
                    <legend className="mb-1.5 text-sm font-medium">
                      <span className="mr-1.5 tabular-nums text-muted-foreground">
                        {sectionIndex + 1}.{questionIndex + 1}
                      </span>
                      {question.label}
                      {question.required ? (
                        <span className="ml-1.5 text-2xs text-muted-foreground">
                          required
                        </span>
                      ) : null}
                    </legend>
                  ) : (
                    <label
                      htmlFor={`intake-${question.name}`}
                      className="block text-sm font-medium"
                    >
                      <span className="mr-1.5 tabular-nums text-muted-foreground">
                        {sectionIndex + 1}.{questionIndex + 1}
                      </span>
                      {question.label}
                      {question.required ? (
                        <span className="ml-1.5 text-2xs text-muted-foreground">
                          required
                        </span>
                      ) : null}
                    </label>
                  )}
                  {question.help_text ? (
                    <p className="text-xs text-muted-foreground">
                      {question.help_text}
                    </p>
                  ) : null}
                  {control(question)}
                  {errors[question.name] ? (
                    <p
                      id={errorId(question.name)}
                      className="flex items-start gap-1 text-xs text-destructive"
                    >
                      <span aria-hidden>&#9888;</span>
                      <span>{errors[question.name]}</span>
                    </p>
                  ) : null}
                </Wrapper>
              );
            })}
          </CardBody>
        </Card>
      ))}

      <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
        <Button type="submit" variant="primary">
          {existing.data ? "Review your changes" : "Review your request"}
        </Button>
        <Button
          type="button"
          variant="default"
          onClick={() =>
            router.push(existing.data || raisedFrom ? "/portal/status" : "/portal")
          }
        >
          Cancel
        </Button>
        {formError ? (
          <p role="alert" className="text-sm text-destructive">
            {formError}
          </p>
        ) : null}
      </div>
    </form>
  );
}
