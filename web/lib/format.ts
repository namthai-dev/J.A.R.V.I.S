import type { Translate } from "./i18n";
import type { JsonObject } from "./types";

export const HEALTH_KEYS: Record<string, string> = {
  healthy: "health.healthy",
  "duplicate-heavy": "health.duplicate-heavy",
  failed: "health.failed",
  disabled: "health.disabled",
  idle: "health.idle",
};

export const STATUS_KEYS: Record<string, string> = {
  ok: "status.ok",
  failed: "status.failed",
  skipped: "status.skipped",
  running: "status.running",
  starting: "status.starting",
  "no worker": "status.no_worker",
  stopped: "status.stopped",
  unknown: "status.unknown",
};

export const REASON_KEYS: Record<string, string> = {
  timer: "reason.timer",
  worker_completed: "reason.worker_completed",
  investigation: "reason.investigation",
  manual: "reason.manual",
};

export const RECORD_COLUMN_KEYS: Record<string, string> = {
  collected_at: "col.collected_at",
  source_id: "col.source_id",
  run_id: "col.run_id",
  via: "col.via",
  title: "col.title",
  url: "col.url",
  summary: "col.summary_text",
  author: "col.author",
  published_at: "col.published_at",
  description: "col.description",
  name: "col.name",
  score: "col.score",
  comments: "col.comments",
  category: "col.category",
  tags: "col.tags",
  location: "col.location",
  company: "col.company",
  salary: "col.salary",
  job_type: "col.job_type",
};

export function fmtInt(value: unknown): string {
  const number = Number(value ?? 0);
  return Number.isFinite(number) ? Math.trunc(number).toLocaleString("en-US") : "0";
}

function pad(value: number): string {
  return String(value).padStart(2, "0");
}

export function fmtTime(value: unknown): string {
  if (!value) return "—";
  const raw = String(value);
  const date = new Date(raw);
  if (Number.isNaN(date.getTime())) return raw.slice(0, 19);
  return `${date.getUTCFullYear()}-${pad(date.getUTCMonth() + 1)}-${pad(date.getUTCDate())} ${pad(date.getUTCHours())}:${pad(date.getUTCMinutes())} UTC`;
}

export function healthLabel(health: string | undefined | null, t: Translate): string {
  if (!health) return "—";
  const key = HEALTH_KEYS[health];
  return key ? t(key) : health;
}

export function statusLabel(status: string | undefined | null, t: Translate): string {
  if (!status) return "—";
  const key = STATUS_KEYS[status];
  return key ? t(key) : status;
}

export function reasonLabel(reason: unknown, t: Translate): string {
  const value = String(reason ?? "");
  const key = REASON_KEYS[value];
  return key ? t(key) : value || "—";
}

export function configuredModelLabel(settings: JsonObject | null | undefined, t: Translate): string {
  const model = String(settings?.brain?.model ?? "").trim();
  if (!model || model.toLowerCase() === "auto") return t("model.auto");
  return model;
}

export function healthDotClass(health: string | undefined | null): string {
  switch (health) {
    case "healthy":
      return "dot dot-moss";
    case "duplicate-heavy":
      return "dot dot-amber";
    case "failed":
      return "dot dot-red";
    case "disabled":
    case "idle":
      return "dot dot-muted";
    default:
      return "dot dot-muted";
  }
}

export function healthColor(health: string | undefined | null): string {
  switch (health) {
    case "healthy":
      return "#2F6F55";
    case "duplicate-heavy":
      return "#B46B12";
    case "failed":
      return "#A33F32";
    case "disabled":
    case "idle":
      return "#91A5AB";
    default:
      return "#91A5AB";
  }
}

export function statusDotClass(status: string | undefined | null): string {
  switch (status) {
    case "ok":
    case "running":
    case "completed":
      return "dot dot-moss";
    case "failed":
      return "dot dot-red";
    case "starting":
      return "dot dot-amber";
    case "skipped":
    case "stopped":
    case "queued":
      return "dot dot-muted";
    case "no worker":
      return "dot dot-muted";
    default:
      return "dot dot-blue";
  }
}

export function workerDotClass(status: string | undefined | null): string {
  switch (status) {
    case "running":
      return "dot dot-moss";
    case "starting":
      return "dot dot-amber";
    case "failed":
      return "dot dot-red";
    default:
      return "dot dot-muted";
  }
}

export function sourceHealthOrder(health: unknown): number {
  switch (String(health ?? "")) {
    case "failed":
      return 0;
    case "duplicate-heavy":
      return 1;
    case "healthy":
      return 2;
    case "idle":
      return 3;
    case "disabled":
      return 4;
    default:
      return 5;
  }
}

export function shortPath(path: string | undefined | null): string {
  if (!path) return "—";
  return path.replace(/^\/Users\/[^/]+/, "~");
}

export function formatCell(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "object") return JSON.stringify(value);
  const text = String(value);
  return text.length > 160 ? `${text.slice(0, 160)}…` : text;
}
