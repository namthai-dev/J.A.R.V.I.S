"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { apiGet } from "@/lib/api";
import {
  fmtInt,
  healthLabel,
  RECORD_COLUMN_KEYS,
} from "@/lib/format";
import type { Translate } from "@/lib/i18n";
import type { DashboardData, RecordsPayload } from "@/lib/types";
import {
  Callout,
  CodeBlock,
  DataTable,
  KeyValueGrid,
  LoadingBlock,
  SectionHead,
} from "@/components/ui";

export default function RecordsView({
  dashboard,
  t,
}: {
  dashboard: DashboardData;
  t: Translate;
}) {
  const sourceIds = useMemo(() => {
    const ids = new Set<string>();
    for (const row of dashboard.sources || []) if (row.id) ids.add(String(row.id));
    for (const key of Object.keys(dashboard.record_counts || {})) ids.add(key);
    return Array.from(ids).sort();
  }, [dashboard.sources, dashboard.record_counts]);

  const [sourceId, setSourceId] = useState<string>(sourceIds[0] || "");
  const [search, setSearch] = useState("");
  const [limit, setLimit] = useState(50);
  const [payload, setPayload] = useState<RecordsPayload | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedIndex, setSelectedIndex] = useState(0);

  useEffect(() => {
    if (!sourceIds.length) return;
    setSourceId((current) => (current && sourceIds.includes(current) ? current : sourceIds[0]));
  }, [sourceIds]);

  const load = useCallback(async () => {
    if (!sourceId) return;
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams({
        source_id: sourceId,
        limit: String(limit),
      });
      if (search.trim()) params.set("search", search.trim());
      const result = await apiGet<RecordsPayload>(`/api/records?${params.toString()}`);
      setPayload(result);
      setSelectedIndex(0);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setPayload(null);
    } finally {
      setLoading(false);
    }
  }, [sourceId, search, limit]);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 250);
    return () => window.clearTimeout(timer);
  }, [load]);

  const sourceRow = useMemo(
    () => (dashboard.sources || []).find((row) => row.id === sourceId) || {},
    [dashboard.sources, sourceId],
  );
  const records = payload?.records || [];
  const rows = payload?.rows || [];
  const total = Number(payload?.total ?? sourceRow.records ?? 0);

  const columns = useMemo(() => {
    if (!rows.length) return [];
    const keys: string[] = [];
    const seen = new Set<string>();
    for (const key of Object.keys(RECORD_COLUMN_KEYS)) {
      if (rows.some((row) => key in row)) {
        keys.push(key);
        seen.add(key);
      }
    }
    for (const row of rows.slice(0, 5)) {
      for (const key of Object.keys(row)) {
        if (!seen.has(key)) {
          seen.add(key);
          keys.push(key);
        }
      }
    }
    return keys.slice(0, 30).map((key) => ({
      key,
      label: RECORD_COLUMN_KEYS[key] ? t(RECORD_COLUMN_KEYS[key]) : key,
      render: (row: Record<string, any>) => {
        const value = row[key];
        if (value === null || value === undefined || value === "") return "—";
        if (key === "url" && typeof value === "string" && /^https?:\/\//.test(value)) {
          return (
            <a href={value} target="_blank" rel="noreferrer noopener" title={value}>
              {value.length > 42 ? `${value.slice(0, 42)}…` : value}
            </a>
          );
        }
        const text = typeof value === "object" ? JSON.stringify(value) : String(value);
        return text.length > 140 ? `${text.slice(0, 140)}…` : text;
      },
    }));
  }, [rows, t]);

  const downloadRecords = (format: "csv" | "json") => {
    if (!records.length) return;
    let content = "";
    let mime = "application/json";
    if (format === "json") {
      content = JSON.stringify(records, null, 2);
    } else {
      const keys: string[] = [];
      const seen = new Set<string>();
      for (const row of rows) {
        for (const key of Object.keys(row)) {
          if (!seen.has(key)) {
            seen.add(key);
            keys.push(key);
          }
        }
      }
      const cell = (value: unknown) => {
        if (value === null || value === undefined) return "";
        const text = typeof value === "object" ? JSON.stringify(value) : String(value);
        return /[",\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
      };
      const lines = [keys.join(",")];
      for (const row of rows) lines.push(keys.map((key) => cell(row[key])).join(","));
      content = `${lines.join("\n")}\n`;
      mime = "text/csv;charset=utf-8;";
    }
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `jarvis_${sourceId}.${format}`;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  return (
    <div className="view-stack">
      <SectionHead title={t("records.section.title")} description={t("records.section.desc")} />
      {!sourceIds.length ? (
        <div className="empty">{t("records.empty_sources")}</div>
      ) : (
        <>
          <div className="control-row records-controls">
            <label>
              <span>{t("records.source")}</span>
              <select value={sourceId} onChange={(event) => setSourceId(event.target.value)}>
                {sourceIds.map((id) => (
                  <option key={id} value={id}>
                    {id}
                  </option>
                ))}
              </select>
            </label>
            <label className="grow">
              <span>{t("records.search.label")}</span>
              <input
                type="text"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                placeholder={t("records.search.placeholder")}
              />
            </label>
            <label>
              <span>{t("records.limit")}</span>
              <select value={limit} onChange={(event) => setLimit(Number(event.target.value))}>
                {[25, 50, 100, 250].map((value) => (
                  <option key={value} value={value}>
                    {value}
                  </option>
                ))}
              </select>
            </label>
          </div>

          {error ? (
            <Callout title={t("records.error.read")} bad>
              {error}
            </Callout>
          ) : null}

          <div className="panel">
            <KeyValueGrid
              items={[
                { label: t("records.kv.total"), value: fmtInt(total) },
                { label: t("records.kv.showing"), value: fmtInt(records.length) },
                { label: t("records.kv.filter"), value: search.trim() || t("records.filter.none") },
                { label: t("records.kv.health"), value: healthLabel(String(sourceRow.health || ""), t) },
              ]}
            />
          </div>

          {loading && !payload ? <LoadingBlock label={t("main.spinner")} /> : null}

          {!loading && !error && payload && !records.length ? (
            <div className="empty">{t("records.empty_match")}</div>
          ) : null}

          {records.length ? (
            <>
              <DataTable
                rows={rows}
                columns={columns}
                maxHeight={520}
                selectedIndex={selectedIndex}
                onSelect={setSelectedIndex}
              />
              <div className="action-row">
                <button className="btn" onClick={() => downloadRecords("csv")}>
                  {t("records.download_csv")}
                </button>
                <button className="btn" onClick={() => downloadRecords("json")}>
                  {t("records.download_json")}
                </button>
                <label className="grow inline-select">
                  <span>{t("records.inspect")}</span>
                  <select
                    value={selectedIndex}
                    onChange={(event) => setSelectedIndex(Number(event.target.value))}
                  >
                    {records.map((record, index) => {
                      const data = record.data || {};
                      const label =
                        data.title || data.name || record.id || String(index);
                      return (
                        <option key={index} value={index}>
                          {record.collected_at || ""} · {String(label).slice(0, 90)}
                        </option>
                      );
                    })}
                  </select>
                </label>
              </div>
              <CodeBlock code={JSON.stringify(records[selectedIndex] ?? {}, null, 2)} />
            </>
          ) : null}
        </>
      )}
    </div>
  );
}
