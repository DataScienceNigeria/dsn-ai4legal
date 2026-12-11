"use client";

import { useRouter } from "next/navigation";
import * as React from "react";

import { SignInHero } from "@/components/app/sign-in-hero";
import { Button, Card, CardBody, Input, Notice, PasswordInput } from "@/components/ui";
import { ApiError } from "@/lib/api";
import {
  CODE_LIMIT,
  codeProblem,
  confirmSignInEnrolment,
  emailProblem,
  passwordProblem,
  signIn,
  startSignInEnrolment,
  type SignInEnrolment,
} from "@/lib/auth";
import { useQueryParams } from "@/lib/hooks";
import { cn } from "@/lib/utils";

/* The demonstration accounts share one password that is in the repository, so
   they belong to the development build and nowhere else. Next decides this at
   build time, which keeps the list and the prefilled credentials out of the
   production bundle rather than merely hidden in it. */
const DEMONSTRATION = process.env.NODE_ENV !== "production";

const DEMO_GROUPS: ReadonlyArray<{
  title: string;
  accounts: ReadonlyArray<{ email: string; role: string }>;
}> = [
  {
    title: "Legal team",
    accounts: [
      { email: "adaeze.okafor@dsn.example", role: "Head of Legal, sees both entities" },
      { email: "ifeoma.chukwu@dsn.example", role: "Legal Associate, both entities" },
      { email: "chidi.nwosu@dsn.example", role: "Legal Associate, DSN only" },
    ],
  },
  {
    title: "Requesters and approvers",
    accounts: [
      { email: "tunde.bakare@dsn.example", role: "Requester, the portal" },
      { email: "ngozi.adeyemi@dsn.example", role: "Department lead, the portal" },
      { email: "segun.lawal@dsn.example", role: "Requester and management" },
      { email: "bola.adeniyi@dsn.example", role: "Finance, confirms the money" },
      { email: "kelechi.umeh@dsn.example", role: "Procurement, confirms the process" },
      { email: "chioma.nwankwo@dsn.example", role: "Management, reads outcomes" },
    ],
  },
  {
    title: "Oversight and outside access",
    accounts: [
      { email: "olumide.fashola@chambers.example", role: "External counsel, sees only what it is sent" },
      { email: "yusuf.danjuma@dsn.example", role: "Auditor, reads evidence" },
      { email: "emeka.obi@dsn.example", role: "AI and platform administrator" },
    ],
  },
];

const personName = (email: string) =>
  email
    .split("@")[0]
    .split(".")
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");

const initials = (email: string) =>
  email
    .split("@")[0]
    .split(".")
    .map((part) => part.charAt(0).toUpperCase())
    .join("");

type Step = "credentials" | "enrol" | "codes";
type Errors = { email?: string; password?: string; code?: string };

function message(exception: unknown): string {
  return exception instanceof ApiError ? exception.message : "The sign-in service could not be reached.";
}

function FieldRow({
  id,
  label,
  hint,
  error,
  children,
}: Readonly<{
  id: string;
  label: string;
  hint?: string;
  error?: string;
  children: React.ReactNode;
}>) {
  return (
    <div>
      <div className="mb-1.5 flex flex-wrap items-baseline gap-1.5">
        <label htmlFor={id} className="text-sm font-medium">
          {label}
        </label>
        <span className="text-2xs text-muted-foreground">required</span>
      </div>
      {children}
      {hint && !error ? (
        <div id={`${id}-hint`} className="mt-1 text-xs text-muted-foreground">
          {hint}
        </div>
      ) : null}
      {error ? (
        <div id={`${id}-error`} role="alert" className="mt-1 flex items-start gap-1 text-xs text-destructive">
          <span aria-hidden>&#9888;</span>
          <span>{error}</span>
        </div>
      ) : null}
    </div>
  );
}

function describedBy(id: string, error?: string, hint?: boolean): string | undefined {
  if (error) return `${id}-error`;
  return hint ? `${id}-hint` : undefined;
}

function FormError({ id, text }: Readonly<{ id: string; text: string | null }>) {
  if (!text) return null;
  return (
    <div id={id} role="alert" className="flex items-start gap-1.5 text-sm text-destructive">
      <span aria-hidden>&#9888;</span>
      <span>{text}</span>
    </div>
  );
}

export default function SignIn() {
  const router = useRouter();
  // Arriving here because a session lapsed is not the same as choosing to
  // sign in, and saying so is the difference between an explanation and a
  // form that appeared for no reason.
  const expired = useQueryParams().get("expired") === "1";
  const [email, setEmail] = React.useState(DEMONSTRATION ? "adaeze.okafor@dsn.example" : "");
  const [password, setPassword] = React.useState(DEMONSTRATION ? "Lop-Demo-2026" : "");
  const [code, setCode] = React.useState("");
  const [needsCode, setNeedsCode] = React.useState(false);
  const [errors, setErrors] = React.useState<Errors>({});
  const [formError, setFormError] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);

  const [step, setStep] = React.useState<Step>("credentials");
  const [enrolmentToken, setEnrolmentToken] = React.useState<string | null>(null);
  const [enrolment, setEnrolment] = React.useState<SignInEnrolment | null>(null);
  const [destination, setDestination] = React.useState("/workspace");
  const [enrolCode, setEnrolCode] = React.useState("");

  const [focusTarget, setFocusTarget] = React.useState<string | null>(null);
  React.useEffect(() => {
    if (!focusTarget) return;
    document.getElementById(focusTarget)?.focus();
    setFocusTarget(null);
  }, [focusTarget]);

  function resetToCredentials(text: string | null) {
    setStep("credentials");
    setEnrolmentToken(null);
    setEnrolment(null);
    setEnrolCode("");
    setCode("");
    setNeedsCode(false);
    setErrors({});
    setFormError(text);
    setFocusTarget("sign-in-password");
  }

  async function beginEnrolment(token: string, restart = false) {
    setEnrolmentToken(token);
    const started = await startSignInEnrolment(token, restart);
    setEnrolment(started);
    setEnrolCode("");
    setStep("enrol");
    setFocusTarget("sign-in-enrol-code");
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    const found: Errors = {};
    const emailError = emailProblem(email);
    const passwordError = passwordProblem(password);
    if (emailError) found.email = emailError;
    if (passwordError) found.password = passwordError;
    if (needsCode) {
      const codeError = codeProblem(code, true);
      if (codeError) found.code = codeError;
    }
    setErrors(found);
    setFormError(null);
    if (found.email) return setFocusTarget("sign-in-email");
    if (found.password) return setFocusTarget("sign-in-password");
    if (found.code) return setFocusTarget("sign-in-code");

    setBusy(true);
    try {
      const outcome = await signIn(email, password, needsCode ? code : undefined);
      if (outcome.kind === "session") {
        router.replace(outcome.destination);
        return;
      }
      await beginEnrolment(outcome.token);
    } catch (exception) {
      // A missing second factor is not a failed sign-in. The form asks for
      // the code and keeps everything already typed.
      if (exception instanceof ApiError && exception.fieldErrors.code) {
        setNeedsCode(true);
        setErrors({ code: exception.fieldErrors.code });
        setFocusTarget("sign-in-code");
      } else {
        setFormError(message(exception));
      }
    } finally {
      setBusy(false);
    }
  }

  async function confirm(event: React.FormEvent) {
    event.preventDefault();
    const codeError = codeProblem(enrolCode, false);
    setErrors(codeError ? { code: codeError } : {});
    setFormError(null);
    if (codeError) return setFocusTarget("sign-in-enrol-code");
    if (!enrolmentToken) return resetToCredentials("Sign in again to set up two-step verification.");

    setBusy(true);
    try {
      setDestination(await confirmSignInEnrolment(enrolmentToken, enrolCode));
      setEnrolmentToken(null);
      setStep("codes");
      setFocusTarget("sign-in-continue");
    } catch (exception) {
      if (exception instanceof ApiError && exception.status === 401) {
        resetToCredentials("The ten minutes to set up the authenticator ran out. Sign in again.");
      } else if (exception instanceof ApiError && exception.fieldErrors.code) {
        setErrors({ code: exception.fieldErrors.code });
        setFocusTarget("sign-in-enrol-code");
      } else {
        setFormError(message(exception));
      }
    } finally {
      setBusy(false);
    }
  }

  async function restartEnrolment() {
    if (!enrolmentToken) return;
    setBusy(true);
    setErrors({});
    setFormError(null);
    try {
      await beginEnrolment(enrolmentToken, true);
    } catch (exception) {
      if (exception instanceof ApiError && exception.status === 401) {
        resetToCredentials("The ten minutes to set up the authenticator ran out. Sign in again.");
      } else {
        setFormError(message(exception));
      }
    } finally {
      setBusy(false);
    }
  }

  const enrolCodeHint = "The six digits your authenticator shows for this account.";
  const codeHint = "Six digits from your authenticator, or one of your recovery codes.";

  return (
    <div className="min-h-screen md:grid md:grid-cols-[minmax(0,5fr)_minmax(0,6fr)] xl:grid-cols-2">
      <SignInHero />
      <main className="sign-in-canvas flex items-center justify-center px-5 py-8 sm:px-8 md:py-12">
        <div
          className={cn(
            "flex w-full flex-col gap-5 motion-safe:animate-rise-in",
            DEMONSTRATION && step === "credentials" ? "max-w-md xl:max-w-[46rem] xl:flex-row xl:items-center" : "max-w-md",
          )}
        >
          <Card className="w-full max-w-md shadow-md">
            <CardBody className="p-6 sm:p-8">
              <div className="mb-6">
                <h1 className="text-2xl font-semibold tracking-tight">Sign in</h1>
                <p className="mt-1 text-sm text-muted-foreground">
                  Legal Operations Platform for Data Science Nigeria and EqualyzAI
                </p>
              </div>

            {step === "credentials" ? (
              <form onSubmit={submit} noValidate className="space-y-4" aria-label="Sign in">
                <FieldRow id="sign-in-email" label="Work email" error={errors.email}>
                  <Input
                    id="sign-in-email"
                    type="email"
                    placeholder="name@organisation.org"
                    value={email}
                    autoComplete="username"
                    maxLength={320}
                    aria-invalid={errors.email ? true : undefined}
                    aria-describedby={describedBy("sign-in-email", errors.email)}
                    onChange={(event) => setEmail(event.target.value)}
                  />
                </FieldRow>
                <FieldRow id="sign-in-password" label="Password" error={errors.password}>
                  <PasswordInput
                    id="sign-in-password"
                    
                    placeholder="Your password"
                    value={password}
                    autoComplete="current-password"
                    maxLength={200}
                    aria-invalid={errors.password ? true : undefined}
                    aria-describedby={describedBy("sign-in-password", errors.password)}
                    onChange={(event) => setPassword(event.target.value)}
                  />
                </FieldRow>

                {needsCode ? (
                  <FieldRow id="sign-in-code" label="Authenticator code" hint={codeHint} error={errors.code}>
                    <Input
                      id="sign-in-code"
                      
                      inputMode="numeric"
                      autoComplete="one-time-code"
                      maxLength={CODE_LIMIT}
                      placeholder="Six-digit code or recovery code"
                      value={code}
                      aria-invalid={errors.code ? true : undefined}
                      aria-describedby={describedBy("sign-in-code", errors.code, true)}
                      onChange={(event) => setCode(event.target.value)}
                    />
                  </FieldRow>
                ) : null}

                {expired && !formError ? (
                  <Notice tone="warn" title="Your session had lapsed">
                    Nothing was lost. Sign in again and carry on from where you were.
                  </Notice>
                ) : null}

                <div className="space-y-2">
                  <Button
                    type="submit"
                    variant="primary"
                    loading={busy}
                    className="h-10 w-full"
                    aria-describedby={formError ? "sign-in-form-error" : undefined}
                  >
                    {busy ? "Signing in" : "Sign in"}
                  </Button>
                  <FormError id="sign-in-form-error" text={formError} />
                </div>
              </form>
            ) : null}

            {step === "enrol" && enrolment ? (
              <form onSubmit={confirm} noValidate className="space-y-4" aria-label="Set up two-step verification">
                <div>
                  <h2 className="text-base font-semibold">Set up two-step verification</h2>
                  <p className="mt-1 text-sm text-muted-foreground">
                    Your role needs an authenticator code at every sign-in. Scan the code with an
                    authenticator app, then enter the six digits it shows. You have ten minutes.
                  </p>
                </div>
                <div className="flex justify-center rounded-md border bg-white p-3">
                  <img
                    src={enrolment.provisioning_qr}
                    alt="QR code to add this account to an authenticator app"
                    className="h-44 w-44"
                  />
                </div>
                <div>
                  <div className="mb-1.5 text-sm font-medium" id="sign-in-secret-label">
                    Secret, if the code will not scan
                  </div>
                  <code
                    aria-labelledby="sign-in-secret-label"
                    className="block break-all rounded-md border bg-muted/40 p-3 font-mono text-sm"
                  >
                    {enrolment.secret}
                  </code>
                </div>
                <FieldRow
                  id="sign-in-enrol-code"
                  label="Code from the authenticator"
                  hint={enrolCodeHint}
                  error={errors.code}
                >
                  <Input
                    id="sign-in-enrol-code"
                    
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    maxLength={6}
                    placeholder="123456"
                    value={enrolCode}
                    aria-invalid={errors.code ? true : undefined}
                    aria-describedby={describedBy("sign-in-enrol-code", errors.code, true)}
                    onChange={(event) => setEnrolCode(event.target.value)}
                  />
                </FieldRow>
                <div className="space-y-2">
                  <div className="flex flex-wrap gap-2">
                    <Button
                      type="submit"
                      variant="primary"
                      loading={busy}
                      aria-describedby={formError ? "sign-in-enrol-error" : undefined}
                    >
                      {busy ? "Checking" : "Confirm and sign in"}
                    </Button>
                    <Button type="button" disabled={busy} onClick={() => void restartEnrolment()}>
                      Issue a new secret
                    </Button>
                    <Button type="button" variant="ghost" disabled={busy} onClick={() => resetToCredentials(null)}>
                      Cancel and sign out
                    </Button>
                  </div>
                  <FormError id="sign-in-enrol-error" text={formError} />
                </div>
              </form>
            ) : null}

            {step === "codes" && enrolment ? (
              <div className="space-y-4">
                <div>
                  <h2 className="text-base font-semibold">Two-step verification is on</h2>
                  <p className="mt-1 text-sm text-muted-foreground">
                    Keep these recovery codes somewhere other than the device. Each works once, in
                    place of the authenticator. They are not shown again.
                  </p>
                </div>
                <ul aria-label="Recovery codes" className="grid grid-cols-2 gap-1 font-mono text-sm sm:grid-cols-3">
                  {enrolment.recovery_codes.map((recovery) => (
                    <li key={recovery} className="rounded-sm border bg-card px-2 py-1 text-center">
                      {recovery}
                    </li>
                  ))}
                </ul>
                <Button
                  id="sign-in-continue"
                  variant="primary"
                  className="h-10 w-full"
                  onClick={() => {
                    setEnrolment(null);
                    router.replace(destination);
                  }}
                >
                  I have stored them, continue
                </Button>
              </div>
            ) : null}
            </CardBody>
          </Card>

          {DEMONSTRATION && step === "credentials" ? (
            <section
              aria-labelledby="demo-accounts-title"
              className="w-full max-w-md rounded-xl border border-dashed bg-card/80 p-4 backdrop-blur-sm xl:w-72 xl:shrink-0"
            >
              <div className="flex items-center justify-between gap-2">
                <h2 id="demo-accounts-title" className="text-sm font-semibold">
                  Demo accounts
                </h2>
                <span className="whitespace-nowrap rounded-full border px-2 py-0.5 text-[11px] font-medium text-muted-foreground">
                  Development only
                </span>
              </div>
              <p className="mt-1 text-xs text-muted-foreground">Choose one to fill the form.</p>
              <div className="mt-3 space-y-3 xl:max-h-[calc(100vh-12rem)] xl:overflow-y-auto xl:pr-1">
                {DEMO_GROUPS.map((group) => (
                  <div key={group.title}>
                    <h3 className="px-1 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                      {group.title}
                    </h3>
                    <ul className="mt-1 grid gap-0.5 sm:grid-cols-2 xl:grid-cols-1">
                      {group.accounts.map((account) => {
                        const chosen = email === account.email;
                        return (
                          <li key={account.email}>
                            <button
                              type="button"
                              onClick={() => {
                                setEmail(account.email);
                                setPassword("Lop-Demo-2026");
                              }}
                              aria-current={chosen ? "true" : undefined}
                              className={cn(
                                "flex w-full items-center gap-2.5 rounded-md px-1.5 py-1 text-left transition-colors hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                                chosen && "bg-muted ring-1 ring-inset ring-border",
                              )}
                            >
                              <span
                                aria-hidden
                                className={cn(
                                  "flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-[11px] font-semibold",
                                  chosen ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground",
                                )}
                              >
                                {initials(account.email)}
                              </span>
                              <span className="min-w-0">
                                <span className="block truncate text-sm font-medium">{personName(account.email)}</span>
                                <span className="block truncate text-xs text-muted-foreground" title={account.role}>
                                  {account.role}
                                </span>
                              </span>
                            </button>
                          </li>
                        );
                      })}
                    </ul>
                  </div>
                ))}
              </div>
            </section>
          ) : null}
        </div>
      </main>
    </div>
  );
}
