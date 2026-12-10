import { useEffect } from "react";
import { cn } from "@/lib/utils";
import type { ConsentStatus, DataInventory, MemoryStatus } from "@/lib/types";
import { FileBadge2, ShieldCheck, Trash2, X } from "lucide-react";
import PrivacyPanel from "./PrivacyPanel";
import ForgetDataPanel from "./ForgetDataPanel";
import CertificatesPanel from "./CertificatesPanel";

export type SettingsTab = "privacy" | "forget" | "certificates";

interface SettingsModalProps {
  tab: SettingsTab;
  onTabChange: (tab: SettingsTab) => void;
  onClose: () => void;
  consentStatus: ConsentStatus | null;
  dataInventory: DataInventory | null;
  isUpdatingConsent: boolean;
  onToggleConsent: (next: boolean) => void;
  memoryStatus: MemoryStatus | null;
  refreshMemory: () => Promise<void>;
  onForgotten: () => void;
}

const TABS: Array<{ id: SettingsTab; label: string; hint: string; icon: typeof ShieldCheck }> = [
  { id: "privacy", label: "Privacy & training", hint: "Consent and stored data", icon: ShieldCheck },
  { id: "forget", label: "Forget my data", hint: "Delete chats by date", icon: Trash2 },
  { id: "certificates", label: "Certificates", hint: "Proof of deletion", icon: FileBadge2 },
];

export default function SettingsModal(props: SettingsModalProps) {
  const { tab, onTabChange, onClose } = props;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/30 p-3 backdrop-blur-sm sm:p-6"
      onMouseDown={(e) => e.target === e.currentTarget && onClose()}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Settings"
        className="flex h-[min(720px,92vh)] w-full max-w-4xl flex-col overflow-hidden rounded-3xl border border-slate-200 bg-white shadow-2xl shadow-slate-900/10 md:flex-row"
      >
        {/* Tab navigation */}
        <nav className="shrink-0 border-b border-slate-100 bg-slate-50/60 p-3 md:w-64 md:border-b-0 md:border-r md:p-4">
          <div className="mb-3 hidden items-center justify-between px-2 md:flex">
            <p className="text-sm font-semibold text-slate-900">Settings</p>
          </div>
          <div className="flex gap-1 overflow-x-auto md:flex-col">
            {TABS.map((t) => {
              const Icon = t.icon;
              const active = tab === t.id;
              return (
                <button
                  key={t.id}
                  onClick={() => onTabChange(t.id)}
                  className={cn(
                    "flex shrink-0 items-center gap-3 rounded-xl px-3 py-2.5 text-left transition cursor-pointer",
                    active ? "bg-white shadow-sm ring-1 ring-slate-200" : "hover:bg-white/70"
                  )}
                >
                  <Icon
                    className={cn(
                      "h-4 w-4 shrink-0",
                      active ? (t.id === "forget" ? "text-rose-500" : "text-indigo-600") : "text-slate-400"
                    )}
                  />
                  <span>
                    <span className={cn("block text-sm", active ? "font-medium text-slate-900" : "text-slate-600")}>
                      {t.label}
                    </span>
                    <span className="hidden text-xs text-slate-400 md:block">{t.hint}</span>
                  </span>
                </button>
              );
            })}
          </div>
        </nav>

        {/* Content */}
        <div className="relative flex min-h-0 flex-1 flex-col">
          <button
            onClick={onClose}
            aria-label="Close settings"
            className="absolute right-4 top-4 z-10 rounded-lg p-1.5 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 cursor-pointer"
          >
            <X className="h-5 w-5" />
          </button>
          <div className="min-h-0 flex-1 overflow-y-auto p-6 pr-14 sm:p-8 sm:pr-16 scroll-thin">
            {tab === "privacy" && (
              <PrivacyPanel
                consentStatus={props.consentStatus}
                dataInventory={props.dataInventory}
                isUpdating={props.isUpdatingConsent}
                onToggleConsent={props.onToggleConsent}
              />
            )}
            {/* Stays mounted so a deletion in progress survives tab switches */}
            <div className={cn(tab !== "forget" && "hidden")}>
              <ForgetDataPanel
                status={props.memoryStatus}
                refresh={props.refreshMemory}
                onForgotten={props.onForgotten}
                onShowCertificates={() => onTabChange("certificates")}
              />
            </div>
            {tab === "certificates" && <CertificatesPanel />}
          </div>
        </div>
      </div>
    </div>
  );
}
