"use client";

import { useEffect, useState } from "react";
import { fetchBackendHealth } from "@/lib/api";

type StatusState =
  | { kind: "checking" }
  | { kind: "online"; message: string }
  | { kind: "offline" };

export function BackendStatusPill() {
  const [status, setStatus] = useState<StatusState>({ kind: "checking" });

  useEffect(() => {
    const controller = new AbortController();

    fetchBackendHealth(controller.signal)
      .then((data) => {
        if (data.status === "ok") {
          setStatus({ kind: "online", message: data.message });
        } else {
          setStatus({ kind: "offline" });
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setStatus({ kind: "offline" });
        }
      });

    return () => controller.abort();
  }, []);

  if (status.kind === "checking") {
    return (
      <span className="inline-flex items-center gap-2 rounded-full border border-linen bg-parchment px-3 py-1 text-xs text-cinnamon">
        <span className="h-2 w-2 rounded-full bg-turmeric" aria-hidden="true" />
        Checking backend API...
      </span>
    );
  }

  if (status.kind === "online") {
    return (
      <span
        title={status.message}
        className="inline-flex items-center gap-2 rounded-full border border-curry/30 bg-curry/10 px-3 py-1 text-xs font-medium text-curry"
      >
        <span className="h-2 w-2 rounded-full bg-curry" aria-hidden="true" />
        {status.message}
      </span>
    );
  }

  return (
    <span className="inline-flex items-center gap-2 rounded-full border border-linen bg-parchment px-3 py-1 text-xs text-cinnamon">
      <span className="h-2 w-2 rounded-full bg-cinnamon/45" aria-hidden="true" />
      Backend API standby (start FastAPI on :8000 to connect)
    </span>
  );
}
