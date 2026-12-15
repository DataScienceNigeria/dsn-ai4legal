"use client";

import * as React from "react";

import {
  Button,
  Card,
  CardBody,
  Confirm,
  Field,
  Modal,
  Mono,
  Notice,
  Pill,
  Textarea,
} from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { useAction, useApi } from "@/lib/hooks";
import type { RequestStatus, RequestedChange } from "@/lib/types-status";
import { formatDateTime } from "@/lib/utils";

const MIN_TEXT_LENGTH = 10;
const MAX_TEXT_LENGTH = 2000;

function textError(value: string): string | undefined {
  const length = value.trim().length;
  if (length < MIN_TEXT_LENGTH || length > MAX_TEXT_LENGTH) {
    return `Write between ${MIN_TEXT_LENGTH} and ${MAX_TEXT_LENGTH} characters.`;
  }
  return undefined;
}

function serverFieldError(error: unknown, field: string): string | undefined {
  if (!(error instanceof ApiError)) return undefined;
  return error.fieldErrors[field];
}

function isConflict(error: unknown): boolean {
  return error instanceof ApiError && error.status === 409;
}

function CharacterCount({ value }: Readonly<{ value: string }>) {
  return (
    <div className="mt-1 text-right text-xs text-muted-foreground">
      {`${value.trim().length} of ${MAX_TEXT_LENGTH}`}
    </div>
  );
}

function ChangeStatusPill({ change }: Readonly<{ change: RequestedChange }>) {
  if (change.status === "pending") return <Pill tone="warn">Waiting for Legal</Pill>;
  if (change.status === "applied") return <Pill tone="good">Applied</Pill>;
  if (change.status === "declined") return <Pill tone="bad">Declined</Pill>;
  return <Pill tone="neutral">Withdrawn</Pill>;
}

function ChangeTexts({ change }: Readonly<{ change: RequestedChange }>) {
  return (
    <>
      <div>
        <div className="text-xs font-medium text-muted-foreground">
          What should change
        </div>
        <p className="mt-1 whitespace-pre-wrap break-words text-sm">
          {change.proposed_change}
        </p>
      </div>
      <div>
        <div className="text-xs font-medium text-muted-foreground">Why</div>
        <p className="mt-1 whitespace-pre-wrap break-words text-sm text-muted-foreground">
          {change.reason}
        </p>
      </div>
      {change.response ? (
        <div>
          <div className="text-xs font-medium text-muted-foreground">
            Legal&rsquo;s response
          </div>
          <p className="mt-1 whitespace-pre-wrap break-words text-sm">
            {change.response}
          </p>
        </div>
      ) : null}
    </>
  );
}

function RequesterChangeItem({
  requestId,
  change,
  onChanged,
}: Readonly<{
  requestId: string;
  change: RequestedChange;
  onChanged: () => void;
}>) {
  const [confirmingWithdraw, setConfirmingWithdraw] = React.useState(false);

  const withdraw = useAction(async () => {
    try {
      await api<RequestedChange>(
        `/requests/${requestId}/changes/${change.id}/withdraw`,
        { method: "POST" },
      );
    } catch (exception) {
      setConfirmingWithdraw(false);
      if (isConflict(exception)) onChanged();
      throw exception;
    }
    setConfirmingWithdraw(false);
    onChanged();
  });

  function openWithdraw() {
    withdraw.clearError();
    setConfirmingWithdraw(true);
  }

  function cancelWithdraw() {
    setConfirmingWithdraw(false);
    withdraw.clearError();
  }

  return (
    <div className="space-y-2 rounded-md border p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Mono>{change.reference}</Mono>
        <ChangeStatusPill change={change} />
      </div>
      <ChangeTexts change={change} />
      <div className="text-xs text-muted-foreground">
        {formatDateTime(change.created_at)}
      </div>
      {change.hold ? (
        <p className="text-sm">
          {change.hold === "finished"
            ? "The agreement was signed or finished before Legal decided this, so it does not include this change."
            : "The agreement is already out for signature. It may still be signed as it is unless Legal cancels that."}
        </p>
      ) : null}
      {change.status === "pending" || withdraw.error ? (
        <div className="flex flex-wrap items-center gap-2">
          {change.status === "pending" ? (
            <Button size="sm" variant="destructive" onClick={openWithdraw}>
              Withdraw
            </Button>
          ) : null}
          {withdraw.error ? (
            <span role="alert" className="text-xs text-destructive">
              {withdraw.error.message}
            </span>
          ) : null}
        </div>
      ) : null}
      <Confirm
        open={confirmingWithdraw}
        title="Withdraw this change request?"
        detail={`Withdraw ${change.reference}? Legal will no longer act on it, and it stays in the history.`}
        confirmLabel="Withdraw"
        destructive
        busy={withdraw.busy}
        onCancel={cancelWithdraw}
        onConfirm={() => {
          if (!withdraw.busy) void withdraw.run();
        }}
      />
    </div>
  );
}

export function RequesterChanges({
  request,
  onChanged,
}: Readonly<{ request: RequestStatus; onChanged: () => void }>) {
  const [open, setOpen] = React.useState(false);
  const [proposedChange, setProposedChange] = React.useState("");
  const [reason, setReason] = React.useState("");
  const [errors, setErrors] = React.useState<{
    proposed_change?: string;
    reason?: string;
  }>({});
  const proposedRef = React.useRef<HTMLTextAreaElement>(null);
  const reasonRef = React.useRef<HTMLTextAreaElement>(null);

  const send = useAction(async () => {
    const nextErrors = {
      proposed_change: textError(proposedChange),
      reason: textError(reason),
    };
    setErrors(nextErrors);
    if (nextErrors.proposed_change || nextErrors.reason) {
      (nextErrors.proposed_change ? proposedRef : reasonRef).current?.focus();
      return;
    }
    try {
      await api<RequestedChange>(`/requests/${request.id}/changes`, {
        method: "POST",
        body: {
          proposed_change: proposedChange.trim(),
          reason: reason.trim(),
        },
      });
    } catch (exception) {
      const fromServer = {
        proposed_change: serverFieldError(exception, "proposed_change"),
        reason: serverFieldError(exception, "reason"),
      };
      if (fromServer.proposed_change || fromServer.reason) {
        setErrors(fromServer);
        (fromServer.proposed_change ? proposedRef : reasonRef).current?.focus();
      }
      if (isConflict(exception)) onChanged();
      throw exception;
    }
    setProposedChange("");
    setReason("");
    setErrors({});
    setOpen(false);
    onChanged();
  });

  const serverFields = send.error?.fieldErrors ?? {};
  const hasServerFieldError = Boolean(
    serverFields.proposed_change || serverFields.reason,
  );

  function openDialog() {
    setErrors({});
    send.clearError();
    setProposedChange("");
    setReason("");
    setOpen(true);
  }

  function closeDialog() {
    if (send.busy) return;
    setOpen(false);
  }

  function submit() {
    if (send.busy) return;
    void send.run();
  }

  const changes = [...(request.changes ?? [])].sort(
    (a, b) =>
      new Date(b.created_at).getTime() - new Date(a.created_at).getTime(),
  );

  if (!open && !request.can_request_change && changes.length === 0) return null;

  const [newest, ...older] = changes;

  return (
    <div className="space-y-3">
      {request.can_request_change ? (
        <div className="flex flex-wrap items-center gap-3">
          <Button size="sm" onClick={openDialog}>
            Request a change
          </Button>
          <p className="text-xs text-muted-foreground">
            Legal is working on this, so changes go to the lawyer handling it.
          </p>
        </div>
      ) : null}

      {changes.length ? (
        <div className="space-y-3">
          {newest ? (
            <RequesterChangeItem
              key={newest.id}
              requestId={request.id}
              change={newest}
              onChanged={onChanged}
            />
          ) : null}
          {older.length ? (
            <details>
              <summary className="cursor-pointer text-sm font-medium">
                Earlier changes
              </summary>
              <div className="mt-3 space-y-3">
                {older.map((change) => (
                  <RequesterChangeItem
                    key={change.id}
                    requestId={request.id}
                    change={change}
                    onChanged={onChanged}
                  />
                ))}
              </div>
            </details>
          ) : null}
        </div>
      ) : null}

      <Modal
        open={open}
        title="Request a change"
        subtitle={`For ${request.reference}. Your original request stays as it was.`}
        onClose={closeDialog}
        footer={
          <>
            {send.error && !hasServerFieldError ? (
              <span
                role="alert"
                className="mr-auto text-xs text-destructive"
              >
                {send.error.message}
              </span>
            ) : null}
            <Button onClick={closeDialog} disabled={send.busy}>
              Cancel
            </Button>
            <Button
              variant="primary"
              loading={send.busy}
              onClick={submit}
            >
              Send to Legal
            </Button>
          </>
        }
      >
        {request.out_for_signature ? (
          <Notice tone="warn" title="Already out for signature">
            Legal has to cancel the signature request before anything can change,
            so the agreement may still be signed as it is.
          </Notice>
        ) : null}
        <Field
          label="What should change?"
          required
          error={errors.proposed_change}
        >
          <Textarea
            ref={proposedRef}
            value={proposedChange}
            aria-invalid={Boolean(errors.proposed_change)}
            onChange={(event) => {
              setProposedChange(event.target.value);
              if (errors.proposed_change) {
                setErrors((previous) => ({
                  ...previous,
                  proposed_change: undefined,
                }));
              }
            }}
          />
          <CharacterCount value={proposedChange} />
        </Field>
        <Field
          label="Why is the change needed?"
          required
          error={errors.reason}
        >
          <Textarea
            ref={reasonRef}
            value={reason}
            aria-invalid={Boolean(errors.reason)}
            onChange={(event) => {
              setReason(event.target.value);
              if (errors.reason) {
                setErrors((previous) => ({
                  ...previous,
                  reason: undefined,
                }));
              }
            }}
          />
          <CharacterCount value={reason} />
        </Field>
      </Modal>
    </div>
  );
}

function PendingChange({
  matterId,
  change,
  canDecide,
  onDecided,
  onConflict,
}: Readonly<{
  matterId: string;
  change: RequestedChange;
  canDecide: boolean;
  onDecided: () => void;
  onConflict: (message: string) => void;
}>) {
  const [deciding, setDeciding] = React.useState<
    "applied" | "declined" | null
  >(null);
  const [response, setResponse] = React.useState("");
  const [errors, setErrors] = React.useState<{ response?: string }>({});
  const responseRef = React.useRef<HTMLTextAreaElement>(null);

  const decide = useAction(async () => {
    if (!deciding) return;
    const responseError = textError(response);
    const nextErrors = { response: responseError };
    setErrors(nextErrors);
    if (responseError) {
      responseRef.current?.focus();
      return;
    }
    try {
      await api<RequestedChange>(
        `/matters/${matterId}/requested-changes/${change.id}/decision`,
        {
          method: "POST",
          body: { decision: deciding, response: response.trim() },
        },
      );
    } catch (exception) {
      const fromServer = {
        response: serverFieldError(exception, "response"),
      };
      if (fromServer.response) {
        setErrors(fromServer);
        responseRef.current?.focus();
      }
      if (exception instanceof ApiError && isConflict(exception))
        onConflict(exception.message);
      throw exception;
    }
    setResponse("");
    setErrors({});
    setDeciding(null);
    onDecided();
  });

  const serverFields = decide.error?.fieldErrors ?? {};
  const hasServerFieldError = Boolean(serverFields.response);

  function openDecision(decision: "applied" | "declined") {
    setDeciding(decision);
    setResponse("");
    setErrors({});
    decide.clearError();
  }

  function closeDecision() {
    if (decide.busy) return;
    setDeciding(null);
  }

  function submit() {
    if (decide.busy) return;
    void decide.run();
  }

  const declined = deciding === "declined";

  return (
    <Card
      id={`change-${change.id}`}
      className="scroll-mt-24 border-warning/50"
    >
      <CardBody className="space-y-3">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="text-base font-semibold">
            The requester asked for a change
          </div>
          <ChangeStatusPill change={change} />
        </div>
        <p className="text-sm text-muted-foreground">
          {change.requested_by_name ? (
            <span>{change.requested_by_name}</span>
          ) : (
            <span>The requester</span>
          )}{" "}
          asked for this on <span>{formatDateTime(change.created_at)}</span>
        </p>
        <ChangeTexts change={change} />
        <p className="text-sm">
          {change.hold === "finished"
            ? "The agreement is signed or finished, so this can no longer be applied. Decline it and tell the requester what to do instead."
            : change.hold === "out_for_signature"
              ? "The agreement is already out for signature and can still be signed without this change. Cancel the signature request on the Signature tab before applying it, or decline it."
              : "Nothing can be sent for signature until this is applied or declined."}
        </p>
        {canDecide ? (
          <div className="flex flex-wrap items-center gap-2">
            {change.hold ? null : (
              <Button variant="primary" onClick={() => openDecision("applied")}>
                Mark as applied
              </Button>
            )}
            <Button
              variant="destructive"
              onClick={() => openDecision("declined")}
            >
              Decline
            </Button>
          </div>
        ) : (
          <p className="text-sm text-muted-foreground">
            Only the lawyer assigned to this matter or the Head of Legal can
            decide this.
          </p>
        )}
      </CardBody>

      <Modal
        open={deciding !== null}
        title={declined ? "Decline this change request" : "Mark as applied"}
        subtitle={change.reference}
        onClose={closeDecision}
        footer={
          <>
            {decide.error && !hasServerFieldError ? (
              <span
                role="alert"
                className="mr-auto text-xs text-destructive"
              >
                {decide.error.message}
              </span>
            ) : null}
            <Button onClick={closeDecision} disabled={decide.busy}>
              Cancel
            </Button>
            <Button
              variant={declined ? "destructive" : "primary"}
              loading={decide.busy}
              onClick={submit}
            >
              {declined ? "Decline" : "Mark as applied"}
            </Button>
          </>
        }
      >
        <Field
          label={declined ? "Why is this declined?" : "What did you change?"}
          required
          hint={
            declined
              ? "The requester is sent this wording."
              : "Make the change on this matter first. This does not change anything by itself. The requester is sent this wording."
          }
          error={errors.response}
        >
          <Textarea
            ref={responseRef}
            value={response}
            aria-invalid={Boolean(errors.response)}
            onChange={(event) => {
              setResponse(event.target.value);
              if (errors.response) {
                setErrors((previous) => ({
                  ...previous,
                  response: undefined,
                }));
              }
            }}
          />
          <CharacterCount value={response} />
        </Field>
      </Modal>
    </Card>
  );
}

function EarlierChange({ change }: Readonly<{ change: RequestedChange }>) {
  return (
    <div className="space-y-2 rounded-md border p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Mono>{change.reference}</Mono>
        <ChangeStatusPill change={change} />
      </div>
      <ChangeTexts change={change} />
      <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground">
        {change.decided_by_name ? (
          <span>
            Decided by <span>{change.decided_by_name}</span>
          </span>
        ) : null}
        {change.decided_at ? (
          <span>{formatDateTime(change.decided_at)}</span>
        ) : null}
      </div>
    </div>
  );
}

export function MatterRequestedChanges({
  matterId,
  canDecide,
  onDecided,
}: Readonly<{
  matterId: string;
  canDecide: boolean;
  onDecided: () => void;
}>) {
  const { data, error, reload } = useApi<RequestedChange[]>(
    `/matters/${matterId}/requested-changes`,
    [matterId],
  );

  React.useEffect(() => {
    if (!data) return;
    const hash = globalThis.location?.hash ?? "";
    if (!hash) return;
    const target = hash.slice(1);
    const pending = data.find(
      (change) =>
        change.status === "pending" &&
        (`change-${change.id}` === target || change.id === target),
    );
    if (!pending) return;
    document
      .getElementById(`change-${pending.id}`)
      ?.scrollIntoView?.({ block: "start" });
  }, [data]);

  const [conflict, setConflict] = React.useState<{
    id: string;
    message: string;
  } | null>(null);

  function handleDecided() {
    setConflict(null);
    reload();
    onDecided();
  }

  if (!data) {
    if (error) {
      return (
        <p role="alert" className="text-sm text-destructive">
          The requester&rsquo;s change requests could not be loaded. {error.message}
        </p>
      );
    }
    return null;
  }

  if (data.length === 0) return null;

  const pending = data.filter((change) => change.status === "pending");
  const earlier = data.filter((change) => change.status !== "pending");

  return (
    <div className="space-y-4">
      {pending.map((change) => (
        <PendingChange
          key={change.id}
          matterId={matterId}
          change={change}
          canDecide={canDecide}
          onDecided={handleDecided}
          onConflict={(message) => {
            setConflict({ id: change.id, message });
            reload();
          }}
        />
      ))}
      {conflict && !pending.some((change) => change.id === conflict.id) ? (
        <p role="alert" className="text-sm text-destructive">
          {conflict.message} The latest status is shown below.
        </p>
      ) : null}
      {earlier.length ? (
        <details className="rounded-lg border bg-card px-4 py-3 sm:px-5">
          <summary className="cursor-pointer text-sm font-medium">
            {`Earlier change requests (${earlier.length})`}
          </summary>
          <div className="mt-3 space-y-3">
            {earlier.map((change) => (
              <EarlierChange key={change.id} change={change} />
            ))}
          </div>
        </details>
      ) : null}
    </div>
  );
}
