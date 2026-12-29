"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { apiGet, apiPost } from "@/lib/api";
import {
  configuredModelLabel,
  fmtInt,
  fmtTime,
  healthDotClass,
  healthLabel,
  reasonLabel,
  sourceHealthOrder,
  statusDotClass,
  statusLabel,
  workerDotClass,
} from "@/lib/format";
import type { Translate } from "@/lib/i18n";
import type { DashboardData, InsightPayload, JsonObject } from "@/lib/types";
import {
  Callout,
  Collapsible,
  DataTable,
  Dot,
  KeyValueGrid,
  LoadingBlock,
  Markdown,
  SectionHead,
  StatusLabel,
} from "@/components/ui";

function YieldCell({ row, t }: { row: JsonObject; t: Translate }) {
  const found = Number(row.latest_found || 0);
  const stored = Number(row.latest_stored || 0);
  const duplicates = Number(row.latest_duplicates || 0);
  if (!found) return <span className="muted">{t("yield.none")}</span>;
  const pct = Math.min(100, Math.max(0, Math.round((stored / found) * 100)));
  let fill = "yield-fill";
  if (row.health === "duplicate-heavy") fill += " warn";
  else if (row.health === "failed") fill += " bad";
  return (
    <div>
      <div className="yield-row">
        <span className="yield-bar">
          <span className={fill} style={{ width: `${pct}%` }} />
        </span>
        <span className="num muted">{t("yield.new_pct", { pct })}</span>
      </div>
      <div className="source-sub">
        {t("yield.detail", { stored: fmtInt(stored), duplicates: fmtInt(duplicates) })}
      </div>
    </div>
  );
}

export default function OverviewView({
  dashboard,
  t,
  lang,
  readOnly = false,
}: {
  dashboard: DashboardData;
  t: Translate;
  lang: string;
  readOnly?: boolean;
}) {
  const [insight, setInsight] = useState<InsightPayload | null>(null);
  const [insightLoading, setInsightLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [insightError, setInsightError] = useState<string | null>(null);
  const attempted = useRef<Set<string>>(new Set());

  const generate = useCallback(
    async (force: boolean) => {
      setGenerating(true);
      setInsightError(null);
      try {
        const payload = await apiPost<InsightPayload>("/api/insight/generate", {
          force,
          language: lang,
        });
        setInsight(payload);
      } catch (error) {
        setInsightError(error instanceof Error ? error.message : String(error));
      } finally {
        setGenerating(false);
        setInsightLoading(false);
      }
    },
    [lang],
  );

  useEffect(() => {
    let cancelled = false;
    setInsightLoading(true);
    setInsightError(null);
    apiGet<InsightPayload>(`/api/insight?language=${encodeURIComponent(lang)}`)
      .then((payload) => {
        if (cancelled) return;
        setInsight(payload);
        setInsightLoading(false);
        if (payload.needs_generation) {
          const key = `${payload.today}-${lang}`;
          if (!attempted.current.has(key)) {
            attempted.current.add(key);
            void generate(false);
          }
        }
      })
      .catch((error) => {
        if (cancelled) return;
        setInsightError(error instanceof Error ? error.message : String(error));
        setInsightLoading(false);
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lang]);

  const rows = useMemo(() => {
    return [...(dashboard.sources || [])].sort((a, b) => {
      const orderDiff = sourceHealthOrder(a.health) - sourceHealthOrder(b.health);
      if (orderDiff !== 0) return orderDiff;
      return String(a.id || "").localeCompare(String(b.id || ""));
    });
  }, [dashboard.sources]);

  const runs = dashboard.runs || [];
  const cycles = dashboard.brain?.cycles || [];
  const settings = dashboard.settings;

  const latest = insight?.latest ?? null;
  const version = insight?.version ?? null;
  const stats = latest?.stats || {};
  const shownLanguage = insight?.shown_language || lang;
  const today = insight?.today || "";

  return (
    <div className="view-stack">
      {dashboard.sources_error ? (
        <Callout title={t("main.sources_error")} bad>
          {String(dashboard.sources_error)}
        </Callout>
      ) : null}

      <section>
        <div className="section-head-row">
          <SectionHead title={t("insight.section.title")} description={t("insight.section.desc")} />
          <button
            className="btn"
            onClick={() => void generate(true)}
            disabled={generating || readOnly}
            title={readOnly ? t("snapshot.live_required") : t("insight.regenerate_help")}
          >
            {generating ? t("insight.spinner") : t("insight.regenerate")}
          </button>
        </div>

        {insightError ? (
          <Callout title={t("insight.error.title")} bad>
            {insightError}
            {insightError.includes("OPENCODE_API_KEY") || insightError.toLowerCase().includes("api_key")
              ? t("insight.error.api_key_hint")
              : ""}
          </Callout>
        ) : null}

        {insightLoading || generating ? (
          <LoadingBlock label={t("insight.spinner_today")} />
        ) : null}

        {!insightLoading && !generating && !latest ? (
          <div className="empty">{t("insight.empty")}</div>
        ) : null}

        {latest && version && !generating ? (
          <div className="panel-stack">
            <div className="panel">
              <KeyValueGrid
                items={[
                  { label: t("insight.kv.date"), value: latest.date || "—" },
                  { label: t("insight.kv.generated"), value: fmtTime(version.generated_at) },
                  { label: t("insight.kv.model"), value: version.model || "—" },
                  { label: t("insight.kv.sources"), value: fmtInt(stats.sources) },
                  {
                    label: t("insight.kv.in_window"),
                    value: t("insight.kv.in_window_value", {
                      window: fmtInt(stats.records_in_window),
                      total: fmtInt(stats.records_total),
                    }),
                  },
                  { label: t("insight.kv.records_reviewed"), value: fmtInt(stats.records_used) },
                  { label: t("insight.kv.failed_crawls"), value: fmtInt(stats.runs_failed) },
                ]}
              />
            </div>
            {latest.date !== today ? (
              <div className="sub-note">{t("insight.showing_old", { date: latest.date || "—" })}</div>
            ) : shownLanguage !== lang ? (
              <div className="sub-note">{t(`insight.fallback_to_${shownLanguage}`)}</div>
            ) : null}
            <div className="panel insight-card">
              <Markdown content={String(version.content || "")} />
            </div>
            {(insight?.history?.length || 0) > 1 ? (
              <Collapsible title={t("insight.history", { days: insight?.history.length || 0 })}>
                <DataTable
                  rows={insight?.history || []}
                  maxHeight={320}
                  columns={[
                    { key: "date", label: t("col.date") },
                    { key: "generated_at", label: t("col.generated_at"), render: (row) => fmtTime(row.generated_at) },
                    { key: "headline", label: t("col.headline") },
                    { key: "model", label: t("col.model") },
                    { key: "records_used", label: t("col.records_used"), align: "right" },
                    { key: "records_in_window", label: t("col.records_in_window"), align: "right" },
                  ]}
                />
              </Collapsible>
            ) : null}
          </div>
        ) : null}
      </section>

      <div className="overview-grid">
        <section>
          <SectionHead
            title={t("overview.sources.title")}
            description={t("overview.sources.desc", { count: rows.length })}
          />
          {!rows.length ? (
            <div className="empty">{t("overview.sources.empty")}</div>
          ) : (
            <div className="table-wrap overview-sources" style={{ maxHeight: 620 }}>
              <table className="data-table compact-table">
                <thead>
                  <tr>
                    <th>{t("overview.table.source")}</th>
                    <th>{t("overview.table.worker_latest")}</th>
                    <th style={{ textAlign: "right" }}>{t("overview.table.records")}</th>
                    <th>{t("overview.table.new_yield")}</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <tr key={row.id}>
                      <td>
                        <div className="source-name">
                          <Dot className={healthDotClass(row.health)} />
                          <span>{row.name}</span>
                        </div>
                        <div className="source-sub">
                          {row.id} · {row.mode} · {healthLabel(row.health, t)}
                        </div>
                        {row.latest_error ? (
                          <div className="source-sub error-text">
                            {String(row.latest_error).slice(0, 80)}
                          </div>
                        ) : null}
                      </td>
                      <td>
                        <StatusLabel dotClass={workerDotClass(row.worker_status)}>
                          {statusLabel(row.worker_status, t)}
                        </StatusLabel>
                        <div style={{ marginTop: 4 }}>
                          <StatusLabel dotClass={statusDotClass(row.latest_status)}>
                            {statusLabel(row.latest_status, t)}
                          </StatusLabel>
                        </div>
                      </td>
                      <td className="num">{fmtInt(row.records)}</td>
                      <td>
                        <YieldCell row={row} t={t} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <aside className="overview-side">
          <section>
            <SectionHead title={t("overview.crawls.title")} description={t("overview.crawls.desc")} />
            {!runs.length ? (
              <div className="empty">{t("overview.crawls.empty")}</div>
            ) : (
              <ul className="list-panel">
                {runs.slice(0, 8).map((run) => (
                  <li key={run.run_id}>
                    <div className="list-head">
                      <span className="list-title">
                        <Dot className={statusDotClass(run.status)} />
                        {run.source_id}
                      </span>
                      <span className="list-meta">{fmtTime(run.started_at)}</span>
                    </div>
                    <div className="list-sub">
                      {t("overview.crawls.counts", {
                        stored: fmtInt(run.records_stored),
                        updated: fmtInt(run.records_updated),
                        duplicates: fmtInt(run.records_duplicates),
                      })}
                      {run.error ? (
                        <>
                          {" · "}
                          <span className="error-text">{String(run.error).slice(0, 80)}</span>
                        </>
                      ) : null}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section>
            <SectionHead title={t("overview.brain.title")} description={t("overview.brain.desc")} />
            {!cycles.length ? (
              <div className="empty">{t("overview.brain.empty")}</div>
            ) : (
              <ul className="list-panel">
                {cycles.slice(0, 4).map((cycle: JsonObject) => {
                  const meta =
                    t("overview.brain.meta", {
                      reason: reasonLabel(cycle.reason, t),
                      iterations: cycle.iterations ?? 0,
                      tools: cycle.tool_calls ?? 0,
                    }) + (cycle.warning ? ` · ${cycle.warning}` : "");
                  const finalText = String(cycle.final_content || "")
                    .replace(/\n/g, " ")
                    .trim() || t("overview.brain.no_summary");
                  return (
                    <li key={cycle.cycle_id}>
                      <div className="list-head">
                        <span className="list-title">
                          <Dot className={statusDotClass(cycle.status)} />
                          {cycle.cycle_id}
                        </span>
                        <span className="list-meta">{meta}</span>
                      </div>
                      <div className="list-sub">{finalText.slice(0, 190)}</div>
                    </li>
                  );
                })}
              </ul>
            )}
            {settings ? (
              <div className="brain-meta">
                <div className="tags">
                  {(settings.brain?.discovery_topics || []).map((topic: string) => (
                    <span className="tag" key={topic}>
                      {topic}
                    </span>
                  ))}
                </div>
                <div className="list-sub" style={{ marginTop: 10 }}>
                  {t("overview.active_model", {
                    model: configuredModelLabel(settings, t),
                  })}
                  {(settings.brain?.fallback_models || []).length
                    ? t("overview.fallback", {
                        models: (settings.brain?.fallback_models || []).join(", "),
                      })
                    : ""}
                </div>
              </div>
            ) : null}
          </section>
        </aside>
      </div>
    </div>
  );
}
