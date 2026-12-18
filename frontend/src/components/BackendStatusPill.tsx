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
      <span className="inline-flex items-center gap-2 rounded-full border-2 border-[#bcd7ee] bg-[#f4f9fd] px-3.5 py-0.5 text-[14px] font-semibold text-[#1f3a5f]">
        <i className="h-[9px] w-[9px] rounded-full bg-[#f08a24]" aria-hidden="true" />
        Checking backend API...
      </span>
    );
  }

  if (status.kind === "online") {
    return (
      <span
        title={status.message}
        className="inline-flex items-center gap-2 rounded-full border-2 border-[#b9d3b8] bg-[#eaf3ea] px-3.5 py-0.5 text-[14px] font-semibold text-[#2f5f2e]"
      >
        <i className="h-[9px] w-[9px] rounded-full bg-[#5b8c5a]" aria-hidden="true" />
        {status.message}
      </span>
    );
  }

  return (
    <span className="inline-flex items-center gap-2 rounded-full border-2 border-[#bcd7ee] bg-[#f4f9fd] px-3.5 py-0.5 text-[14px] font-semibold text-[#5a6f86]">
      <i className="h-[9px] w-[9px] rounded-full bg-[#5a6f86]/50" aria-hidden="true" />
      Backend API standby (start FastAPI on :8000 to connect)
    </span>
  );
}
