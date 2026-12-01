import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { Loader2, Trash2, X } from "lucide-react";

interface MemoryStatus {
  model: string;
  models: string[];
  memory_layers: number;
  today: string;
  days: Array<{ date: string; count: number }>;
  job: { status: "idle" | "running" | "done" | "failed"; kind: "learn" | "forget" | null; message: string };
}

interface MemoryControlsProps {
  isForgetOpen: boolean;
  onForgetOpenChange: (open: boolean) => void;
}

const inputClass =
  "rounded-lg bg-neutral-950 border border-neutral-800 px-2.5 py-1.5 text-xs text-white outline-none focus:border-neutral-600 [color-scheme:dark]";

export default function MemoryControls({ isForgetOpen, onForgetOpenChange }: MemoryControlsProps) {
  const [status, setStatus] = useState<MemoryStatus | null>(null);
  const [mode, setMode] = useState<"single" | "range">("single");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [submitted, setSubmitted] = useState(false);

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

  const open = () => {
    setNotice("");
    setError("");
    setSubmitted(false);
    onForgetOpenChange(true);
  };

  const switchModel = async (model: string) => {
    await fetch("/api/v1/memory/model", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model }),
    });
    await refresh();
  };

  const forget = async () => {
    setError("");
    setNotice("");
    try {
      const res = await fetch("/api/v1/memory/forget", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ from_date: from, to_date: mode === "single" ? from : to }),
      });
      const data = await res.json();
      if (!res.ok) {
        setError(typeof data.detail === "string" ? data.detail : `Request failed (${res.status})`);
        return;
      }
      if (data.deleted === 0) {
        setNotice(data.message);
        return;
      }
      await refresh();
      setSubmitted(true);
    } catch {
      setError("Cannot reach the backend on port 8000.");
    }
  };

  const ready = from !== "" && (mode === "single" || (to !== "" && from <= to));
  const job = status?.job;

  return (
    <>
      {job && (job.status === "running" || job.status === "failed") && (
        <span
          className={cn(
            "flex items-center gap-1.5 text-xs max-w-xs truncate",
            job.status === "failed" ? "text-rose-400" : "text-neutral-300"
          )}
          title={job.message}
        >
          {job.status === "running" && <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" />}
          {job.status === "failed" ? `Memory update failed: ${job.message}` : job.message}
        </span>
      )}

      <select
        className={inputClass}
        value={status?.model ?? ""}
        disabled={!status}
        onChange={(e) => switchModel(e.target.value)}
        title="Model"
      >
        {status?.models.map((m) => (
          <option key={m} value={m}>
            {m.split("/")[1]}
          </option>
        ))}
      </select>

      <button
        onClick={open}
        className="flex items-center gap-2 px-3.5 py-1.5 rounded-full text-xs font-medium border border-rose-900 bg-rose-950/60 text-rose-300 hover:bg-rose-900 hover:text-white transition-all cursor-pointer"
      >
        <Trash2 className="w-3.5 h-3.5" />
        <span>Forget my data</span>
      </button>

      {isForgetOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 backdrop-blur-md p-4">
          <div className="w-full max-w-md bg-neutral-900 border border-neutral-800 rounded-2xl shadow-2xl">
            <div className="px-5 py-4 border-b border-neutral-800 flex items-center justify-between">
              <h3 className="text-base font-semibold text-white">Forget my data</h3>
              <button onClick={() => onForgetOpenChange(false)} className="text-neutral-400 hover:text-white">
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="p-5 space-y-4 text-sm">
              <p className="text-xs text-neutral-400 leading-relaxed">
                Everything the model learned from your chats on the chosen dates is deleted. Only its
                top {status?.memory_layers ?? ""} memory layers are retrained.
              </p>

              <div className="flex gap-2">
                {(["single", "range"] as const).map((m) => (
                  <button
                    key={m}
                    onClick={() => setMode(m)}
                    className={cn(
                      "px-3 py-1.5 rounded-lg text-xs border cursor-pointer",
                      mode === m
                        ? "bg-white text-black border-white"
                        : "border-neutral-700 text-neutral-300 hover:bg-neutral-800"
                    )}
                  >
                    {m === "single" ? "Single date" : "Date range"}
                  </button>
                ))}
              </div>

              <div className="flex items-end gap-3">
                <label className="flex flex-col gap-1 text-[11px] text-neutral-400">
                  <span>{mode === "single" ? "Date" : "From"}</span>
                  <input
                    type="date"
                    className={inputClass}
                    max={status?.today}
                    value={from}
                    onChange={(e) => setFrom(e.target.value)}
                  />
                </label>
                {mode === "range" && (
                  <label className="flex flex-col gap-1 text-[11px] text-neutral-400">
                    <span>To</span>
                    <input
                      type="date"
                      className={inputClass}
                      min={from}
                      max={status?.today}
                      value={to}
                      onChange={(e) => setTo(e.target.value)}
                    />
                  </label>
                )}
              </div>

              <p className="text-xs text-neutral-500">
                {status?.days.length
                  ? `Saved data: ${status.days.map((d) => `${d.date} (${d.count})`).join(", ")}`
                  : "Nothing is saved right now."}
              </p>

              {submitted && job && (
                <div
                  className={cn(
                    "p-3 rounded-lg border text-xs flex gap-2",
                    job.status === "failed"
                      ? "border-rose-900 bg-rose-950/40 text-rose-300"
                      : "border-neutral-800 bg-neutral-950/70 text-neutral-200"
                  )}
                >
                  {job.status === "running" && <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" />}
                  <span>{job.message}</span>
                </div>
              )}
              {notice && <p className="text-xs text-amber-400">{notice}</p>}
              {error && <p className="text-xs text-rose-400">{error}</p>}

              <div className="flex justify-end gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => onForgetOpenChange(false)}
                  className="text-xs border-neutral-700 text-neutral-300"
                >
                  Close
                </Button>
                <Button
                  size="sm"
                  disabled={!ready || (submitted && running)}
                  onClick={forget}
                  className="text-xs bg-rose-600 hover:bg-rose-500 text-white font-semibold"
                >
                  Forget permanently
                </Button>
              </div>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
