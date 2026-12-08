"use client";

import * as React from "react";

import { Icon } from "@/components/app/icons";
import { Pill } from "@/components/ui";

export function AiProposalBadge() {
  return (
    <Pill tone="warn">
      <span className="inline-flex items-center gap-1" aria-label="AI proposal, not yet accepted by Legal">
        <Icon name="shield" className="h-3 w-3" />
        AI proposal, not yet accepted by Legal
      </span>
    </Pill>
  );
}
