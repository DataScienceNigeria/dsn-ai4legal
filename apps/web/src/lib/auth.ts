"use client";

import { ApiError, api, homeFor, setToken, type ProblemDetail } from "@/lib/api";

const BASE = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export type SignInOutcome =
  | { kind: "session"; destination: string }
  | { kind: "enrol"; token: string };

export type SignInEnrolment = {
  secret: string;
  provisioning_uri: string;
  provisioning_qr: string;
  recovery_codes: string[];
};

type TokenReply = { access_token: string; scope?: string };

export const SIX_DIGITS = /^\d{6}$/;
const RECOVERY_CODE = /^[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}$/i;
export const CODE_LIMIT = 32;
const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

/* The same rules the API applies, checked first so the form can say which
   field is wrong without a round trip. The API's answer still decides. */
export function emailProblem(email: string): string | null {
  const value = email.trim();
  if (!value) return "Enter your work email.";
  if (value.length > 320 || !EMAIL.test(value)) return "Enter a valid email address.";
  return null;
}

export function passwordProblem(password: string): string | null {
  if (!password) return "Enter your password.";
  if (password.length > 200) return "Use at most 200 characters.";
  return null;
}

export function codeProblem(code: string, allowRecovery: boolean): string | null {
  const value = code.trim().replaceAll(" ", "");
  if (!value) return "Enter the six-digit code from your authenticator.";
  if (SIX_DIGITS.test(value)) return null;
  if (allowRecovery && RECOVERY_CODE.test(value)) return null;
  return allowRecovery
    ? "Enter six digits, or a recovery code such as 1a2b-3c4d-5e6f."
    : "Enter the six digits your authenticator shows.";
}

async function destination(): Promise<string> {
  try {
    const me = await api<{ roles: string[]; password_must_change?: boolean }>("/auth/me");
    if (me.password_must_change) return "/account/password";
    return homeFor(me.roles);
  } catch {
    return "/workspace";
  }
}

/* A role that requires the second factor and has none enrolled gets a
   ten-minute enrolment token instead of a session. It is held only in memory
   and never stored, so nothing else in the app can send it. */
export async function signIn(email: string, password: string, code?: string): Promise<SignInOutcome> {
  setToken(null);
  const reply = await api<TokenReply>("/auth/token", {
    method: "POST",
    body: { email: email.trim(), password, code: code?.trim() || undefined },
  });
  if (reply.scope === "mfa_enrolment") return { kind: "enrol", token: reply.access_token };
  setToken(reply.access_token);
  return { kind: "session", destination: await destination() };
}

async function withEnrolmentToken<T>(token: string, path: string, body?: unknown): Promise<T> {
  const response = await fetch(`${BASE}/api/v1${path}`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      ...(body === undefined ? {} : { "Content-Type": "application/json" }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store",
  });
  if (!response.ok) {
    const parsed = await response.json().catch(() => null);
    const problem: ProblemDetail =
      parsed && typeof parsed === "object" && "code" in parsed
        ? (parsed as ProblemDetail)
        : { code: "unexpected", message: `The request failed with status ${response.status}.` };
    throw new ApiError(response.status, problem);
  }
  return (await response.json()) as T;
}

export function startSignInEnrolment(token: string, restart = false): Promise<SignInEnrolment> {
  return withEnrolmentToken<SignInEnrolment>(
    token,
    `/auth/sign-in/mfa/enrol${restart ? "?restart=true" : ""}`,
  );
}

export async function confirmSignInEnrolment(token: string, code: string): Promise<string> {
  const reply = await withEnrolmentToken<TokenReply>(token, "/auth/sign-in/mfa/confirm", {
    code: code.trim().replaceAll(" ", ""),
  });
  setToken(reply.access_token);
  return destination();
}
