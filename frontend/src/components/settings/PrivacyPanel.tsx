import { useState } from "react";
import { cn } from "@/lib/utils";
import type { ConsentStatus, DataInventory } from "@/lib/types";
import { ChevronDown, ShieldCheck, ShieldAlert } from "lucide-react";

interface PrivacyPanelProps {
  consentStatus: ConsentStatus | null;
  dataInventory: DataInventory | null;
  isUpdating: boolean;
  onToggleConsent: (next: boolean) => void;
}

export default function PrivacyPanel({
  consentStatus,
  dataInventory,
  isUpdating,
  onToggleConsent,
}: PrivacyPanelProps) {
  const [showLog, setShowLog] = useState(false);
  const on = consentStatus?.training_consent ?? false;

  return (
    <div className="space-y-6">
      <header>
        <h3 className="text-lg font-semibold text-slate-900">Privacy & training</h3>
        <p className="mt-1 text-sm text-slate-500">Choose how your conversations are used and see what's stored.</p>
      </header>

      {/* Consent toggle */}
      <section className="rounded-2xl border border-slate-200 p-5">
        <div className="flex items-start justify-between gap-4">
          <div className="flex gap-3">
            <div
              className={cn(
                "flex h-10 w-10 shrink-0 items-center justify-center rounded-xl",
                on ? "bg-amber-50 text-amber-600" : "bg-emerald-50 text-emerald-600"
              )}
            >
              {on ? <ShieldAlert className="h-5 w-5" /> : <ShieldCheck className="h-5 w-5" />}
            </div>
            <div>
              <p className="text-sm font-medium text-slate-900">Use my chats to improve the model</p>
              <p className="mt-0.5 text-xs text-slate-500">
                {on
                  ? "On. New conversations can be used to fine-tune the model."
                  : "Off (default). Your conversations are never used for training."}
              </p>
            </div>
          </div>
          <button
            role="switch"
            aria-checked={on}
            aria-label="Training consent"
            disabled={isUpdating || !consentStatus}
            onClick={() => onToggleConsent(!on)}
            className={cn(
              "relative h-6 w-11 shrink-0 rounded-full transition-colors cursor-pointer disabled:cursor-wait disabled:opacity-60",
              on ? "bg-indigo-600" : "bg-slate-200"
            )}
          >
            <span
              className={cn(
                "absolute left-0.5 top-0.5 h-5 w-5 rounded-full bg-white shadow transition-transform",
                on && "translate-x-5"
              )}
            />
          </button>
        </div>
        <p className="mt-4 rounded-xl bg-slate-50 px-3.5 py-2.5 text-xs leading-relaxed text-slate-500">
          Turning this off takes effect immediately: future conversations are excluded from every new training
          run. Policy version {consentStatus?.policy_version || "1.0"}.
        </p>
      </section>

      {/* Data inventory */}
      {dataInventory && (
        <section className="space-y-3">
          <p className="text-sm font-medium text-slate-900">Your data</p>
          <div className="grid grid-cols-3 gap-3">
            {[
              { label: "Messages stored", value: dataInventory.total_messages_stored },
              { label: "Training eligible", value: dataInventory.training_eligible_messages },
              { label: "Used in model", value: dataInventory.messages_used_in_model },
            ].map((s) => (
              <div key={s.label} className="rounded-2xl border border-slate-200 p-4">
                <p className="text-2xl font-semibold text-slate-900">{s.value}</p>
                <p className="mt-0.5 text-xs text-slate-500">{s.label}</p>
              </div>
            ))}
          </div>

          <div className="divide-y divide-slate-100 rounded-2xl border border-slate-200">
            {dataInventory.categories.map((cat) => (
              <div key={cat.category} className="flex items-center gap-3 px-4 py-3 text-sm">
                <div className="min-w-0 flex-1">
                  <p className="font-medium text-slate-800">{cat.category}</p>
                  <p className="text-xs text-slate-500">Kept for {cat.retention_period}</p>
                </div>
                <span
                  className={cn(
                    "rounded-full px-2 py-0.5 text-[11px] font-medium",
                    cat.training_eligible ? "bg-amber-50 text-amber-700" : "bg-slate-100 text-slate-500"
                  )}
                >
                  {cat.training_eligible ? "Training eligible" : "Excluded"}
                </span>
                <span className="w-10 text-right font-mono text-xs text-slate-500">{cat.count}</span>
              </div>
            ))}
          </div>
        </section>
      )}

      {/* Consent log */}
      {consentStatus && consentStatus.history.length > 0 && (
        <section className="rounded-2xl border border-slate-200">
          <button
            onClick={() => setShowLog((v) => !v)}
            className="flex w-full items-center justify-between px-4 py-3 text-sm font-medium text-slate-900 cursor-pointer"
          >
            Consent history
            <span className="flex items-center gap-2 text-xs font-normal text-slate-400">
              {consentStatus.history.length} events
              <ChevronDown className={cn("h-4 w-4 transition-transform", showLog && "rotate-180")} />
            </span>
          </button>
          {showLog && (
            <ul className="max-h-48 divide-y divide-slate-100 overflow-y-auto border-t border-slate-100 scroll-thin">
              {consentStatus.history.map((ev) => (
                <li key={ev.id} className="flex items-center justify-between gap-3 px-4 py-2.5 text-xs">
                  <span className="flex items-center gap-2">
                    <span
                      className={cn(
                        "rounded-full px-2 py-0.5 font-medium capitalize",
                        ev.status === "granted" ? "bg-amber-50 text-amber-700" : "bg-emerald-50 text-emerald-700"
                      )}
                    >
                      {ev.status}
                    </span>
                    <span className="text-slate-500">{new Date(ev.effective_timestamp).toLocaleString()}</span>
                  </span>
                  <span className="font-mono text-[11px] text-slate-400" title={ev.audit_hash}>
                    {ev.audit_hash.substring(0, 12)}…
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}
    </div>
  );
}
