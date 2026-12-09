"use client";

import * as React from "react";
import { Icon } from "@/components/app/icons";

export function ScrollJump() {
  const [place, setPlace] = React.useState({ top: true, bottom: true });

  React.useEffect(() => {
    const measure = () => {
      const root = document.documentElement;
      setPlace({
        top: window.scrollY < 200,
        bottom: window.scrollY + window.innerHeight >= root.scrollHeight - 200,
      });
    };
    measure();
    window.addEventListener("scroll", measure, { passive: true });
    window.addEventListener("resize", measure);
    const observer = new ResizeObserver(measure);
    observer.observe(document.body);
    return () => {
      window.removeEventListener("scroll", measure);
      window.removeEventListener("resize", measure);
      observer.disconnect();
    };
  }, []);

  if (place.top && place.bottom)
    return <div className="h-16" aria-hidden="true" />;

  const jump = (to: "top" | "bottom") => {
    const reduce = window.matchMedia(
      "(prefers-reduced-motion: reduce)",
    ).matches;
    window.scrollTo({
      top: to === "top" ? 0 : document.documentElement.scrollHeight,
      behavior: reduce ? "auto" : "smooth",
    });
  };

  const button =
    "flex h-11 w-11 items-center justify-center rounded-full border bg-card text-muted-foreground shadow-md transition-colors hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

  return (
    <>
      <div className="h-16" aria-hidden="true" />
      <div className="fixed bottom-4 right-4 z-30 flex flex-col gap-2 print:hidden">
        {place.top ? null : (
          <button
            type="button"
            className={button}
            onClick={() => jump("top")}
            aria-label="Go to the top of the form"
            title="Go to top"
          >
            <Icon name="up" className="h-5 w-5" />
          </button>
        )}
        {place.bottom ? null : (
          <button
            type="button"
            className={button}
            onClick={() => jump("bottom")}
            aria-label="Go to the bottom of the form"
            title="Go to bottom"
          >
            <Icon name="down" className="h-5 w-5" />
          </button>
        )}
      </div>
    </>
  );
}
