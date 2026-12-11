export interface ConsentStatus {
  training_consent: boolean;
  purpose: string;
  scope: string;
  policy_version: string;
  last_updated: string | null;
  events_count: number;
  history: Array<{
    id: number;
    status: string;
    effective_timestamp: string;
    audit_hash: string;
  }>;
}

export interface DataInventory {
  total_messages_stored: number;
  training_eligible_messages: number;
  messages_used_in_model: number;
  training_consent_active: boolean;
  categories: Array<{
    category: string;
    purpose: string;
    storage_location: string;
    retention_period: string;
    training_eligible: boolean;
    count: number;
  }>;
}

export interface MemoryStatus {
  model: string;
  models: string[];
  memory_layers: number;
  today: string;
  days: Array<{ date: string; count: number }>;
  job: { status: "idle" | "running" | "done" | "failed"; kind: "learn" | "forget" | null; message: string };
}

export interface Certificate {
  certificate_id: string;
  deletion_request_id: string;
  policy_version: string;
  status: string;
  issued_at: string;
  completion_timestamp: string;
  evidence_manifest_digest: string;
  signature: string;
  signing_key_id: string;
  signature_algorithm: string;
  merkle_leaf_index: number;
  merkle_root_hash: string;
  verification_url: string;
  is_revoked: boolean;
  operations: string[];
  checks: Record<string, unknown>;
  deletion_label: string | null;
  deleted_from: string | null;
  deleted_to: string | null;
  messages_deleted: number | null;
  facts_deleted: number | null;
  models_verified: number | null;
  affected_shards?: number[];
}
