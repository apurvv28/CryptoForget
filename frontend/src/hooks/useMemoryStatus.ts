import { useCallback, useEffect, useState } from "react";
import type { MemoryStatus } from "@/lib/types";

/** Polls the memory service: active model, learned days and the retraining job. */
export function useMemoryStatus() {
  const [status, setStatus] = useState<MemoryStatus | null>(null);

  const refresh = useCallback(async () => {
    try {
      const res = await fetch("/api/v1/memory");
      if (res.ok) setStatus(await res.json());
    } catch {
      // Backend may be starting
    }
  }, []);

  const running = status?.job.status === "running";

  useEffect(() => {
    refresh();
    const timer = setInterval(refresh, running ? 1000 : 3000);
    return () => clearInterval(timer);
  }, [refresh, running]);

  const switchModel = useCallback(
    async (model: string) => {
      await fetch("/api/v1/memory/model", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ model }),
      });
      await refresh();
    },
    [refresh]
  );

  return { status, refresh, switchModel, running };
}
