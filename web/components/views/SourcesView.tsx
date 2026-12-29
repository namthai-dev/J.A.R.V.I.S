"use client";

import { useEffect, useMemo, useState } from "react";
import { apiGet } from "@/lib/api";
import {
  fmtInt,
  healthLabel,
  statusLabel,
} from "@/lib/format";
import type { Translate } from "@/lib/i18n";
import type { DashboardData } from "@/lib/types";
import {
  CodeBlock,
  DataTable,
  KeyValueGrid,
  LoadingBlock,
  SectionHead,
} from "@/components/ui";

export default function SourcesView({
  dashboard,
  t,
  refreshToken,
}: {
  dashboard: DashboardData;
  t: Translate;
  refreshToken: number;
}) {
  const rows = dashboard.sources || [];
  const sourceIds = useMemo(
    () => rows.map((row) => String(row.id)).filter(Boolean),
    [rows],
  );
  const [selectedId, setSelectedId] = useState<string>(sourceIds[0] || "");
  const [sourceYaml, setSourceYaml] = useState<string | null>(null);
  const [yamlLoading, setYamlLoading] = useState(false);
  const [yamlError, setYamlError] = useState<string | null>(null);
  const [settingsYaml, setSettingsYaml] = useState<string | null>(null);
  const [logs, setLogs] = useState<Record<string, string>>({});
  const [logsLoading, setLogsLoading] = useState(false);

  useEffect(() => {
    if (!sourceIds.length) return;
    setSelectedId((current) => (current && sourceIds.includes(current) ? current : sourceIds[0]));
  }, [sourceIds]);

  useEffect(() => {
    if (!selectedId) {
      setSourceYaml(null);
      return;
    }
    let cancelled = false;
    setYamlLoading(true);
    setYamlError(null);
    apiGet<{ yaml: string }>(`/api/source-yaml/${encodeURIComponent(selectedId)}`)
      .then((payload) => {
        if (!cancelled) setSourceYaml(payload.yaml || "");
      })
      .catch((error) => {
        if (!cancelled) {
          setSourceYaml(null);
          setYamlError(error instanceof Error ? error.message : String(error));
        }
      })
      .finally(() => {
        if (!cancelled) setYamlLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedId]);

  useEffect(() => {
    let cancelled = false;
    void apiGet<{ yaml: string }>("/api/settings-yaml")
      .then((payload) => {
        if (!cancelled) setSettingsYaml(payload.yaml || "");
      })
      .catch(() => {
        if (!cancelled) setSettingsYaml(null);
      });
    setLogsLoading(true);
    void apiGet<{ supervisor?: string; brain?: string }>("/api/logs?tail=80")
      .then((payload) => {
        if (!cancelled) setLogs(payload || {});
      })
      .catch(() => {
        if (!cancelled) setLogs({});
      })
      .finally(() => {
        if (!cancelled) setLogsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [refreshToken]);

  const row = rows.find((item) => item.id === selectedId) || {};
  const processes = dashboard.supervisor?.processes || [];

  const processColumns = useMemo(() => {
    if (!processes.length) return [];
    const keys = Array.from(new Set(processes.flatMap((item) => Object.keys(item))));
    return keys.map((key) => ({ key, label: key }));
  }, [processes]);

  return (
    <div className="view-stack">
      <SectionHead title={t("sources.section.title")} description={t("sources.section.desc")} />

      {!sourceIds.length ? (
        <div className="empty">{t("sources.empty")}</div>
      ) : (
        <>
          <div className="control-row">
            <label className="grow">
              <span>{t("sources.select")}</span>
              <select value={selectedId} onChange={(event) => setSelectedId(event.target.value)}>
                {sourceIds.map((id) => (
                  <option key={id} value={id}>
                    {id}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <div className="two-col">
            <section>
              <SectionHead
                title={t("sources.config.title")}
                description={t("sources.config.desc")}
              />
              {yamlLoading ? <LoadingBlock label={t("main.spinner")} /> : null}
              {yamlError ? (
                <div className="empty">{t("sources.config.not_found")}</div>
              ) : sourceYaml !== null ? (
                <CodeBlock code={sourceYaml} maxHeight={560} />
              ) : null}
            </section>
            <section>
              <SectionHead title={t("sources.state.title")} description={t("sources.state.desc")} />
              <div className="panel">
                <KeyValueGrid
                  items={[
                    { label: t("kv.worker"), value: statusLabel(row.worker_status, t) },
                    { label: t("kv.records"), value: fmtInt(row.records) },
                    { label: t("kv.health"), value: healthLabel(row.health, t) },
                    { label: t("kv.latest_run"), value: statusLabel(row.latest_status, t) },
                    { label: t("kv.found"), value: fmtInt(row.latest_found) },
                    { label: t("kv.stored"), value: fmtInt(row.latest_stored) },
                    { label: t("kv.updated"), value: fmtInt(row.latest_updated) },
                    { label: t("kv.duplicates"), value: fmtInt(row.latest_duplicates) },
                    { label: t("kv.schedule"), value: row.schedule || "—" },
                    { label: t("kv.mode"), value: row.mode || "—" },
                  ]}
                />
              </div>
            </section>
          </div>
        </>
      )}

      <section>
        <SectionHead
          title={t("sources.processes.title")}
          description={t("sources.processes.desc")}
        />
        {processes.length ? (
          <DataTable rows={processes} columns={processColumns} maxHeight={260} />
        ) : (
          <div className="empty">{t("sources.processes.unavailable")}</div>
        )}
      </section>

      <section>
        <SectionHead title={t("sources.settings.title")} description="config/jarvis.yml" />
        {settingsYaml !== null ? (
          <CodeBlock code={settingsYaml} maxHeight={420} />
        ) : (
          <div className="empty">{t("sources.settings.not_found")}</div>
        )}
      </section>

      <section>
        <SectionHead title={t("sources.logs.title")} description={t("sources.logs.desc")} />
        {logsLoading ? <LoadingBlock label={t("main.spinner")} /> : null}
        <div className="two-col">
          <div>
            <div className="log-heading">Supervisor</div>
            <CodeBlock
              code={logs.supervisor || t("sources.logs.no_supervisor")}
              maxHeight={360}
            />
          </div>
          <div>
            <div className="log-heading">Brain</div>
            <CodeBlock code={logs.brain || t("sources.logs.no_brain")} maxHeight={360} />
          </div>
        </div>
      </section>
    </div>
  );
}
