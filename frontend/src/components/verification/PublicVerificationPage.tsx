import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Copy,
  Download,
  Key,
  Layers,
  Loader2,
  Lock,
  ShieldCheck,
  ShieldAlert,
} from "lucide-react";

interface PublicVerificationData {
  certificate_id: string;
  request_id: string;
  verification_status: string; // "VALID_COMPLETED" | "VALID_PENDING" | "INVALID"
  signature_valid: boolean;
  merkle_inclusion_valid: boolean;
  issued_at: string;
  completion_timestamp: string;
  policy_version: string;
  signing_key_id: string;
  signature_algorithm: string;
  evidence_manifest_digest: string;
  merkle_root_hash: string;
  merkle_leaf_index: number;
  operations: string[];
  policy_checks: Record<string, boolean>;
  affected_shards?: number[];
  trust_notice: string;
}

interface PublicVerificationPageProps {
  certificateId: string;
  onBack?: () => void;
}

export default function PublicVerificationPage({
  certificateId,
  onBack,
}: PublicVerificationPageProps) {
  const [data, setData] = useState<PublicVerificationData | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    async function fetchVerification() {
      setIsLoading(true);
      try {
        const res = await fetch(`/api/v1/verify/${certificateId}`);
        if (res.ok) {
          const resJson = await res.json();
          setData(resJson);
        }
      } catch {
        // network error
      } finally {
        setIsLoading(false);
      }
    }

    if (certificateId) {
      fetchVerification();
    }
  }, [certificateId]);

  const copyToClipboard = () => {
    if (!data) return;
    navigator.clipboard.writeText(JSON.stringify(data, null, 2));
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const downloadJson = () => {
    if (!data) return;
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `certificate_${data.certificate_id}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const isValid = data?.verification_status === "VALID_COMPLETED";

  return (
    <div className="min-h-screen w-full px-4 py-6 sm:px-8 sm:py-10">
      <div className="mx-auto w-full max-w-4xl space-y-5">
        {/* Navigation */}
        <div className="flex items-center justify-between">
          <Button variant="outline" size="sm" onClick={onBack || (() => window.location.assign("/"))}>
            <ArrowLeft className="h-4 w-4" />
            Back to chat
          </Button>
          <div className="hidden items-center gap-1.5 text-xs text-slate-500 sm:flex">
            <Lock className="h-3.5 w-3.5 text-emerald-500" />
            RFC 8785 · Ed25519 · Merkle log
          </div>
        </div>

        <div className="overflow-hidden rounded-3xl border border-slate-200 bg-white shadow-[0_12px_40px_-16px_rgba(15,23,42,0.15)]">
          {/* Header */}
          <div className="flex flex-col gap-4 border-b border-slate-100 px-6 py-5 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-center gap-3">
              <img src="/logo-mark.png" alt="CryptoForget" className="h-11 w-11 object-contain mix-blend-multiply" />
              <div className="min-w-0">
                <h1 className="text-lg font-semibold text-slate-900">Deletion certificate</h1>
                <p className="truncate font-mono text-xs text-slate-400">{certificateId}</p>
              </div>
            </div>
            <div className="flex items-center gap-2">
              <Button variant="outline" size="sm" onClick={copyToClipboard} disabled={!data}>
                <Copy className="h-3.5 w-3.5" />
                {copied ? "Copied" : "Copy JSON"}
              </Button>
              <Button variant="outline" size="sm" onClick={downloadJson} disabled={!data}>
                <Download className="h-3.5 w-3.5" />
                Download
              </Button>
            </div>
          </div>

          <div className="space-y-6 p-6">
            {isLoading ? (
              <div className="flex flex-col items-center justify-center space-y-3 py-16 text-center">
                <Loader2 className="h-7 w-7 animate-spin text-indigo-500" />
                <p className="text-sm text-slate-500">Checking the signature and Merkle proof…</p>
              </div>
            ) : !data ? (
              <div className="space-y-2 py-14 text-center">
                <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-2xl bg-rose-50 text-rose-500">
                  <AlertTriangle className="h-5 w-5" />
                </div>
                <p className="text-base font-semibold text-slate-900">Certificate not found</p>
                <p className="text-sm text-slate-500">
                  No certificate matching {certificateId} is in the public transparency registry.
                </p>
              </div>
            ) : (
              <>
                {/* Result */}
                <div
                  className={cn(
                    "flex items-start gap-3 rounded-2xl border p-4",
                    isValid ? "border-emerald-200 bg-emerald-50/60" : "border-rose-200 bg-rose-50/60"
                  )}
                >
                  {isValid ? (
                    <ShieldCheck className="h-6 w-6 shrink-0 text-emerald-600" />
                  ) : (
                    <ShieldAlert className="h-6 w-6 shrink-0 text-rose-600" />
                  )}
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className={cn("text-sm font-semibold", isValid ? "text-emerald-800" : "text-rose-800")}>
                        {isValid ? "Verified" : "Not verified"}
                      </span>
                      <span className="rounded-full bg-white px-2 py-0.5 font-mono text-[11px] text-slate-600 ring-1 ring-slate-200">
                        {data.verification_status}
                      </span>
                    </div>
                    <p className="mt-1 text-sm text-slate-600">{data.trust_notice}</p>
                  </div>
                </div>

                {/* Checks */}
                <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
                  <Stat
                    label="Ed25519 signature"
                    ok={data.signature_valid}
                    value={data.signature_valid ? "Authentic" : "Invalid"}
                    sub={`Key ${data.signing_key_id}`}
                  />
                  <Stat
                    label="Merkle inclusion"
                    ok={data.merkle_inclusion_valid}
                    value={data.merkle_inclusion_valid ? "Proven" : "Unverified"}
                    sub={`Leaf #${data.merkle_leaf_index}`}
                  />
                  <Stat label="Personal data" ok value="None exposed" sub="Zero PII in record" />
                  <div className="rounded-2xl border border-slate-200 p-3.5">
                    <p className="text-xs text-slate-500">Policy</p>
                    <p className="mt-1 text-sm font-semibold text-slate-900">Version {data.policy_version}</p>
                    <p className="mt-0.5 text-[11px] text-slate-400">Formal schema</p>
                  </div>
                </div>

                {/* Hashes & Shards */}
                <div className="space-y-3">
                  <div className="rounded-2xl border border-slate-200 p-4">
                    <div className="flex items-center justify-between gap-2 text-xs">
                      <span className="font-medium text-slate-700">Deleted from SISA shard(s)</span>
                      <span className="hidden text-slate-400 sm:inline">Affected training partitions</span>
                    </div>
                    <div className="mt-2 flex flex-wrap gap-2">
                      {data.affected_shards && data.affected_shards.length > 0 ? (
                        data.affected_shards.map((shard) => (
                          <span
                            key={shard}
                            className="inline-flex items-center rounded-full bg-indigo-50 px-3 py-1 font-mono text-xs font-medium text-indigo-700 ring-1 ring-indigo-200/70"
                          >
                            Shard {shard}
                          </span>
                        ))
                      ) : (
                        <span className="text-xs text-slate-500">No shards affected (no learned facts in scope)</span>
                      )}
                    </div>
                  </div>
                  <Hash label="Evidence manifest digest (SHA-256)" hint="RFC 8785 canonical JSON" value={data.evidence_manifest_digest} />
                  <Hash label="Transparency log root hash" hint="Append-only tree root" value={data.merkle_root_hash} />
                </div>

                {/* Operations & checks */}
                <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                  <div className="space-y-3 rounded-2xl border border-slate-200 p-4">
                    <p className="flex items-center gap-1.5 text-sm font-medium text-slate-900">
                      <Layers className="h-4 w-4 text-slate-400" /> Certified operations
                    </p>
                    <ul className="space-y-2">
                      {data.operations.map((op, idx) => (
                        <li key={idx} className="flex items-center gap-2 text-sm text-slate-600">
                          <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-500" />
                          <span className="font-mono text-xs">{op}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                  <div className="space-y-3 rounded-2xl border border-slate-200 p-4">
                    <p className="flex items-center gap-1.5 text-sm font-medium text-slate-900">
                      <Key className="h-4 w-4 text-slate-400" /> Policy checks
                    </p>
                    <div className="divide-y divide-slate-100">
                      {Object.entries(data.policy_checks).map(([key, val]) => (
                        <div key={key} className="flex items-center justify-between py-1.5 text-xs">
                          <span className="font-mono text-slate-600">{key}</span>
                          <span
                            className={cn(
                              "rounded-full px-2 py-0.5 font-medium",
                              val ? "bg-emerald-50 text-emerald-700" : "bg-rose-50 text-rose-700"
                            )}
                          >
                            {val ? "Passed" : "Failed"}
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                </div>

                <p className="rounded-2xl bg-slate-50 p-4 text-xs leading-relaxed text-slate-500">
                  <strong className="text-slate-700">What this proves:</strong> a valid signature and Merkle inclusion
                  proof confirm that CryptoForget's verification authority signed this certificate, and that the
                  certified data removal and SISA retraining passed the stated policy checks. It is evidence that the
                  process ran under policy, not a mathematical guarantee that no residual information remains in
                  model weights.
                </p>
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

function Stat({ label, ok, value, sub }: { label: string; ok: boolean; value: string; sub: string }) {
  return (
    <div className="rounded-2xl border border-slate-200 p-3.5">
      <p className="text-xs text-slate-500">{label}</p>
      <p className={cn("mt-1 flex items-center gap-1 text-sm font-semibold", ok ? "text-emerald-600" : "text-rose-600")}>
        {ok ? <CheckCircle2 className="h-4 w-4" /> : <AlertTriangle className="h-4 w-4" />}
        {value}
      </p>
      <p className="mt-0.5 truncate font-mono text-[11px] text-slate-400" title={sub}>
        {sub}
      </p>
    </div>
  );
}

function Hash({ label, hint, value }: { label: string; hint: string; value: string }) {
  return (
    <div className="rounded-2xl border border-slate-200 p-4">
      <div className="flex items-center justify-between gap-2 text-xs">
        <span className="font-medium text-slate-700">{label}</span>
        <span className="hidden text-slate-400 sm:inline">{hint}</span>
      </div>
      <p className="mt-1.5 select-all break-all font-mono text-xs text-slate-500">{value}</p>
    </div>
  );
}
