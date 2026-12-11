"use client";

import Link from "next/link";
import * as React from "react";

import {
  AddTemplate,
  ClauseVersionList,
  NewClause,
  ProposeVersion,
} from "@/components/app/library-actions";
import { RecordClassBadge } from "@/components/app/record-class-badge";
import { useRoles, useSession } from "@/components/app/session";
import { RetireItem } from "@/components/app/retire-item";
import { ClauseVariants, ExportWorkbook, PlaybookList } from "@/components/app/workbook-import";
import {
  Card,
  CardBody,
  CardHeader,
  DataTable,
  Empty,
  Mono,
  Notice,
  PageTitle,
  Pagination,
  Pill,
  Refusal,
  Row,
  Spinner,
  Tabs,
  Button,
  Input,
  Select,
  usePaged,
} from "@/components/ui";
import { useApi, useQueryParams } from "@/lib/hooks";
import type { Clause, Template } from "@/lib/types";
import { formatDate, titleCase } from "@/lib/utils";

const AUTHORITY_LABEL: Record<string, string> = {
  house: "Any authorised user on the matter",
  fallback_1: "Legal Associate",
  fallback_2: "Head of Legal",
  fallback_3: "Head of Legal plus the accountable business owner",
  outside: "Head of Legal plus the executive sponsor",
};

const NO_TEMPLATES: Template[] = [];

function ClauseTab({
  clauses,
  current,
  canPropose,
  onSelect,
  onRetired,
}: Readonly<{
  clauses: ReturnType<typeof useApi<Clause[]>>;
  current: Clause | undefined;
  canPropose: boolean;
  onSelect: (category: string) => void;
  onRetired: (message: string) => void;
}>) {
  // With nothing published the split layout reads as a broken table: a 16rem
  // sidebar holding nothing beside an empty pane, narrower than every other
  // screen. Empty, it is one full-width card like the templates tab.
  const [search, setSearch] = React.useState("");
  const [family, setFamily] = React.useState("all");
  const families = Array.from(
    new Set((clauses.data ?? []).map((clause) => clause.family).filter((value): value is string => Boolean(value))),
  ).sort((a, b) => a.localeCompare(b));
  const needle = search.trim().toLowerCase();
  const listed = (clauses.data ?? []).filter(
    (clause) =>
      (family === "all" || clause.family === family) &&
      (!needle ||
        clause.name.toLowerCase().includes(needle) ||
        clause.category.toLowerCase().includes(needle) ||
        (clause.variants ?? []).some(
          (variant) => variant.code.toLowerCase().includes(needle) || variant.title.toLowerCase().includes(needle),
        )),
  );

  if (!clauses.loading && !clauses.data?.length) {
    return (
      <Card>
        <CardHeader
          title="Clauses"
          subtitle="The house position for each category, with its ranked fallbacks"
          actions={canPropose ? <NewClause onDone={() => clauses.reload()} /> : null}
        />
        <Empty
          title="The clause library is empty"
          detail={
            canPropose
              ? "Nothing is seeded here: house position is written by the legal team. Start a " +
                "category with New clause, then the clause owner publishes the first version."
              : "Nothing has been published yet. Legal writes the house position and the clause " +
                "owner publishes it, and categories appear here as they do."
          }
        />
      </Card>
    );
  }

  return (
        <div className="grid gap-4 lg:gap-5 lg:grid-cols-[16rem_minmax(0,1fr)]">
          <Card>
            <CardHeader
              title="Categories"
              actions={canPropose ? <NewClause onDone={() => clauses.reload()} /> : null}
            />
            <div className="space-y-2 border-b px-4 pb-3">
              <Input
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                placeholder="Search clauses or CLV codes"
                aria-label="Search clauses"
              />
              {families.length ? (
                <Select value={family} onChange={(event) => setFamily(event.target.value)} aria-label="Family">
                  <option value="all">All families</option>
                  {families.map((name) => (
                    <option key={name} value={name}>
                      {name}
                    </option>
                  ))}
                </Select>
              ) : null}
            </div>
            <div className="max-h-[560px] overflow-y-auto">
              {clauses.loading ? (
                <Spinner />
              ) : listed.length === 0 ? (
                <Empty title="No clause matches" />
              ) : (
                listed.map((clause) => (
                  <button
                    key={clause.id}
                    onClick={() => onSelect(clause.category)}
                    className={`block w-full border-b px-4 py-2.5 text-left last:border-b-0 hover:bg-muted/60 ${
                      current?.category === clause.category ? "bg-muted" : ""
                    }`}
                  >
                    <div className="text-sm font-medium">{clause.name}</div>
                    <Mono>{clause.current?.reference ?? clause.category}</Mono>
                    {clause.variants?.length ? (
                      <span className="ml-2 text-xs text-muted-foreground">
                        {clause.variants.length} {clause.variants.length === 1 ? "variant" : "variants"}
                      </span>
                    ) : null}
                  </button>
                ))
              )}
            </div>
          </Card>

          <div className="min-w-0 space-y-3">
          {current ? (
            <div className="flex justify-end">
              <RetireItem
                kind="clause"
                id={current.id}
                label={`${current.category}, ${current.name}`}
                onDone={(message) => {
                  onSelect("");
                  onRetired(message);
                }}
              />
            </div>
          ) : null}
          {current?.variants?.length ? (
            <ClauseVariants
              key={current.id}
              clause={current}
              canPropose={canPropose}
              onChanged={() => clauses.reload()}
            />
          ) : current?.current ? (
            <div className="space-y-4">
              <Card>
                <CardHeader
                  title={current.name}
                  subtitle={
                    <span className="flex flex-wrap items-center gap-2">
                      <Mono>{current.current.reference}</Mono>
                      <Pill tone="good">{titleCase(current.current.status)}</Pill>
                      <span>Review due {formatDate(current.current.review_date)}</span>
                    </span>
                  }
                  actions={
                    canPropose ? (
                      <ProposeVersion
                        kind="clause"
                        code={current.category}
                        current={current.current}
                        onDone={() => clauses.reload()}
                      />
                    ) : (
                      <span className="text-xs text-muted-foreground">
                        A change is proposed by legal staff and published by the clause owner
                      </span>
                    )
                  }
                />
                <CardBody className="space-y-4">
                  <div>
                    <div className="mb-1.5 flex items-center gap-2">
                      <span className="text-xs font-semibold text-muted-foreground">
                        HOUSE POSITION
                      </span>
                      <Pill tone="good">Presentable as house position</Pill>
                    </div>
                    <p className="rounded-md border border-brand/20 bg-brand/5 p-3 text-sm leading-relaxed">
                      {current.current.house_position}
                    </p>
                  </div>

                  <div>
                    <div className="mb-1.5 text-xs font-semibold text-muted-foreground">
                      RANKED FALLBACKS, WITH THE AUTHORITY NEEDED TO CONCEDE
                    </div>
                    <div className="space-y-2">
                      {current.current.fallbacks.map((fallback) => (
                        <div key={fallback.rank} className="rounded-md border p-3">
                          <div className="flex flex-wrap items-center gap-2">
                            <Pill tone="info">Fallback {fallback.rank}</Pill>
                            <span className="text-xs text-muted-foreground">
                              {AUTHORITY_LABEL[fallback.required_authority] ??
                                titleCase(fallback.required_authority)}
                            </span>
                          </div>
                          <p className="mt-1.5 text-sm leading-relaxed">{fallback.text}</p>
                          {fallback.conditions ? (
                            <p className="mt-1 text-xs text-muted-foreground">
                              Applies when: {fallback.conditions}
                            </p>
                          ) : null}
                        </div>
                      ))}
                    </div>
                  </div>

                  {current.current.unacceptable_position ? (
                    <div>
                      <div className="mb-1.5 text-xs font-semibold text-muted-foreground">
                        UNACCEPTABLE
                      </div>
                      <p className="rounded-md border border-destructive/30 bg-destructive/5 p-3 text-sm leading-relaxed">
                        {current.current.unacceptable_position}
                      </p>
                    </div>
                  ) : null}
                </CardBody>
              </Card>

              <ClauseVersionList clause={current} onChanged={() => clauses.reload()} />
            </div>
          ) : current ? (
            <Empty
              title={`${current.name} has no approved version`}
              detail="This clause cannot be used until an approved version is published."
            />
          ) : (
            <Empty title="Choose a clause category" />
          )}
          </div>
        </div>
  );
}

export default function Library() {
  const { entity } = useSession();
  const { has } = useRoles();
  const canPropose = has("counsel", "head_of_legal");
  const params = useQueryParams();
  const [tab, setTab] = React.useState("clauses");
  React.useEffect(() => {
    const wanted = params.get("tab");
    if (wanted && ["clauses", "templates", "playbooks"].includes(wanted)) setTab(wanted);
  }, [params]);
  const [selected, setSelected] = React.useState<string | null>(null);
  React.useEffect(() => {
    const wanted = params.get("clause");
    if (wanted) setSelected(wanted.toUpperCase());
  }, [params]);
  const [retired, setRetired] = React.useState<string | null>(null);
  React.useEffect(() => {
    const message = params.get("retired");
    if (message) setRetired(message);
  }, [params]);

  const clauses = useApi<Clause[]>("/clauses", [entity]);
  const templates = useApi<Template[]>("/templates", [entity]);
  const pagedTemplates = usePaged(templates.data ?? NO_TEMPLATES);
  const reviews = useApi<
    { reference: string; kind: string; review_date: string; overdue: boolean }[]
  >("/library/review-due", [entity]);

  const current = clauses.data?.find((clause) => clause.category === selected) ?? clauses.data?.[0];
  const afterRetire = (message: string, reload: () => void) => {
    setRetired(message);
    reload();
  };

  if (clauses.error) {
    return <Refusal title="The clause library is not available to you" reason={clauses.error.message} />;
  }

  return (
    <div className="space-y-6">
      <PageTitle
        title="Templates and clauses"
        subtitle="Manage approved templates and clause wording."
        actions={
          canPropose ? (
            <>
              <Link href="/workspace/library/import">
                <Button size="sm" variant="primary">
                  Import workbook
                </Button>
              </Link>
              <ExportWorkbook />
            </>
          ) : null
        }
      />

      {retired ? (
        <Notice tone="good" title="Deleted">
          {retired}
        </Notice>
      ) : null}

      {reviews.data?.some((row) => row.overdue) ? (
        <Notice tone="warn" title="Some versions are past their review date">
          {reviews.data
            .filter((row) => row.overdue)
            .map((row) => row.reference)
            .join(", ")}
        </Notice>
      ) : null}

      <Tabs
        tabs={[
          { id: "clauses", label: "Clauses", badge: clauses.data?.length },
          { id: "templates", label: "Templates", badge: templates.data?.length },
          { id: "playbooks", label: "Playbooks" },
        ]}
        active={tab}
        onChange={setTab}
      />

      {tab === "clauses" ? (
        <ClauseTab
          clauses={clauses}
          current={current}
          canPropose={canPropose}
          onSelect={setSelected}
          onRetired={(message) => afterRetire(message, clauses.reload)}
        />
      ) : null}
      {tab === "playbooks" ? <PlaybookList entity={entity} onRetired={setRetired} /> : null}
      {tab === "templates" ? (
        <div className="space-y-4">
        <Card>
          <CardHeader
            title="Templates"
            subtitle="Only approved and effective templates can be used to draft documents."
            actions={canPropose ? <AddTemplate onDone={() => templates.reload()} /> : null}
          />
          <DataTable minWidth="56rem" label="Templates">
            <Row cols="minmax(0,1fr) 11rem 6.875rem 7.5rem 7.5rem 5.5rem" head>
              <div>Template</div>
              <div>Version</div>
              <div>Status</div>
              <div>Effective</div>
              <div>Review due</div>
              <div />
            </Row>
            {templates.loading ? (
              <Spinner />
            ) : !templates.data?.length ? (
              <Empty title="No template applies to this entity" />
            ) : (
              pagedTemplates.pageRows.map((template) => (
                <Row key={template.id} cols="minmax(0,1fr) 11rem 6.875rem 7.5rem 7.5rem 5.5rem">
                  <div className="min-w-0">
                    <div className="flex min-w-0 items-center gap-2">
                      <Link
                        href={`/workspace/library/${template.code}`}
                        className="truncate text-sm font-medium"
                      >
                        {template.name}
                      </Link>
                      <RecordClassBadge value={template.record_class} />
                    </div>
                    <div className="truncate text-xs text-muted-foreground">
                      {titleCase(template.agreement_type)}
                      {template.subtype ? `, ${template.subtype}` : ""}, {template.jurisdiction},{" "}
                      {template.entity_applicability.length > 1 ? "both entities" : template.entity_applicability[0]}
                    </div>
                  </div>
                  <Mono className="block truncate">
                    {template.current?.reference ?? "No approved version"}
                  </Mono>
                  <div>
                    <Pill tone={template.current ? "good" : "warn"}>
                      {template.current ? titleCase(template.current.status) : "Draft only"}
                    </Pill>
                  </div>
                  <div className="text-xs">{formatDate(template.current?.effective_date)}</div>
                  <div className="text-xs">{formatDate(template.current?.review_date)}</div>
                  <div className="flex justify-end">
                    <RetireItem
                      kind="template"
                      id={template.id}
                      label={`${template.code}, ${template.name}`}
                      onDone={(message) => afterRetire(message, templates.reload)}
                    />
                  </div>
                </Row>
              ))
            )}
          </DataTable>
          {pagedTemplates.total > pagedTemplates.pageSize ? (
            <div className="border-t px-4 py-3 sm:px-5">
              <Pagination
                page={pagedTemplates.page}
                pageSize={pagedTemplates.pageSize}
                total={pagedTemplates.total}
                noun="templates"
                onPage={pagedTemplates.setPage}
              />
            </div>
          ) : null}
        </Card>

        </div>
      ) : null}
    </div>
  );
}
