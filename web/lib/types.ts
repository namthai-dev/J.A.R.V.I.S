export type JsonObject = Record<string, any>;

export type ViewKey = "overview" | "chat" | "ask" | "records" | "crawls" | "brain" | "sources";

export const VIEWS: ViewKey[] = [
  "overview",
  "chat",
  "ask",
  "records",
  "crawls",
  "brain",
  "sources",
];

export interface I18nData {
  default: string;
  languages: Record<string, string>;
  translations: Record<string, Record<string, string>>;
}

export interface SupervisorState {
  available?: boolean;
  workers?: JsonObject[];
  processes?: JsonObject[];
  error?: string;
}

export interface DashboardData {
  supervisor: SupervisorState;
  sources: JsonObject[];
  configured_sources: JsonObject[];
  runs: JsonObject[];
  brain: JsonObject;
  totals: JsonObject;
  sources_error?: string | null;
  record_counts: Record<string, number>;
  settings: JsonObject | null;
  config_dir: string;
  data_dir: string;
  snapshot_mode?: boolean;
  snapshot_generated_at?: string;
}

export interface InsightVersion {
  headline?: string;
  content?: string;
  generated_at?: string;
  model?: string;
}

export interface InsightRecord {
  id?: string;
  date?: string;
  status?: string;
  generated_at?: string;
  headline?: string;
  content?: string;
  stats?: JsonObject;
  versions?: Record<string, InsightVersion>;
  [key: string]: any;
}

export interface InsightPayload {
  latest: InsightRecord | null;
  version: InsightVersion | null;
  shown_language: string;
  today: string;
  history: JsonObject[];
  needs_generation: boolean;
}

export interface RecordsPayload {
  source_id: string;
  total: number;
  shown: number;
  records: JsonObject[];
  rows: JsonObject[];
}

export interface InvestigationRecord {
  id: string;
  topic: string;
  status: string;
  created_at?: string;
  completed_at?: string;
  cycle_id?: string | null;
  response?: string | null;
  error?: string | null;
  warning?: string | null;
  sources_added?: string[];
  sources_updated?: string[];
  [key: string]: any;
}
