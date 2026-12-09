import Image from "next/image";

import { Icon, type IconName } from "@/components/app/icons";
import { cn } from "@/lib/utils";

/* The DSN arc from docs/DESIGN_TOKENS.md: blue-deep, blue, blue-light. Text
   sits on the blue-deep end, where white reads at 7.4:1. */
const ARC = {
  backgroundImage:
    "radial-gradient(120% 90% at 100% 100%, #87D5F6 0%, #0487F0 38%, rgba(4,135,240,0) 72%), linear-gradient(160deg, #014DBD 0%, #014DBD 55%, #0487F0 100%)",
};

const FACTS: ReadonlyArray<{ icon: IconName; title: string; text: string }> = [
  { icon: "send", title: "Raise a request", text: "Contracts, assessments and advice, each with the right form." },
  { icon: "lifecycle", title: "Track it", text: "See who holds it, what is next and when it is due." },
  { icon: "shield", title: "Approve and sign", text: "Approvals and signatures kept with the agreement." },
];

const RINGS = [140, 210, 280, 350, 420, 490];

const round = (value: number) => Math.round(value * 10) / 10;

function tiles() {
  const result: { x: number; y: number; size: number; opacity: number; rotate: number }[] = [];
  RINGS.forEach((radius, ring) => {
    const count = 4 + ring * 2;
    for (let index = 0; index < count; index += 1) {
      const angle = ((index + 0.5) / count) * (Math.PI / 2);
      const seed = (index * 7 + ring * 13) % 10;
      result.push({
        x: round(600 - Math.cos(angle) * radius),
        y: round(800 - Math.sin(angle) * radius),
        size: 30 - ring * 3,
        opacity: round(0.3 - ring * 0.045 + seed * 0.006),
        rotate: round((angle * 180) / Math.PI),
      });
    }
  });
  return result;
}

const TILES = tiles();

function Mosaic({ className }: Readonly<{ className?: string }>) {
  return (
    <svg
      aria-hidden
      viewBox="0 0 600 800"
      preserveAspectRatio="xMaxYMax slice"
      className={className}
      fill="currentColor"
    >
      {TILES.map((tile) => (
        <rect
          key={`${tile.x}-${tile.y}`}
          x={tile.x - tile.size / 2}
          y={tile.y - tile.size / 2}
          width={tile.size}
          height={tile.size}
          rx={4}
          opacity={tile.opacity}
          transform={`rotate(${tile.rotate} ${tile.x} ${tile.y})`}
        />
      ))}
    </svg>
  );
}

function Backdrop() {
  return (
    <>
      <div aria-hidden className="absolute inset-0" style={ARC} />
      <div aria-hidden className="absolute inset-0 hidden bg-black/35 dark:block" />
      <Mosaic className="absolute bottom-0 right-0 h-[62%] w-[58%] text-white" />
    </>
  );
}

function Logos({ compact = false }: Readonly<{ compact?: boolean }>) {
  return (
    <div
      className={cn(
        "flex items-center self-start rounded-xl bg-white shadow-lg ring-1 ring-black/5",
        compact ? "gap-2.5 p-1.5 pr-2" : "gap-3 p-2 pr-2.5",
      )}
    >
      <Image
        src="/dsn-logo.png"
        alt="Data Science Nigeria"
        width={600}
        height={300}
        priority
        className={cn("w-auto px-1", compact ? "h-8" : "h-10")}
      />
      <span aria-hidden className={cn("w-px bg-border", compact ? "h-6" : "h-8")} />
      <Image
        src="/eai-logo.png"
        alt="EqualyzAI"
        width={1348}
        height={310}
        priority
        className={cn("w-auto px-1", compact ? "h-6" : "h-8")}
      />
    </div>
  );
}

export function SignInHero() {
  return (
    <aside
      aria-label="About the platform"
      className="relative isolate overflow-hidden text-white md:sticky md:top-0 md:h-screen"
    >
      <Backdrop />
      <div className="relative flex justify-center px-5 py-5 md:hidden">
        <Logos compact />
      </div>
      <div className="relative hidden h-full flex-col justify-between gap-10 p-10 md:flex lg:p-14 xl:p-16">
        <Logos />
        <div className="relative max-w-lg">
          <p className="text-xs font-semibold uppercase tracking-[0.18em] text-white/80">
            Legal Operations Platform
          </p>
          <h2 className="mt-4 text-3xl font-semibold leading-[1.2] tracking-tight lg:text-4xl xl:text-[2.75rem]">
            Legal requests, agreements and approvals in one place.
          </h2>
          <p className="mt-4 max-w-md text-base leading-relaxed text-white/85">
            One home for the legal work of Data Science Nigeria and EqualyzAI, from the first
            request to the signed agreement.
          </p>
          <ul className="mt-10 space-y-5 border-t border-white/20 pt-8">
            {FACTS.map((fact) => (
              <li key={fact.title} className="flex gap-4">
                <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-white/10 ring-1 ring-inset ring-white/25">
                  <Icon name={fact.icon} className="h-5 w-5" />
                </span>
                <div className="pt-0.5">
                  <div className="text-sm font-semibold">{fact.title}</div>
                  <div className="mt-0.5 text-sm text-white/80">{fact.text}</div>
                </div>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </aside>
  );
}
