import QRCode from "qrcode";
import type { Certificate } from "./types";

/** "SOURCE_STORE_REDACTION" / "deployment_verified" -> "Source store redaction" */
export function humanize(key: string): string {
  const text = key.replace(/[_-]+/g, " ").trim().toLowerCase();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function formatDay(iso: string): string {
  const d = /^\d{4}-\d{2}-\d{2}$/.test(iso) ? new Date(`${iso}T00:00:00`) : new Date(iso);
  return d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

export function formatDateTime(iso: string): string {
  // The API sends UTC timestamps without a zone marker
  const d = new Date(/[zZ]|[+-]\d{2}:?\d{2}$/.test(iso) ? iso : `${iso}Z`);
  return d.toLocaleString(undefined, {
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/** The deleted dates as text, or null when the certificate does not record them. */
export function deletionRange(c: Certificate): string | null {
  if (c.deleted_from && c.deleted_to) {
    return c.deleted_from === c.deleted_to
      ? formatDay(c.deleted_from)
      : `${formatDay(c.deleted_from)} – ${formatDay(c.deleted_to)}`;
  }
  return c.deletion_label;
}

export function certificateName(c: Certificate): string {
  const range = deletionRange(c);
  return range ? `Data deletion · ${range}` : "Data deletion certificate";
}

export type StatusTone = "valid" | "revoked" | "other";

export function verificationStatus(c: Certificate): { label: string; tone: StatusTone } {
  if (c.is_revoked) return { label: "Revoked", tone: "revoked" };
  if (c.status.startsWith("VALID")) return { label: "Verified", tone: "valid" };
  return { label: humanize(c.status), tone: "other" };
}

/** Facts shown as chips, only for the values the certificate actually contains. */
export function summaryStats(c: Certificate): Array<{ label: string; value: number }> {
  const stats: Array<{ label: string; value: number | null }> = [
    { label: "Messages deleted", value: c.messages_deleted },
    { label: "Learned items forgotten", value: c.facts_deleted },
    { label: "Models verified", value: c.models_verified },
  ];
  return stats.filter((s): s is { label: string; value: number } => s.value !== null);
}

export function qrDataUrl(text: string, width = 320): Promise<string> {
  return QRCode.toDataURL(text, {
    width,
    margin: 1,
    errorCorrectionLevel: "M",
    color: { dark: "#1e1b4b", light: "#ffffff" },
  });
}

function loadImage(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = reject;
    img.src = src;
  });
}

function save(href: string, filename: string) {
  const a = document.createElement("a");
  a.href = href;
  a.download = filename;
  a.click();
}

/** Signed certificate data, for anyone who wants to verify it independently. */
export function downloadSignedData(c: Certificate) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(c, null, 2)], { type: "application/json" }));
  save(url, `${c.certificate_id}.json`);
  URL.revokeObjectURL(url);
}

/** Draws a printable certificate (with its QR code) and downloads it as a PNG. */
export async function downloadCertificateImage(c: Certificate) {
  const W = 1240;
  const H = 1000;
  const scale = 2;
  const canvas = document.createElement("canvas");
  canvas.width = W * scale;
  canvas.height = H * scale;
  const g = canvas.getContext("2d")!;
  g.scale(scale, scale);
  const font = (size: number, weight = 400) => `${weight} ${size}px Inter, "Segoe UI", Arial, sans-serif`;

  g.fillStyle = "#ffffff";
  g.fillRect(0, 0, W, H);
  g.strokeStyle = "#c7d2fe";
  g.lineWidth = 3;
  g.strokeRect(30, 30, W - 60, H - 60);
  g.strokeStyle = "#e0e7ff";
  g.lineWidth = 1;
  g.strokeRect(42, 42, W - 84, H - 84);

  const status = verificationStatus(c);
  const range = deletionRange(c);
  g.textBaseline = "alphabetic";

  g.fillStyle = "#4f46e5";
  g.font = font(15, 600);
  g.fillText("CRYPTOFORGET", 90, 110);
  g.fillStyle = "#0f172a";
  g.font = font(40, 700);
  g.fillText("Certificate of data deletion", 90, 170);
  g.fillStyle = "#64748b";
  g.font = font(17);
  g.fillText("Signed proof that the data below was permanently deleted.", 90, 205);

  const rows: Array<[string, string]> = [
    ["Certificate", certificateName(c)],
    ["Certificate ID", c.certificate_id],
    ["Issued", formatDateTime(c.issued_at)],
    ["Deleted data", range ?? "Not recorded"],
    ["Status", status.label],
    ...summaryStats(c).map((s): [string, string] => [s.label, String(s.value)]),
  ];
  let y = 280;
  for (const [label, value] of rows) {
    g.fillStyle = "#94a3b8";
    g.font = font(14, 500);
    g.fillText(label.toUpperCase(), 90, y);
    g.fillStyle = label === "Status" ? (status.tone === "valid" ? "#059669" : "#e11d48") : "#0f172a";
    g.font = font(22, 500);
    g.fillText(value, 90, y + 28);
    y += 64;
  }

  const qr = await loadImage(await qrDataUrl(c.verification_url, 520));
  g.drawImage(qr, W - 90 - 260, 260, 260, 260);
  g.fillStyle = "#0f172a";
  g.font = font(16, 600);
  g.textAlign = "center";
  g.fillText("Scan to verify authenticity", W - 90 - 130, 558);
  g.fillStyle = "#64748b";
  g.font = font(12);
  g.fillText(c.verification_url, W - 90 - 130, 580, 300);
  g.textAlign = "left";

  g.fillStyle = "#94a3b8";
  g.font = font(12);
  g.fillText(`Signature: ${c.signature_algorithm} · key ${c.signing_key_id} · policy v${c.policy_version}`, 90, H - 100);
  g.fillText(`Evidence digest (SHA-256): ${c.evidence_manifest_digest}`, 90, H - 78);

  save(canvas.toDataURL("image/png"), `${c.certificate_id}.png`);
}
