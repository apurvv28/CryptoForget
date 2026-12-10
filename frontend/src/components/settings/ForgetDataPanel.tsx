import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { MemoryStatus } from "@/lib/types";
import {
  AlertTriangle,
  CalendarDays,
  CheckCircle2,
  Circle,
  ExternalLink,
  Loader2,
  Trash2,
  XCircle,
} from "lucide-react";

interface ForgetDataPanelProps {
  status: MemoryStatus | null;
  refresh: () => Promise<void>;
  onForgotten: () => void;
  onShowCertificates: () => void;
}

interface DeletionState {
  status: string;
  certificate_id: string | null;
  error: string | null;
}

const dateInput =
  "h-10 w-full rounded-xl border border-slate-200 bg-white px-3 text-sm text-slate-900 outline-none transition focus:border-indigo-400 focus:ring-2 focus:ring-indigo-100";

function formatDay(iso: string) {
  return new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

export default function ForgetDataPanel({
  status,
  refresh,
  onForgotten,
  onShowCertificates,
}: ForgetDataPanelProps) {
  const [mode, setMode] = useState<"single" | "range">("single");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [submitted, setSubmitted] = useState(false);
  const [requestId, setRequestId] = useState("");
  const [deletion, setDeletion] = useState<DeletionState | null>(null);

  // Follow the deletion request until its certificate is issued
  useEffect(() => {
    if (!requestId) return;
    let timer: ReturnType<typeof setInterval> | undefined;
    const poll = async () => {
      try {
        const res = await fetch(`/api/v1/memory/deletions/${requestId}`);
        if (!res.ok) return;
        const data = await res.json();
        setDeletion(data);
        if (data.certificate_id || data.status === "VERIFICATION_FAILED") clearInterval(timer);
      } catch {
        // retried on the next tick
      }
    };
    timer = setInterval(poll, 2000);
    poll();
    return () => clearInterval(timer);
  }, [requestId]);

  const job = status?.job;
  const running = job?.status === "running";
  const ready = from !== "" && (mode === "single" || (to !== "" && from <= to));
  const toDate = mode === "single" ? from : to;

  const reset = () => {
    setNotice("");
    setError("");
    setSubmitted(false);
    setRequestId("");
    setDeletion(null);
    setConfirmed(false);
  };

  const forget = async () => {
    reset();
    setBusy(true);
    try {
      const res = await fetch("/api/v1/memory/forget", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ from_date: from, to_date: toDate }),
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
      onForgotten();
      await refresh();
      setRequestId(data.deletion_request_id);
      // Retraining progress is shown only when learned memory was affected
      if (data.facts_deleted > 0) setSubmitted(true);
      else setNotice(data.message);
    } catch {
      setError("Cannot reach the backend on port 8000.");
    } finally {
      setBusy(false);
    }
  };

  const rangeLabel = !ready
    ? null
    : mode === "single" || from === to
    ? formatDay(from)
    : `${formatDay(from)} – ${formatDay(to)}`;

  // Progress steps, shown once a deletion is underway
  type StepState = "done" | "active" | "pending" | "failed" | "skipped";
  const retrainState: StepState = !submitted
    ? "skipped"
    : job?.status === "failed"
    ? "failed"
    : running
    ? "active"
    : "done";
  const certState: StepState = deletion?.certificate_id
    ? "done"
    : deletion?.error || deletion?.status === "VERIFICATION_FAILED"
    ? "failed"
    : "active";
  const steps: Array<{ label: string; detail: string; state: StepState }> = [
    { label: "Chats deleted", detail: "Messages from the selected dates were removed.", state: "done" },
    {
      label: "Memory retrained",
      detail:
        retrainState === "skipped"
          ? "Nothing was learned from these chats, so no retraining is needed."
          : job?.message || "Retraining only the affected memory shards.",
      state: retrainState,
    },
    {
      label: "Certificate issued",
      detail:
        certState === "done"
          ? "A signed deletion certificate is ready."
          : deletion?.error ?? "Issued after every model passes its checks.",
      state: certState,
    },
  ];

  return (
    <div className="space-y-6">
      <header>
        <h3 className="text-lg font-semibold text-slate-900">Forget my data</h3>
        <p className="mt-1 text-sm text-slate-500">
          Permanently delete your chats from chosen dates, along with everything the assistant learned from
          them. You'll receive a signed certificate as proof.
        </p>
      </header>

      {/* Step 1: choose dates */}
      <section className="rounded-2xl border border-slate-200 p-5 space-y-4">
        <div className="flex items-center justify-between gap-3">
          <div className="flex items-center gap-2 text-sm font-medium text-slate-900">
            <span className="flex h-6 w-6 items-center justify-center rounded-full bg-indigo-50 text-xs font-semibold text-indigo-600">
              1
            </span>
            Choose what to forget
          </div>
          <div className="inline-flex rounded-lg bg-slate-100 p-0.5 text-xs">
            {(["single", "range"] as const).map((m) => (
              <button
                key={m}
                onClick={() => {
                  setMode(m);
                  setConfirmed(false);
                }}
                className={cn(
                  "rounded-md px-3 py-1.5 font-medium transition cursor-pointer",
                  mode === m ? "bg-white text-slate-900 shadow-sm" : "text-slate-500 hover:text-slate-800"
                )}
              >
                {m === "single" ? "Single day" : "Date range"}
              </button>
            ))}
          </div>
        </div>

        <div className={cn("grid gap-3", mode === "range" ? "sm:grid-cols-2" : "sm:grid-cols-1")}>
          <label className="space-y-1.5">
            <span className="text-xs font-medium text-slate-500">{mode === "single" ? "Date" : "From"}</span>
            <input
              type="date"
              className={dateInput}
              max={status?.today}
              value={from}
              onChange={(e) => {
                setFrom(e.target.value);
                setConfirmed(false);
              }}
            />
          </label>
          {mode === "range" && (
            <label className="space-y-1.5">
              <span className="text-xs font-medium text-slate-500">To</span>
              <input
                type="date"
                className={dateInput}
                min={from}
                max={status?.today}
                value={to}
                onChange={(e) => {
                  setTo(e.target.value);
                  setConfirmed(false);
                }}
              />
            </label>
          )}
        </div>

        <div className="space-y-2">
          <p className="text-xs font-medium text-slate-500">Days with learned memory</p>
          {status?.days.length ? (
            <div className="flex flex-wrap gap-2">
              {status.days.map((d) => (
                <button
                  key={d.date}
                  onClick={() => {
                    setMode("single");
                    setFrom(d.date);
                    setConfirmed(false);
                  }}
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs transition cursor-pointer",
                    mode === "single" && from === d.date
                      ? "border-indigo-300 bg-indigo-50 text-indigo-700"
                      : "border-slate-200 text-slate-600 hover:border-slate-300 hover:bg-slate-50"
                  )}
                >
                  <CalendarDays className="h-3 w-3" />
                  {formatDay(d.date)}
                  <span className="text-slate-400">· {d.count}</span>
                </button>
              ))}
            </div>
          ) : (
            <p className="text-xs text-slate-400">
              Nothing has been learned yet. Chats can still be deleted by date.
            </p>
          )}
        </div>
      </section>

      {/* Step 2: confirm */}
      <section className="rounded-2xl border border-rose-100 bg-rose-50/40 p-5 space-y-4">
        <div className="flex items-center gap-2 text-sm font-medium text-slate-900">
          <span className="flex h-6 w-6 items-center justify-center rounded-full bg-rose-100 text-xs font-semibold text-rose-600">
            2
          </span>
          Confirm
        </div>
        <div className="flex gap-3 text-sm text-slate-600">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-500" />
          <p>
            {rangeLabel ? (
              <>
                All chats from <strong className="text-slate-900">{rangeLabel}</strong> and anything learned
                from them will be deleted. Only the affected memory shards are retrained.
              </>
            ) : (
              "Pick a date above to see what will be deleted."
            )}{" "}
            This can't be undone.
          </p>
        </div>
        <label className="flex items-center gap-2.5 text-sm text-slate-700 cursor-pointer select-none">
          <input
            type="checkbox"
            checked={confirmed}
            disabled={!ready}
            onChange={(e) => setConfirmed(e.target.checked)}
            className="h-4 w-4 rounded border-slate-300 accent-rose-600"
          />
          I understand this is permanent
        </label>
        <div className="flex justify-end">
          <Button
            variant="danger"
            disabled={!ready || !confirmed || busy || (submitted && running)}
            onClick={forget}
          >
            {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Trash2 className="h-4 w-4" />}
            Forget permanently
          </Button>
        </div>
      </section>

      {notice && (
        <p className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800">{notice}</p>
      )}
      {error && (
        <p className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">{error}</p>
      )}

      {/* Progress */}
      {requestId && (
        <section className="rounded-2xl border border-slate-200 p-5 space-y-4">
          <p className="text-sm font-medium text-slate-900">Progress</p>
          <ol className="space-y-3">
            {steps.map((s) => (
              <li key={s.label} className="flex gap-3">
                <StepIcon state={s.state} />
                <div>
                  <p
                    className={cn(
                      "text-sm font-medium",
                      s.state === "skipped" ? "text-slate-400" : "text-slate-900"
                    )}
                  >
                    {s.label}
                  </p>
                  <p className={cn("text-xs", s.state === "failed" ? "text-rose-600" : "text-slate-500")}>
                    {s.detail}
                  </p>
                </div>
              </li>
            ))}
          </ol>
          {deletion?.certificate_id && (
            <div className="flex flex-wrap items-center gap-2 border-t border-slate-100 pt-4">
              <a
                href={`/verify/${deletion.certificate_id}`}
                target="_blank"
                rel="noreferrer"
                className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-indigo-600 px-4 text-sm font-medium text-white hover:bg-indigo-500"
              >
                View certificate <ExternalLink className="h-3.5 w-3.5" />
              </a>
              <Button variant="ghost" onClick={onShowCertificates}>
                All certificates
              </Button>
            </div>
          )}
        </section>
      )}
    </div>
  );
}

function StepIcon({ state }: { state: "done" | "active" | "pending" | "failed" | "skipped" }) {
  if (state === "done") return <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0 text-emerald-500" />;
  if (state === "active") return <Loader2 className="mt-0.5 h-5 w-5 shrink-0 animate-spin text-indigo-500" />;
  if (state === "failed") return <XCircle className="mt-0.5 h-5 w-5 shrink-0 text-rose-500" />;
  return <Circle className="mt-0.5 h-5 w-5 shrink-0 text-slate-300" />;
}
