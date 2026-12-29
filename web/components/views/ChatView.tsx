"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { apiGet, apiPost } from "@/lib/api";
import { fmtTime, statusLabel } from "@/lib/format";
import type { Translate } from "@/lib/i18n";
import type { InvestigationRecord, JsonObject } from "@/lib/types";
import { Callout, Collapsible, DataTable, LoadingBlock, Markdown, SectionHead } from "@/components/ui";

interface ChatMessage {
  role: "user" | "assistant";
  content?: string;
  requestId?: string;
}

export default function ChatView({ t, readOnly = false }: { t: Translate; readOnly?: boolean }) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [records, setRecords] = useState<Record<string, InvestigationRecord>>({});
  const [recent, setRecent] = useState<InvestigationRecord[]>([]);
  const [prompt, setPrompt] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);

  const loadRecent = useCallback(async () => {
    try {
      const payload = await apiGet<InvestigationRecord[]>("/api/investigations?limit=10");
      setRecent(Array.isArray(payload) ? payload : []);
    } catch {
      /* Recent list is optional decoration. */
    }
  }, []);

  const loadRecord = useCallback(async (requestId: string) => {
    try {
      const record = await apiGet<InvestigationRecord>(
        `/api/investigations/${encodeURIComponent(requestId)}`,
      );
      setRecords((previous) => ({ ...previous, [requestId]: record }));
    } catch {
      /* surfaced in message area when record stays absent */
    }
  }, []);

  useEffect(() => {
    void loadRecent();
  }, [loadRecent]);

  const pendingIds = messages
    .filter((message) => message.requestId)
    .map((message) => message.requestId!)
    .filter((id) => {
      const record = records[id];
      return !record || record.status === "queued" || record.status === "running";
    });

  useEffect(() => {
    if (!pendingIds.length) return;
    const timer = window.setInterval(() => {
      for (const id of pendingIds) void loadRecord(id);
      void loadRecent();
    }, 3000);
    for (const id of pendingIds) void loadRecord(id);
    return () => window.clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pendingIds.join(","), loadRecord, loadRecent]);

  useEffect(() => {
    if (!pendingIds.length) return;
  }, [pendingIds]);

  const submitPrompt = async () => {
    const cleaned = prompt.trim();
    if (!cleaned || submitting) return;
    setSubmitting(true);
    setError(null);
    setMessages((previous) => [...previous, { role: "user", content: cleaned }]);
    try {
      const record = await apiPost<InvestigationRecord>("/api/investigations", { topic: cleaned });
      setRecords((previous) => ({ ...previous, [record.id]: record }));
      setMessages((previous) => [...previous, { role: "assistant", requestId: record.id }]);
      setPrompt("");
      void loadRecent();
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      setError(t("chat.submit_error", { error: message }));
      setMessages((previous) => [
        ...previous,
        { role: "assistant", content: t("chat.submit_error", { error: message }) },
      ]);
    } finally {
      setSubmitting(false);
      inputRef.current?.focus();
    }
  };

  return (
    <div className="view-stack">
      <SectionHead title={t("chat.section.title")} description={t("chat.section.desc")} />
      {readOnly ? (
        <Callout title={t("snapshot.readonly")}>{t("snapshot.live_required")}</Callout>
      ) : null}
      {error ? (
        <Callout title={t("chat.failed")} bad>
          {error}
        </Callout>
      ) : null}

      <div className="chat-window">
        {!messages.length ? <div className="empty">{t("chat.empty")}</div> : null}
        {messages.map((message, index) => {
          if (message.role === "user") {
            return (
              <div className="chat-message chat-user" key={index}>
                <div className="chat-bubble">
                  <Markdown content={message.content || ""} />
                </div>
              </div>
            );
          }
          if (!message.requestId) {
            return (
              <div className="chat-message chat-assistant" key={index}>
                <div className="chat-bubble">
                  <Markdown content={message.content || ""} />
                </div>
              </div>
            );
          }
          const record = records[message.requestId];
          return (
            <div className="chat-message chat-assistant" key={index}>
              <div className="chat-bubble">
                {!record ? (
                  <LoadingBlock label={t("chat.state.running")} />
                ) : record.status === "completed" ? (
                  <>
                    <Markdown content={String(record.response || t("chat.finished"))} />
                    {(record.sources_added || []).length ? (
                      <Markdown
                        content={t("chat.sources_added", {
                          sources: (record.sources_added || [])
                            .map((source) => `\`${source}\``)
                            .join(", "),
                        })}
                      />
                    ) : null}
                    {(record.sources_updated || []).length ? (
                      <Markdown
                        content={t("chat.sources_updated", {
                          sources: (record.sources_updated || [])
                            .map((source) => `\`${source}\``)
                            .join(", "),
                        })}
                      />
                    ) : null}
                    <div className="caption">
                      {t("chat.meta", {
                        id: record.id,
                        cycle: record.cycle_id || "—",
                      })}
                      {record.warning ? ` · ${record.warning}` : ""}
                    </div>
                  </>
                ) : record.status === "failed" ? (
                  <>
                    <div className="error-text">{record.error || t("chat.failed")}</div>
                    <div className="caption">{t("chat.request", { id: record.id })}</div>
                  </>
                ) : (
                  <>
                    <div className="running-line">
                      {t("chat.running_line", {
                        state:
                          record.status === "queued"
                            ? t("chat.state.queued")
                            : t("chat.state.running"),
                      })}
                    </div>
                    <div className="caption">
                      {t("chat.status_line", {
                        id: record.id,
                        status: statusLabel(record.status, t),
                      })}
                    </div>
                  </>
                )}
              </div>
            </div>
          );
        })}
      </div>

      <div className="chat-composer">
        <textarea
          ref={inputRef}
          value={prompt}
          onChange={(event) => setPrompt(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              void submitPrompt();
            }
          }}
          placeholder={t("chat.input.placeholder")}
          rows={2}
          disabled={submitting || readOnly}
        />
        <button
          className="btn btn-primary"
          onClick={() => void submitPrompt()}
          disabled={submitting || readOnly}
        >
          {submitting ? "…" : "Send"}
        </button>
      </div>

      {recent.length ? (
        <Collapsible title={t("chat.recent.title")}>
          <DataTable
            rows={recent}
            maxHeight={340}
            columns={[
              { key: "created", label: t("col.created"), render: (row) => fmtTime(row.created_at) },
              { key: "topic", label: t("col.topic") },
              { key: "status", label: t("col.status"), render: (row) => statusLabel(row.status, t) },
              {
                key: "sources_added",
                label: t("col.sources_added"),
                render: (row) => (row.sources_added || []).join(", "),
              },
              {
                key: "summary",
                label: t("col.summary"),
                render: (row) =>
                  String(row.response || row.error || "")
                    .replace(/\n/g, " ")
                    .slice(0, 160),
              },
            ]}
          />
        </Collapsible>
      ) : null}
    </div>
  );
}
