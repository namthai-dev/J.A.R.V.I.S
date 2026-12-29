"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { apiGet } from "@/lib/api";
import {
  fmtInt,
  fmtTime,
  statusDotClass,
  statusLabel,
} from "@/lib/format";
import type { Translate } from "@/lib/i18n";
import type { DashboardData, JsonObject } from "@/lib/types";
import {
  Callout,
  CodeBlock,
  Collapsible,
  DataTable,
  KeyValueGrid,
  LoadingBlock,
  SectionHead,
  StatusLabel,
} from "@/components/ui";

interface RunDetail {
  run: JsonObject;
  log: string;
  raw_summary: JsonObject[];
  raw_preview: string;
}

export default function CrawlsView({
  dashboard,
  t,
}: {
  dashboard: DashboardData;
  t: Translate;
}) {
  const sourceIds = useMemo(
    () =>
      Array.from(
        new Set((dashboard.sources || []).map((row) => String(row.id)).filter(Boolean)),
      ).sort(),
    [dashboard.sources],
  );
  const [sourceFilter, setSourceFilter] = useState("all");
  const [statusFilter, setStatusFilter] = useState("all");
  const [limit, setLimit] = useState(50);
  const [runs, setRuns] = useState<JsonObject[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedRunId, setSelectedRunId] = useState<string>("");
  const [detail, setDetail] = useState<RunDetail | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);

  const loadRuns = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams({ limit: String(limit) });
      if (sourceFilter !== "all") params.set("source_id", sourceFilter);
      if (statusFilter !== "all") params.set("status", statusFilter);
      const payload = await apiGet<{ runs: JsonObject[] }>(`/api/runs?${params.toString()}`);
      const nextRuns = payload.runs || [];
      setRuns(nextRuns);
      setSelectedRunId((current) => {
        if (current && nextRuns.some((run) => run.run_id === current)) return current;
        return String(nextRuns[0]?.run_id || "");
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setRuns([]);
    } finally {
      setLoading(false);
    }
  }, [limit, sourceFilter, statusFilter]);

  useEffect(() => {
    void loadRuns();
  }, [loadRuns]);

  useEffect(() => {
    if (!selectedRunId) {
      setDetail(null);
      return;
    }
    let cancelled = false;
    setDetailError(null);
    apiGet<RunDetail>(`/api/runs/${encodeURIComponent(selectedRunId)}`)
      .then((payload) => {
        if (!cancelled) setDetail(payload);
      })
      .catch((err) => {
        if (!cancelled) {
          setDetail(null);
          setDetailError(err instanceof Error ? err.message : String(err));
        }
      });
    return () => {
      cancelled = true;
    };
  }, [selectedRunId]);

  const selectedIndex = runs.findIndex((run) => run.run_id === selectedRunId);
  const run = detail?.run;

  return (
    <div className="view-stack">
      <SectionHead title={t("crawls.section.title")} description={t("crawls.section.desc")} />
      <div className="control-row">
        <label>
          <span>{t("crawls.filter.source")}</span>
          <select value={sourceFilter} onChange={(event) => setSourceFilter(event.target.value)}>
            <option value="all">{t("crawls.filter.all_sources")}</option>
            {sourceIds.map((id) => (
              <option key={id} value={id}>
                {id}
              </option>
            ))}
          </select>
        </label>
        <label>
          <span>{t("crawls.filter.status")}</span>
          <select value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}>
            <option value="all">{t("crawls.filter.all_statuses")}</option>
            <option value="ok">{statusLabel("ok", t)}</option>
            <option value="failed">{statusLabel("failed", t)}</option>
          </select>
        </label>
        <label>
          <span>{t("crawls.limit")}</span>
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
        <Callout title={t("crawls.not_found")} bad>
          {error}
        </Callout>
      ) : null}

      {loading && !runs.length ? <LoadingBlock label={t("main.spinner")} /> : null}

      {!loading && !error && !runs.length ? (
        <div className="empty">
          {t("crawls.empty").replace(/<[^>]+>/g, "")}
        </div>
      ) : null}

      {runs.length ? (
        <>
          <DataTable
            rows={runs}
            maxHeight={300}
            selectedIndex={selectedIndex}
            onSelect={(index) => setSelectedRunId(String(runs[index]?.run_id || ""))}
            columns={[
              { key: "started_at", label: t("col.started_at"), render: (row) => fmtTime(row.started_at) },
              { key: "source_id", label: t("col.source") },
              {
                key: "status",
                label: t("col.status"),
                render: (row) => (
                  <StatusLabel dotClass={statusDotClass(row.status)}>
                    {statusLabel(row.status, t)}
                  </StatusLabel>
                ),
              },
              { key: "run_id", label: t("col.run_id") },
              { key: "records_found", label: t("col.found"), align: "right" },
              { key: "records_stored", label: t("col.stored"), align: "right" },
              { key: "records_updated", label: t("col.updated"), align: "right" },
              { key: "records_duplicates", label: t("col.duplicates"), align: "right" },
              {
                key: "duration_seconds",
                label: t("col.duration_s"),
                align: "right",
                render: (row) =>
                  row.duration_seconds === null || row.duration_seconds === undefined
                    ? "—"
                    : `${row.duration_seconds} s`,
              },
              {
                key: "error",
                label: t("col.error"),
                render: (row) => (row.error ? String(row.error).slice(0, 120) : ""),
              },
            ]}
          />

          <div className="control-row">
            <label className="grow">
              <span>{t("crawls.inspect")}</span>
              <select
                value={selectedRunId}
                onChange={(event) => setSelectedRunId(event.target.value)}
              >
                {runs.map((item) => (
                  <option key={item.run_id} value={item.run_id}>
                    {statusLabel(item.status, t)} · {item.source_id} · {fmtTime(item.started_at)} ·{" "}
                    {item.run_id}
                  </option>
                ))}
              </select>
            </label>
          </div>

          {detailError ? (
            <Callout title={t("crawls.not_found")} bad>
              {detailError}
            </Callout>
          ) : null}

          {run ? (
            <>
              {run.error ? (
                <Callout title={t("crawls.run_failed")} bad>
                  {String(run.error)}
                </Callout>
              ) : null}
              <div className="panel">
                <div className="mono muted small">{run.run_id}</div>
                <KeyValueGrid
                  items={[
                    { label: t("kv.source"), value: run.source_id || "—" },
                    {
                      label: t("kv.status"),
                      value: (
                        <StatusLabel dotClass={statusDotClass(run.status)}>
                          {statusLabel(run.status, t)}
                        </StatusLabel>
                      ),
                    },
                    { label: t("kv.via"), value: run.via || "—" },
                    { label: t("kv.started"), value: fmtTime(run.started_at) },
                    {
                      label: t("kv.duration"),
                      value:
                        run.duration_seconds === null || run.duration_seconds === undefined
                          ? "—"
                          : t("crawls.duration_value", { seconds: run.duration_seconds }),
                    },
                    { label: t("kv.found"), value: fmtInt(run.records_found) },
                    { label: t("kv.stored"), value: fmtInt(run.records_stored) },
                    { label: t("kv.updated"), value: fmtInt(run.records_updated) },
                    { label: t("kv.duplicates"), value: fmtInt(run.records_duplicates) },
                  ]}
                />
              </div>
              <div className="two-col">
                <section>
                  <SectionHead title={t("crawls.log.title")} description={t("crawls.log.desc")} />
                  {detail?.log ? (
                    <CodeBlock code={detail.log} maxHeight={520} />
                  ) : (
                    <div className="empty">{t("crawls.log.empty")}</div>
                  )}
                </section>
                <section>
                  <SectionHead
                    title={t("crawls.raw.title")}
                    description={t("crawls.raw.desc", {
                      count: detail?.raw_summary?.length || 0,
                    })}
                  />
                  {detail?.raw_summary?.length ? (
                    <>
                      <DataTable
                        rows={detail.raw_summary}
                        maxHeight={220}
                        columns={[
                          { key: "endpoint", label: "endpoint" },
                          { key: "method", label: "method" },
                          { key: "status_code", label: "status_code", align: "right" },
                          { key: "body_chars", label: "body_chars", align: "right" },
                          { key: "request_url", label: "request_url" },
                        ]}
                      />
                      <Collapsible title={t("crawls.raw.preview")}>
                        <CodeBlock code={detail.raw_preview || "{}"} maxHeight={420} />
                      </Collapsible>
                    </>
                  ) : (
                    <div className="empty">{t("crawls.raw.empty")}</div>
                  )}
                </section>
              </div>
            </>
          ) : null}
        </>
      ) : null}
    </div>
  );
}
