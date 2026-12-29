"use client";

import { useEffect, useMemo, useState } from "react";
import { apiGet } from "@/lib/api";
import {
  configuredModelLabel,
  fmtInt,
  fmtTime,
  reasonLabel,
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
  Markdown,
  SectionHead,
  StatusLabel,
} from "@/components/ui";

export default function BrainView({
  dashboard,
  t,
}: {
  dashboard: DashboardData;
  t: Translate;
}) {
  const brain = dashboard.brain || {};
  const cycles: JsonObject[] = brain.cycles || [];
  const settings = dashboard.settings;
  const [selectedCycleId, setSelectedCycleId] = useState<string>(
    String(cycles[0]?.cycle_id || ""),
  );
  const [events, setEvents] = useState<JsonObject[]>([]);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  useEffect(() => {
    setSelectedCycleId((current) => {
      if (current && cycles.some((cycle) => cycle.cycle_id === current)) return current;
      return String(cycles[0]?.cycle_id || "");
    });
  }, [cycles]);

  useEffect(() => {
    if (!selectedCycleId) {
      setEvents([]);
      return;
    }
    let cancelled = false;
    setLoadingDetail(true);
    setDetailError(null);
    apiGet<{ events: JsonObject[]; path: string }>(
      `/api/brain/cycles/${encodeURIComponent(selectedCycleId)}`,
    )
      .then((payload) => {
        if (!cancelled) setEvents(payload.events || []);
      })
      .catch((error) => {
        if (!cancelled) {
          setEvents([]);
          setDetailError(error instanceof Error ? error.message : String(error));
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingDetail(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedCycleId]);

  const avgIterations = useMemo(() => {
    if (!cycles.length) return 0;
    const total = cycles.reduce((sum, cycle) => sum + Number(cycle.iterations || 0), 0);
    return Math.round((total / cycles.length) * 10) / 10;
  }, [cycles]);

  const selectedCycle = cycles.find((cycle) => cycle.cycle_id === selectedCycleId);
  const selectedIndex = cycles.findIndex((cycle) => cycle.cycle_id === selectedCycleId);
  const toolCalls = events.filter((event) => event.type === "tool_call");
  const llmTurns = events.filter((event) => event.type === "llm_response");
  const observation = events.find((event) => event.type === "observation");

  return (
    <div className="view-stack">
      <SectionHead title={t("brain.section.title")} description={t("brain.section.desc")} />
      <div className="panel">
        <KeyValueGrid
          items={[
            { label: t("brain.kv.total"), value: fmtInt(brain.total) },
            { label: t("brain.kv.ok"), value: fmtInt(brain.ok) },
            { label: t("brain.kv.skipped"), value: fmtInt(brain.skipped) },
            { label: t("brain.kv.failed"), value: fmtInt(brain.failed) },
            { label: t("brain.kv.warnings"), value: fmtInt(brain.warnings) },
            { label: t("brain.kv.avg_iterations"), value: String(avgIterations) },
          ]}
        />
      </div>

      {settings ? (
        <div>
          <div className="list-sub">
            {t("brain.model_line", { model: configuredModelLabel(settings, t) })}
            {(settings.brain?.fallback_models || []).length
              ? t("brain.fallback", { models: settings.brain.fallback_models.join(", ") })
              : ""}
            {t("brain.cap_line", {
              cap: settings.brain?.max_sources ?? "—",
              budget: settings.brain?.max_discovery_calls_per_cycle ?? "—",
            })}
          </div>
          <div className="tags">
            {(settings.brain?.discovery_topics || []).map((topic: string) => (
              <span className="tag" key={topic}>
                {topic}
              </span>
            ))}
          </div>
        </div>
      ) : null}

      <section>
        <SectionHead title={t("brain.cycles.title")} description={t("brain.cycles.desc")} />
        {!cycles.length ? (
          <div className="empty">{t("brain.cycles.empty")}</div>
        ) : (
          <>
            <DataTable
              rows={cycles}
              maxHeight={300}
              selectedIndex={selectedIndex}
              onSelect={(index) => setSelectedCycleId(String(cycles[index]?.cycle_id || ""))}
              columns={[
                { key: "cycle_id", label: t("col.cycle_id") },
                {
                  key: "reason",
                  label: t("col.reason"),
                  render: (row) => reasonLabel(row.reason, t),
                },
                {
                  key: "status",
                  label: t("col.status"),
                  render: (row) => (
                    <StatusLabel dotClass={statusDotClass(row.status)}>
                      {statusLabel(row.status, t)}
                    </StatusLabel>
                  ),
                },
                { key: "chain_depth", label: t("col.depth"), align: "right" },
                { key: "iterations", label: t("col.iterations"), align: "right" },
                { key: "tool_calls", label: t("col.tools"), align: "right" },
                { key: "discovery_calls", label: t("col.discovery"), align: "right" },
                {
                  key: "warning",
                  label: t("col.warning"),
                  render: (row) => row.warning || "",
                },
                {
                  key: "error",
                  label: t("col.error"),
                  render: (row) => (row.error ? String(row.error).slice(0, 80) : ""),
                },
                {
                  key: "started_at",
                  label: t("col.started_at"),
                  render: (row) => fmtTime(row.started_at),
                },
                {
                  key: "final_content",
                  label: t("col.summary"),
                  render: (row) =>
                    String(row.final_content || "").replace(/\n/g, " ").slice(0, 160),
                },
              ]}
            />

            <div className="control-row">
              <label className="grow">
                <span>{t("brain.inspect")}</span>
                <select
                  value={selectedCycleId}
                  onChange={(event) => setSelectedCycleId(event.target.value)}
                >
                  {cycles.map((cycle) => (
                    <option key={cycle.cycle_id} value={cycle.cycle_id}>
                      {t("brain.inspect_option", {
                        status: statusLabel(cycle.status, t),
                        reason: reasonLabel(cycle.reason, t),
                        iterations: cycle.iterations ?? 0,
                        cycle_id: cycle.cycle_id,
                      })}
                    </option>
                  ))}
                </select>
              </label>
            </div>
          </>
        )}
      </section>

      {selectedCycle ? (
        <>
          {selectedCycle.error ? (
            <Callout title={t("brain.cycle.failed")} bad>
              {String(selectedCycle.error)}
            </Callout>
          ) : null}
          {selectedCycle.warning ? (
            <Callout title={t("brain.cycle.flagged")}>
              {String(selectedCycle.warning)}
            </Callout>
          ) : null}

          <div className="panel">
            <div className="kv-label">{t("brain.final_summary")}</div>
            <div className="prose">
              <Markdown content={String(selectedCycle.final_content || t("brain.no_final_summary"))} />
            </div>
          </div>

          {detailError ? (
            <Callout title={t("brain.cycle.failed")} bad>
              {detailError}
            </Callout>
          ) : null}

          {loadingDetail ? <LoadingBlock label={t("main.spinner")} /> : null}

          <div className="two-col">
            <section>
              <SectionHead
                title={t("brain.tool_calls.title")}
                description={t("brain.tool_calls.desc", { count: toolCalls.length })}
              />
              {!toolCalls.length ? (
                <div className="empty">{t("brain.tool_calls.empty")}</div>
              ) : (
                toolCalls.slice(0, 60).map((event, index) => {
                  const name = String(event.name || "tool");
                  const args = event.arguments || {};
                  const preview = JSON.stringify(args).slice(0, 90);
                  return (
                    <Collapsible
                      key={index}
                      title={`${index + 1}. ${name} — ${preview}`}
                    >
                      <Markdown content={t("brain.tool.arguments")} />
                      <CodeBlock code={JSON.stringify(args, null, 2)} />
                      <Markdown content={t("brain.tool.result")} />
                      <CodeBlock code={String(event.content || "")} />
                    </Collapsible>
                  );
                })
              )}
            </section>
            <section>
              <SectionHead
                title={t("brain.reasoning.title")}
                description={t("brain.reasoning.desc")}
              />
              {observation ? (
                <Collapsible title={t("brain.observation")}>
                  <CodeBlock
                    code={JSON.stringify(observation.observation || {}, null, 2).slice(0, 12000)}
                  />
                </Collapsible>
              ) : null}
              {llmTurns.length ? (
                <Collapsible title={t("brain.model_turns", { count: llmTurns.length })}>
                  {llmTurns.map((turn, index) => {
                    const content = String(turn.content || "").trim();
                    const calls = (turn.tool_calls || []).map((call: JsonObject) =>
                      String(call.name),
                    );
                    return (
                      <div key={index} className="turn-block">
                        <Markdown
                          content={t("brain.turn_line", {
                            index: index + 1,
                            calls: calls.length ? calls.join(", ") : t("brain.turn_none"),
                          })}
                        />
                        {content ? <Markdown content={content} /> : null}
                      </div>
                    );
                  })}
                </Collapsible>
              ) : null}
              <Collapsible title={t("brain.raw_events")}>
                <CodeBlock code={JSON.stringify(events, null, 2).slice(0, 15000)} />
              </Collapsible>
            </section>
          </div>
        </>
      ) : null}
    </div>
  );
}
