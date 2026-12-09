"use client";

import Link from "next/link";

import { Card, Empty, PageTitle, Spinner } from "@/components/ui";
import { useApi } from "@/lib/hooks";
import { useSession } from "@/components/app/session";
import type { IntakeDefinition } from "@/lib/intake";
import type { RequestType } from "@/lib/types";

const FALLBACK_CODE = "something_else";

export default function PortalHome() {
  const { data, loading, error } = useApi<RequestType[]>("/requests/types");
  const form = useApi<IntakeDefinition>("/requests/form");
  const { entity } = useSession();
  const templates = (type: RequestType) =>
    form.data?.template_lines[type.code]?.[entity] ?? type.description;

  const listed = (data ?? []).filter((type) => type.code !== FALLBACK_CODE);
  const fallback = (data ?? []).find((type) => type.code === FALLBACK_CODE);

  return (
    <div className="space-y-6">
      <PageTitle
        title="How can Legal help you?"
        subtitle="Choose the option that best describes your request. We will only ask for the information Legal needs."
      />

      {loading ? (
        <Spinner />
      ) : error ? (
        <Empty
          title="The request types could not be loaded"
          detail={error.message}
        />
      ) : (
        <div className="grid gap-3 sm:grid-cols-2 sm:gap-4">
          {listed.map((type) => (
            <Link
              key={type.id}
              href={`/portal/new/${type.code}`}
              className="block no-underline text-foreground"
            >
              <Card className="h-full transition-colors hover:border-brand">
                <div className="p-4 sm:p-5">
                  <div className="text-base font-semibold">
                    {type.business_label}
                  </div>
                  {templates(type) ? (
                    <p className="mt-1 text-sm leading-relaxed text-muted-foreground">
                      {templates(type)}
                    </p>
                  ) : null}
                </div>
              </Card>
            </Link>
          ))}
          {fallback ? (
            <Link
              href={`/portal/new/${fallback.code}`}
              className="block no-underline text-foreground"
            >
              <Card className="h-full border-brand/40 transition-colors hover:border-brand">
                <div className="p-4 sm:p-5">
                  <div className="text-base font-semibold text-brand">
                    {fallback.business_label}
                  </div>
                  <p className="mt-1 text-sm leading-relaxed text-muted-foreground">
                    {templates(fallback)}
                  </p>
                </div>
              </Card>
            </Link>
          ) : null}
        </div>
      )}
    </div>
  );
}
