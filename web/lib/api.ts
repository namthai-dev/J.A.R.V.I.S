const configuredBase = (process.env.NEXT_PUBLIC_API_URL || "").replace(/\/$/, "");
const configuredPort = process.env.NEXT_PUBLIC_API_PORT || "8502";

export function apiUrl(path: string): string {
  if (configuredBase) return `${configuredBase}${path}`;
  if (typeof window === "undefined") return path;
  return `${window.location.protocol}//${window.location.hostname}:${configuredPort}${path}`;
}

function isLocalHostname(hostname: string): boolean {
  if (["localhost", "127.0.0.1", "::1", "[::1]"].includes(hostname)) return true;
  if (hostname.endsWith(".local")) return true;
  return (
    /^192\.168\.\d{1,3}\.\d{1,3}$/.test(hostname) ||
    /^10\.\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(hostname) ||
    /^172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}$/.test(hostname)
  );
}

function liveApiAvailable(): boolean {
  if (configuredBase) return true;
  if (typeof window === "undefined") return false;
  return isLocalHostname(window.location.hostname);
}

interface SnapshotData {
  generated_at: string;
  dashboard: Record<string, any>;
  insights: Record<string, any>;
  records: Record<string, any[]>;
  runs: any[];
  run_details: Record<string, any>;
  brain: Record<string, any>;
  cycle_details: Record<string, any>;
  source_yaml: Record<string, string>;
  settings_yaml: string | null;
  logs: Record<string, string>;
  investigations: any[];
}

let snapshotPromise: Promise<SnapshotData> | null = null;

async function loadSnapshot(): Promise<SnapshotData> {
  if (!snapshotPromise) {
    snapshotPromise = fetch("/snapshot.json", { cache: "no-store" }).then((response) => {
      if (!response.ok) throw new Error(`Snapshot unavailable (HTTP ${response.status})`);
      return response.json() as Promise<SnapshotData>;
    });
  }
  return snapshotPromise;
}

function flattenRecord(record: Record<string, any>): Record<string, any> {
  const row: Record<string, any> = {
    collected_at: record.collected_at,
    source_id: record.source_id,
    run_id: record.run_id,
    via: record.via,
  };
  const data = record.data;
  if (data && typeof data === "object" && !Array.isArray(data)) {
    for (const [key, raw] of Object.entries(data)) {
      let value: any = raw;
      if (typeof value === "string" && value.length > 300) {
        value = `${value.slice(0, 300).trimEnd()}…`;
      } else if (value && typeof value === "object") {
        const rendered = JSON.stringify(value);
        value = rendered.length > 300 ? `${rendered.slice(0, 300)}…` : rendered;
      }
      row[key] = value;
    }
  } else {
    row.data = String(data ?? "").slice(0, 300);
  }
  return row;
}

async function liveGet<T>(path: string): Promise<T> {
  const response = await fetch(apiUrl(path), { cache: "no-store" });
  let payload: any = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  if (!response.ok) {
    const message =
      (payload && typeof payload.error === "string" && payload.error) ||
      `Request failed with HTTP ${response.status}`;
    throw new Error(message);
  }
  return payload as T;
}

async function snapshotGet<T>(path: string): Promise<T | undefined> {
  if (typeof window === "undefined") return undefined;
  const snapshot = await loadSnapshot();
  const url = new URL(path, window.location.origin);
  const route = url.pathname;
  if (route === "/api/dashboard") {
    return {
      ...snapshot.dashboard,
      snapshot_mode: true,
      snapshot_generated_at: snapshot.generated_at,
    } as T;
  }
  if (route === "/api/insight") {
    const language = url.searchParams.get("language") || "en";
    const payload = snapshot.insights[language] || snapshot.insights.en;
    return payload ? ({ ...payload, needs_generation: false } as T) : undefined;
  }
  if (route === "/api/records") {
    const sourceId = url.searchParams.get("source_id") || "";
    const search = (url.searchParams.get("search") || "").trim().toLowerCase();
    const limit = Math.max(1, Math.min(Number(url.searchParams.get("limit") || 50) || 50, 1000));
    let records = snapshot.records[sourceId] || [];
    if (search) {
      records = records.filter((record) =>
        JSON.stringify(record.data || {}).toLowerCase().includes(search),
      );
    }
    records = records.slice(0, limit);
    const sourceRow = (snapshot.dashboard.sources || []).find((row: any) => row.id === sourceId);
    const total = Number(
      snapshot.dashboard.record_counts?.[sourceId] ?? sourceRow?.records ?? records.length,
    );
    return {
      source_id: sourceId,
      total,
      shown: records.length,
      records,
      rows: records.map(flattenRecord),
    } as T;
  }
  if (route === "/api/runs") {
    const sourceId = url.searchParams.get("source_id");
    const status = url.searchParams.get("status");
    const limit = Math.max(1, Math.min(Number(url.searchParams.get("limit") || 100) || 100, 1000));
    let runs = snapshot.runs || [];
    if (sourceId) runs = runs.filter((run) => run.source_id === sourceId);
    if (status) runs = runs.filter((run) => run.status === status);
    return { runs: runs.slice(0, limit) } as T;
  }
  if (route.startsWith("/api/runs/")) {
    const runId = decodeURIComponent(route.slice("/api/runs/".length));
    const detail = snapshot.run_details[runId];
    if (!detail) throw new Error("Run details are not included in the static snapshot.");
    return detail as T;
  }
  if (route === "/api/brain/cycles") {
    return snapshot.brain as T;
  }
  if (route.startsWith("/api/brain/cycles/")) {
    const cycleId = decodeURIComponent(route.slice("/api/brain/cycles/".length));
    return (snapshot.cycle_details[cycleId] || { events: [], path: "" }) as T;
  }
  if (route === "/api/logs") {
    return snapshot.logs as T;
  }
  if (route === "/api/settings-yaml") {
    return { yaml: snapshot.settings_yaml } as T;
  }
  if (route.startsWith("/api/source-yaml/")) {
    const sourceId = decodeURIComponent(route.slice("/api/source-yaml/".length));
    if (!(sourceId in snapshot.source_yaml)) throw new Error("Source YAML not found");
    return { source_id: sourceId, yaml: snapshot.source_yaml[sourceId] } as T;
  }
  if (route === "/api/investigations") {
    return (snapshot.investigations || []) as T;
  }
  if (route.startsWith("/api/investigations/")) {
    const requestId = decodeURIComponent(route.slice("/api/investigations/".length));
    const record = (snapshot.investigations || []).find((item: any) => item.id === requestId);
    if (!record) throw new Error("Investigation request not found");
    return record as T;
  }
  return undefined;
}

export async function apiGet<T>(path: string): Promise<T> {
  if (!liveApiAvailable()) {
    const fallback = await snapshotGet<T>(path);
    if (fallback !== undefined) return fallback;
    throw new Error("The live J.A.R.V.I.S. backend is not connected.");
  }
  try {
    return await liveGet<T>(path);
  } catch (error) {
    const fallback = await snapshotGet<T>(path).catch(() => undefined);
    if (fallback !== undefined) return fallback;
    throw error;
  }
}

export async function apiPost<T>(path: string, body: Record<string, unknown>): Promise<T> {
  if (!liveApiAvailable()) {
    throw new Error("This action requires the live J.A.R.V.I.S. backend.");
  }
  const response = await fetch(apiUrl(path), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    cache: "no-store",
  });
  let payload: any = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  if (!response.ok) {
    const message =
      (payload && typeof payload.error === "string" && payload.error) ||
      `Request failed with HTTP ${response.status}`;
    throw new Error(message);
  }
  return payload as T;
}
