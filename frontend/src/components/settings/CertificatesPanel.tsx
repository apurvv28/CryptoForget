import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { Certificate } from "@/lib/types";
import {
  certificateName,
  deletionRange,
  downloadCertificateImage,
  downloadSignedData,
  formatDateTime,
  humanize,
  qrDataUrl,
  summaryStats,
  verificationStatus,
} from "@/lib/certificate";
import {
  CalendarRange,
  Check,
  ChevronDown,
  Copy,
  Download,
  ExternalLink,
  FileBadge2,
  Loader2,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";

const TONE = {
  valid: { badge: "bg-emerald-50 text-emerald-700", Icon: ShieldCheck },
  revoked: { badge: "bg-rose-50 text-rose-700", Icon: ShieldAlert },
  other: { badge: "bg-amber-50 text-amber-700", Icon: ShieldAlert },
};

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-400">{label}</dt>
      <dd className="mt-0.5 text-sm text-slate-800">{children}</dd>
    </div>
  );
}

function QrCode({ url }: { url: string }) {
  const [src, setSrc] = useState("");
  useEffect(() => {
    let live = true;
    qrDataUrl(url).then((d) => live && setSrc(d)).catch(() => live && setSrc(""));
    return () => {
      live = false;
    };
  }, [url]);

  return (
    <div className="flex h-28 w-28 items-center justify-center rounded-xl border border-slate-200 bg-white p-1.5">
      {src ? (
        <img src={src} alt="QR code linking to this certificate's verification page" className="h-full w-full" />
      ) : (
        <Loader2 className="h-4 w-4 animate-spin text-slate-300" />
      )}
    </div>
  );
}

function CertificateCard({ cert }: { cert: Certificate }) {
  const [open, setOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);
  const status = verificationStatus(cert);
  const { badge, Icon } = TONE[status.tone];
  const range = deletionRange(cert);
  const stats = summaryStats(cert);
  const checks = Object.entries(cert.checks).filter(([, v]) => typeof v === "boolean") as Array<[string, boolean]>;

  const copyId = () => {
    navigator.clipboard.writeText(cert.certificate_id);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };

  const download = async () => {
    setBusy(true);
    try {
      await downloadCertificateImage(cert);
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className="overflow-hidden rounded-2xl border border-slate-200 bg-white transition hover:border-slate-300">
      <div className="flex flex-col gap-5 p-5 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0 flex-1 space-y-4">
          <div className="flex items-start gap-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-indigo-50 text-indigo-600">
              <FileBadge2 className="h-5 w-5" />
            </div>
            <div className="min-w-0">
              <h4 className="truncate text-[15px] font-semibold text-slate-900">{certificateName(cert)}</h4>
              <p className="mt-0.5 text-xs text-slate-500">Signed deletion record</p>
            </div>
          </div>

          <dl className="grid grid-cols-1 gap-x-6 gap-y-3 sm:grid-cols-2">
            <Field label="Certificate ID">
              <button
                onClick={copyId}
                title="Copy certificate ID"
                className="inline-flex max-w-full items-center gap-1.5 font-mono text-xs text-slate-700 hover:text-indigo-600 cursor-pointer"
              >
                <span className="truncate">{cert.certificate_id}</span>
                {copied ? <Check className="h-3 w-3 shrink-0 text-emerald-500" /> : <Copy className="h-3 w-3 shrink-0" />}
              </button>
            </Field>
            <Field label="Issued">{formatDateTime(cert.issued_at)}</Field>
            <Field label="Deleted data">
              <span className="inline-flex items-center gap-1.5">
                <CalendarRange className="h-3.5 w-3.5 text-slate-400" />
                {range ?? <span className="text-slate-400">Not recorded</span>}
              </span>
            </Field>
            <Field label="Verification status">
              <span className={cn("inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium", badge)}>
                <Icon className="h-3 w-3" />
                {status.label}
              </span>
            </Field>
            <Field label="Deleted from shard(s)">
              {cert.affected_shards && cert.affected_shards.length > 0 ? (
                <span className="font-mono text-xs text-slate-700">
                  {cert.affected_shards.map((s) => `Shard ${s}`).join(", ")}
                </span>
              ) : (
                <span className="text-slate-400">No shards affected</span>
              )}
            </Field>
          </dl>

          {stats.length > 0 && (
            <div className="flex flex-wrap gap-2">
              {stats.map((s) => (
                <span key={s.label} className="rounded-lg bg-slate-50 px-2.5 py-1 text-xs text-slate-600">
                  <strong className="font-semibold text-slate-900">{s.value}</strong> {s.label.toLowerCase()}
                </span>
              ))}
            </div>
          )}
        </div>

        <div className="flex shrink-0 flex-row items-center gap-3 sm:flex-col sm:items-center">
          <QrCode url={cert.verification_url} />
          <p className="max-w-[7rem] text-center text-[11px] leading-snug text-slate-400">Scan to verify authenticity</p>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2 border-t border-slate-100 bg-slate-50/50 px-5 py-3">
        <Button variant="accent" size="sm" onClick={download} disabled={busy}>
          {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />}
          Download certificate
        </Button>
        <a
          href={cert.verification_url}
          target="_blank"
          rel="noreferrer"
          className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          Verify online <ExternalLink className="h-3 w-3" />
        </a>
        <button
          onClick={() => setOpen((v) => !v)}
          aria-expanded={open}
          className="ml-auto inline-flex items-center gap-1 text-xs font-medium text-slate-500 hover:text-slate-800 cursor-pointer"
        >
          Details
          <ChevronDown className={cn("h-3.5 w-3.5 transition-transform", open && "rotate-180")} />
        </button>
      </div>

      {open && (
        <div className="space-y-5 border-t border-slate-100 p-5">
          <dl className="grid grid-cols-1 gap-x-6 gap-y-3 sm:grid-cols-2">
            <Field label="Completed">{formatDateTime(cert.completion_timestamp)}</Field>
            <Field label="Policy version">{cert.policy_version}</Field>
            <Field label="Signature">
              {cert.signature_algorithm} · key {cert.signing_key_id}
            </Field>
            <Field label="Transparency log entry">#{cert.merkle_leaf_index}</Field>
            <div className="sm:col-span-2">
              <Field label="Evidence digest (SHA-256)">
                <span className="break-all font-mono text-xs text-slate-500">{cert.evidence_manifest_digest}</span>
              </Field>
            </div>
          </dl>

          {cert.operations.length > 0 && (
            <div>
              <p className="text-[11px] font-medium uppercase tracking-wide text-slate-400">Steps completed</p>
              <ul className="mt-2 grid gap-1.5 sm:grid-cols-2">
                {cert.operations.map((op) => (
                  <li key={op} className="flex items-center gap-2 text-sm text-slate-600">
                    <Check className="h-3.5 w-3.5 shrink-0 text-emerald-500" />
                    {humanize(op)}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {checks.length > 0 && (
            <div>
              <p className="text-[11px] font-medium uppercase tracking-wide text-slate-400">Checks</p>
              <ul className="mt-2 flex flex-wrap gap-2">
                {checks.map(([key, ok]) => (
                  <li
                    key={key}
                    className={cn(
                      "rounded-full px-2.5 py-1 text-xs",
                      ok ? "bg-emerald-50 text-emerald-700" : "bg-rose-50 text-rose-700"
                    )}
                  >
                    {humanize(key)}
                  </li>
                ))}
              </ul>
            </div>
          )}

          <button
            onClick={() => downloadSignedData(cert)}
            className="text-xs font-medium text-indigo-600 hover:text-indigo-500 cursor-pointer"
          >
            Save signed data for independent verification (.json)
          </button>
        </div>
      )}
    </li>
  );
}

export default function CertificatesPanel() {
  const [certs, setCerts] = useState<Certificate[] | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setError("");
    try {
      const res = await fetch("/api/v1/certificates");
      if (!res.ok) throw new Error();
      setCerts(await res.json());
    } catch {
      setError("Couldn't load certificates. Make sure the backend is running on port 8000.");
      setCerts([]);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <div className="space-y-6">
      <header className="flex items-start justify-between gap-4">
        <div>
          <h3 className="text-lg font-semibold text-slate-900">Certificates</h3>
          <p className="mt-1 text-sm text-slate-500">
            Each time you forget data, you get a signed certificate. Scan its QR code or open the link to verify it.
          </p>
        </div>
        <Button variant="outline" size="sm" onClick={load} title="Refresh">
          <RefreshCw className="h-3.5 w-3.5" />
          Refresh
        </Button>
      </header>

      {error && <p className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">{error}</p>}

      {certs === null ? (
        <div className="flex items-center justify-center py-16 text-slate-400">
          <Loader2 className="h-5 w-5 animate-spin" />
        </div>
      ) : certs.length === 0 ? (
        !error && (
          <div className="flex flex-col items-center rounded-2xl border border-dashed border-slate-200 px-6 py-14 text-center">
            <div className="flex h-11 w-11 items-center justify-center rounded-2xl bg-indigo-50 text-indigo-500">
              <FileBadge2 className="h-5 w-5" />
            </div>
            <p className="mt-3 text-sm font-medium text-slate-900">No certificates yet</p>
            <p className="mt-1 max-w-xs text-xs text-slate-500">
              When you use "Forget my data", a certificate shows up here once the deletion is verified.
            </p>
          </div>
        )
      ) : (
        <ul className="space-y-4">
          {certs.map((c) => (
            <CertificateCard key={c.certificate_id} cert={c} />
          ))}
        </ul>
      )}
    </div>
  );
}
