"use client";

import * as React from "react";

import {
  Button,
  Card,
  CardBody,
  CardHeader,
  Confirm,
  DataState,
  Field,
  Input,
  KeyValue,
  Modal,
  Notice,
  NumberInput,
  Select,
  Textarea,
} from "@/components/ui";
import { LoadLatest } from "@/components/app/load-latest";
import { ApiError, api } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import {
  BUDGET_STATUSES,
  CURRENCIES,
  PAYMENT_STRUCTURES,
  TAX_TREATMENTS,
  YES_NO_UNKNOWN,
  optionLabel,
  termsProblems,
  type MatterTerms,
  type Milestone,
  type TermsDraft,
} from "@/lib/terms";
import { formatDate } from "@/lib/utils";

function money(amount: string | null, currency: string): string {
  if (!amount) return "Not stated";
  const [whole, cents = "00"] = amount.split(".");
  return `${currency} ${Number(whole).toLocaleString("en-GB")}.${cents.padEnd(2, "0")}`;
}

function draftOf(terms: MatterTerms): TermsDraft {
  const { finance_reasons: _reasons, warnings: _warnings, ...draft } = terms;
  return { ...draft, milestones: draft.milestones.map((row) => ({ ...row })) };
}

function changesOf(before: TermsDraft, after: TermsDraft): Partial<TermsDraft> {
  const changes: Record<string, unknown> = {};
  for (const key of Object.keys(after) as (keyof TermsDraft)[]) {
    const was = JSON.stringify(before[key] ?? null);
    const now = after[key];
    const normal = typeof now === "string" && !now.trim() ? null : now;
    if (JSON.stringify(normal ?? null) !== was) changes[key] = normal;
  }
  return changes as Partial<TermsDraft>;
}

function ChoiceField({
  id,
  label,
  value,
  options,
  error,
  onChange,
}: Readonly<{
  id: string;
  label: string;
  value: string | null;
  options: readonly { value: string; label: string }[];
  error?: string;
  onChange: (value: string | null) => void;
}>) {
  return (
    <Field label={label} error={error}>
      <Select
        id={id}
        className="h-10"
        value={value ?? ""}
        aria-invalid={error ? true : undefined}
        onChange={(event) => onChange(event.target.value || null)}
      >
        <option value="">Not stated</option>
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </Select>
    </Field>
  );
}

function DateField({
  id,
  label,
  value,
  error,
  onChange,
}: Readonly<{
  id: string;
  label: string;
  value: string | null;
  error?: string;
  onChange: (value: string | null) => void;
}>) {
  return (
    <Field label={label} error={error}>
      <Input
        id={id}
        type="date"
        value={value ?? ""}
        aria-invalid={error ? true : undefined}
        onChange={(event) => onChange(event.target.value || null)}
      />
    </Field>
  );
}

function MilestoneRows({
  rows,
  currency,
  errors,
  onChange,
}: Readonly<{
  rows: Milestone[];
  currency: string;
  errors: Record<string, string>;
  onChange: (rows: Milestone[]) => void;
}>) {
  const update = (index: number, patch: Partial<Milestone>) =>
    onChange(rows.map((row, at) => (at === index ? { ...row, ...patch } : row)));

  return (
    <div className="space-y-3">
      <div className="flex items-baseline justify-between gap-3">
        <span className="text-sm font-medium">Milestones</span>
        <Button
          size="sm"
          type="button"
          onClick={() => onChange([...rows, { label: "", date: null, amount: null }])}
        >
          Add milestone
        </Button>
      </div>
      {errors.milestones ? <p className="text-xs text-destructive">{errors.milestones}</p> : null}
      {rows.length ? null : (
        <p className="text-xs text-muted-foreground">
          No structured milestones. Add one for each payment or delivery point with a date or amount.
        </p>
      )}
      {rows.map((row, index) => (
        <div
          key={`milestone-${index}`}
          className="grid gap-2 rounded-md border p-3 sm:grid-cols-[minmax(0,2fr)_minmax(0,1fr)_minmax(0,1fr)_auto]"
        >
          <Field label="Label" error={errors[`milestones.${index}.label`]}>
            <Input
              id={`terms-milestones.${index}.label`}
              value={row.label}
              aria-invalid={errors[`milestones.${index}.label`] ? true : undefined}
              onChange={(event) => update(index, { label: event.target.value })}
            />
          </Field>
          <Field label="Date" error={errors[`milestones.${index}.date`]}>
            <Input
              id={`terms-milestones.${index}.date`}
              type="date"
              value={row.date ?? ""}
              aria-invalid={errors[`milestones.${index}.date`] ? true : undefined}
              onChange={(event) => update(index, { date: event.target.value || null })}
            />
          </Field>
          <Field label={`Amount (${currency})`} error={errors[`milestones.${index}.amount`]}>
            <NumberInput
              id={`terms-milestones.${index}.amount`}
              value={row.amount ?? ""}
              aria-invalid={errors[`milestones.${index}.amount`] ? true : undefined}
              onValueChange={(raw) => update(index, { amount: raw || null })}
            />
          </Field>
          <div className="flex items-end">
            <Button
              size="sm"
              type="button"
              variant="destructive"
              onClick={() => onChange(rows.filter((_, at) => at !== index))}
            >
              Remove
            </Button>
          </div>
        </div>
      ))}
    </div>
  );
}

function TermsForm({
  initial,
  path,
  revision,
  onLoadLatest,
  open,
  onClose,
  onSaved,
}: Readonly<{
  initial: MatterTerms;
  path: string;
  revision?: number;
  onLoadLatest?: () => void;
  open: boolean;
  onClose: () => void;
  onSaved: () => void;
}>) {
  const start = React.useMemo(() => draftOf(initial), [initial]);
  const [draft, setDraft] = React.useState<TermsDraft>(start);
  const [errors, setErrors] = React.useState<Record<string, string>>({});
  const [formError, setFormError] = React.useState<string | null>(null);
  const [warnings, setWarnings] = React.useState<string[] | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [refused, setRefused] = React.useState<ApiError | null>(null);

  React.useEffect(() => {
    if (open) {
      setDraft(draftOf(initial));
      setErrors({});
      setFormError(null);
      setWarnings(null);
      setRefused(null);
    }
  }, [open, initial]);

  const set = <K extends keyof TermsDraft>(key: K, value: TermsDraft[K]) =>
    setDraft((current) => ({ ...current, [key]: value }));

  const focusFirst = (problems: Record<string, string>) => {
    const first = Object.keys(problems)[0];
    if (first) globalThis.document?.getElementById(`terms-${first}`)?.focus();
  };

  const save = async (acknowledge: boolean) => {
    const problems = termsProblems(draft);
    setErrors(problems);
    if (Object.keys(problems).length) {
      setFormError("Correct the fields marked in red, then save again.");
      focusFirst(problems);
      return;
    }
    const changes = changesOf(start, draft);
    if (!Object.keys(changes).length) {
      onClose();
      return;
    }
    setBusy(true);
    setFormError(null);
    setRefused(null);
    try {
      await api<MatterTerms>(path, {
        method: "PATCH",
        body: { ...changes, revision, acknowledge_warnings: acknowledge },
      });
      setWarnings(null);
      onSaved();
      onClose();
    } catch (caught) {
      const error = caught instanceof ApiError ? caught : null;
      setRefused(error);
      if (error?.problem.code === "warnings_not_acknowledged") {
        setWarnings(error.problem.warnings ?? []);
      } else {
        setWarnings(null);
        setErrors(error?.fieldErrors ?? {});
        setFormError(error?.message ?? "The values could not be saved.");
        focusFirst(error?.fieldErrors ?? {});
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <Modal
        open={open && warnings === null}
        title="Dates, value and payment"
        subtitle="Legal's working copy. The requester's original answers are kept as given."
        width="lg"
        onClose={onClose}
        footer={
          <div className="flex w-full flex-wrap items-center justify-end gap-3">
            {formError ? (
              <span role="alert" className="mr-auto text-sm text-destructive">
                {formError}
              </span>
            ) : null}
            <LoadLatest error={refused} onLoad={onLoadLatest} />
            <Button type="button" onClick={onClose}>
              Cancel
            </Button>
            <Button type="button" variant="primary" loading={busy} onClick={() => void save(false)}>
              Save changes
            </Button>
          </div>
        }
      >
        <div className="space-y-5">
          <div className="grid gap-3 sm:grid-cols-2">
            <DateField
              id="terms-requested_completion_date"
              label="Requested Legal completion date"
              value={draft.requested_completion_date}
              error={errors.requested_completion_date}
              onChange={(value) => set("requested_completion_date", value)}
            />
            <DateField
              id="terms-counterparty_deadline"
              label="Counterparty deadline"
              value={draft.counterparty_deadline}
              error={errors.counterparty_deadline}
              onChange={(value) => set("counterparty_deadline", value)}
            />
            <DateField
              id="terms-start_date"
              label="Start date"
              value={draft.start_date}
              error={errors.start_date}
              onChange={(value) => set("start_date", value)}
            />
            <DateField
              id="terms-end_date"
              label="End date"
              value={draft.end_date}
              error={errors.end_date}
              onChange={(value) => set("end_date", value)}
            />
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Contract value" error={errors.value_amount}>
              <NumberInput
                id="terms-value_amount"
                value={draft.value_amount ?? ""}
                aria-invalid={errors.value_amount ? true : undefined}
                onValueChange={(raw) => set("value_amount", raw || null)}
              />
            </Field>
            <ChoiceField
              id="terms-value_currency"
              label="Currency"
              value={draft.value_currency}
              options={CURRENCIES}
              error={errors.value_currency}
              onChange={(value) => set("value_currency", value ?? "NGN")}
            />
            <ChoiceField
              id="terms-tax_treatment"
              label="Tax treatment"
              value={draft.tax_treatment}
              options={TAX_TREATMENTS}
              error={errors.tax_treatment}
              onChange={(value) => set("tax_treatment", value)}
            />
            <ChoiceField
              id="terms-payment_structure"
              label="Payment structure"
              value={draft.payment_structure}
              options={PAYMENT_STRUCTURES}
              error={errors.payment_structure}
              onChange={(value) => set("payment_structure", value)}
            />
            <ChoiceField
              id="terms-payment_on_acceptance"
              label="Payment depends on acceptance"
              value={draft.payment_on_acceptance}
              options={YES_NO_UNKNOWN}
              error={errors.payment_on_acceptance}
              onChange={(value) => set("payment_on_acceptance", value)}
            />
            <ChoiceField
              id="terms-finance_budget_status"
              label="Finance budget confirmed"
              value={draft.finance_budget_status}
              options={BUDGET_STATUSES}
              error={errors.finance_budget_status}
              onChange={(value) => set("finance_budget_status", value)}
            />
            <ChoiceField
              id="terms-purchase_order_required"
              label="Purchase order required"
              value={draft.purchase_order_required}
              options={YES_NO_UNKNOWN}
              error={errors.purchase_order_required}
              onChange={(value) => set("purchase_order_required", value)}
            />
          </div>

          <Field label="Payment schedule" error={errors.payment_schedule}>
            <Textarea
              id="terms-payment_schedule"
              rows={3}
              value={draft.payment_schedule ?? ""}
              aria-invalid={errors.payment_schedule ? true : undefined}
              onChange={(event) => set("payment_schedule", event.target.value)}
            />
          </Field>
          <Field label="Milestones as the requester described them" error={errors.milestones_note}>
            <Textarea
              id="terms-milestones_note"
              rows={2}
              value={draft.milestones_note ?? ""}
              aria-invalid={errors.milestones_note ? true : undefined}
              onChange={(event) => set("milestones_note", event.target.value)}
            />
          </Field>

          <MilestoneRows
            rows={draft.milestones}
            currency={draft.value_currency}
            errors={errors}
            onChange={(rows) => set("milestones", rows)}
          />
        </div>
      </Modal>
      <Confirm
        open={open && warnings !== null}
        title="Save with this warning?"
        detail={
          <div className="space-y-2">
            {(warnings ?? []).map((line) => (
              <p key={line}>{line}</p>
            ))}
            <p className="text-muted-foreground">
              This does not stop the save. Saving records that you saw the warning.
            </p>
          </div>
        }
        confirmLabel="Save anyway"
        busy={busy}
        onCancel={() => setWarnings(null)}
        onConfirm={() => void save(true)}
      />
    </>
  );
}

function MilestoneSummary({ terms }: Readonly<{ terms: MatterTerms }>) {
  if (terms.milestones.length) {
    return (
      <ul className="space-y-1 border-t pt-3 text-sm">
        {terms.milestones.map((row, index) => (
          <li key={`${row.label}-${index}`} className="flex justify-between gap-3">
            <span>
              {row.label}
              {row.date ? (
                <span className="text-muted-foreground"> · {formatDate(row.date)}</span>
              ) : null}
            </span>
            <span className="tabular-nums">
              {row.amount ? money(row.amount, terms.value_currency) : ""}
            </span>
          </li>
        ))}
      </ul>
    );
  }
  if (!terms.milestones_note) return null;
  return (
    <p className="border-t pt-3 text-sm text-muted-foreground">
      Milestones as described: {terms.milestones_note}
    </p>
  );
}

export function TermsPanel({
  path,
  canEdit,
  subtitle,
  onSaved,
  revision,
  onLoadLatest,
}: Readonly<{
  path: string;
  canEdit: boolean;
  subtitle: string;
  onSaved?: () => void;
  revision?: number;
  onLoadLatest?: () => void;
}>) {
  const terms = useApi<MatterTerms>(path, [path]);
  const [editing, setEditing] = React.useState(false);

  return (
    <Card>
      <CardHeader
        title="Dates, value and payment"
        subtitle={subtitle}
        actions={
          canEdit && terms.data ? (
            <Button size="sm" onClick={() => setEditing(true)}>
              Edit dates and money
            </Button>
          ) : null
        }
      />
      <CardBody className="space-y-4">
        <DataState
          loading={terms.loading}
          errorMessage={terms.error?.message}
          errorTitle="The terms could not be loaded"
          isEmpty={!terms.data}
        >
          {terms.data ? (
            <>
              <KeyValue
                rows={[
                  ["Requested completion", formatDate(terms.data.requested_completion_date)],
                  ["Counterparty deadline", formatDate(terms.data.counterparty_deadline)],
                  ["Start", formatDate(terms.data.start_date)],
                  ["End", formatDate(terms.data.end_date)],
                  ["Contract value", money(terms.data.value_amount, terms.data.value_currency)],
                  ["Tax", optionLabel(TAX_TREATMENTS, terms.data.tax_treatment)],
                  ["Payment", optionLabel(PAYMENT_STRUCTURES, terms.data.payment_structure)],
                  ["Paid on acceptance", optionLabel(YES_NO_UNKNOWN, terms.data.payment_on_acceptance)],
                  ["Budget confirmed", optionLabel(BUDGET_STATUSES, terms.data.finance_budget_status)],
                  ["Purchase order", optionLabel(YES_NO_UNKNOWN, terms.data.purchase_order_required)],
                  ["Payment schedule", terms.data.payment_schedule ?? "Not stated"],
                ]}
              />
              <MilestoneSummary terms={terms.data} />
              {terms.data.warnings.map((line) => (
                <Notice key={line} tone="warn" title="Milestones and value differ">
                  {line}
                </Notice>
              ))}
              {terms.data.finance_reasons.length ? (
                <Notice tone="info" title="Finance confirms the money">
                  <ul className="list-disc space-y-0.5 pl-4">
                    {terms.data.finance_reasons.map((line) => (
                      <li key={line}>{line}</li>
                    ))}
                  </ul>
                </Notice>
              ) : (
                <p className="text-xs text-muted-foreground">
                  No Finance trigger applies, so an approval chain will not include Finance.
                </p>
              )}
            </>
          ) : null}
        </DataState>
      </CardBody>
      {terms.data ? (
        <TermsForm
          initial={terms.data}
          path={path}
          revision={revision}
          onLoadLatest={onLoadLatest}
          open={editing}
          onClose={() => setEditing(false)}
          onSaved={() => {
            terms.reload();
            onSaved?.();
          }}
        />
      ) : null}
    </Card>
  );
}
