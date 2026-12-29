"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { apiGet, apiPost } from "@/lib/api";
import { fmtInt, statusLabel } from "@/lib/format";
import type { Translate } from "@/lib/i18n";
import type { InvestigationRecord, JsonObject } from "@/lib/types";
import {
  Callout,
  Collapsible,
  DataTable,
  LoadingBlock,
  Markdown,
  SectionHead,
} from "@/components/ui";

interface AskMessage {
  role: "user" | "assistant";
  content?: string;
  error?: boolean;
  question?: string;
  answer?: string;
  records?: JsonObject[];
  insufficient?: boolean;
  matched_records?: number;
  total_records?: number;
  token_coverage?: number;
  crawlRequest?: InvestigationRecord;
}

export default function AskView({
  t,
  lang,
  readOnly = false,
}: {
  t: Translate;
  lang: string;
  readOnly?: boolean;
}) {
  const [history, setHistory] = useState<AskMessage[]>([]);
  const [prompt, setPrompt] = useState("");
  const [asking, setAsking] = useState(false);
  const [lookingUpCrawl, setLookingUpCrawl] = useState<number | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);

  const pollPendingCrawls = useCallback(async () => {
    setHistory((previous) => {
      const pending = previous
        .map((message, index) => ({ message, index }))
        .filter(
          ({ message }) =>
            message.crawlRequest &&
            (message.crawlRequest.status === "queued" || message.crawlRequest.status === "running"),
        );
      if (!pending.length) return previous;
      void Promise.all(
        pending.map(async ({ index }) => {
          const record = await apiGet<InvestigationRecord>(
            `/api/investigations/${encodeURIComponent(history[index].crawlRequest!.id)}`,
          ).catch(() => null);
          if (!record) return;
          setHistory((current) => {
            const copy = [...current];
            if (copy[index]?.crawlRequest?.id === record.id) {
              copy[index] = { ...copy[index], crawlRequest: record };
            }
            return copy;
          });
        }),
      );
      return previous;
    });
  }, [history]);

  useEffect(() => {
    const hasPending = history.some(
      (message) =>
        message.crawlRequest &&
        (message.crawlRequest.status === "queued" || message.crawlRequest.status === "running"),
    );
    if (!hasPending) return;
    const timer = window.setInterval(() => void pollPendingCrawls(), 3000);
    return () => window.clearInterval(timer);
  }, [history, pollPendingCrawls]);

  const submitQuestion = async () => {
    const cleaned = prompt.trim();
    if (!cleaned || asking) return;
    setAsking(true);
    setPrompt("");
    setHistory((previous) => [...previous, { role: "user", content: cleaned }]);
    try {
      const result = await apiPost<JsonObject>("/api/ask", { question: cleaned, language: lang });
      setHistory((previous) => [
        ...previous,
        {
          role: "assistant",
          question: String(result.question || cleaned),
          answer: String(result.answer || ""),
          records: (result.records || []) as JsonObject[],
          insufficient: Boolean(result.insufficient),
          matched_records: Number(result.matched_records || 0),
          total_records: Number(result.total_records || 0),
          token_coverage: Number(result.token_coverage || 0),
        },
      ]);
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      setHistory((previous) => [
        ...previous,
        {
          role: "assistant",
          error: true,
          content: t("ask.error", { error: message }),
        },
      ]);
    } finally {
      setAsking(false);
      inputRef.current?.focus();
    }
  };

  const requestCrawlMore = async (index: number, question: string) => {
    setLookingUpCrawl(index);
    try {
      const record = await apiPost<InvestigationRecord>("/api/investigations", {
        topic: question,
      });
      setHistory((previous) => {
        const copy = [...previous];
        copy[index] = { ...copy[index], crawlRequest: record };
        return copy;
      });
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      setHistory((previous) => {
        const copy = [...previous];
        copy[index] = {
          ...copy[index],
          crawlRequest: {
            id: "—",
            topic: question,
            status: "failed",
            error: message,
          },
        };
        return copy;
      });
    } finally {
      setLookingUpCrawl(null);
    }
  };

  return (
    <div className="view-stack">
      <SectionHead title={t("ask.section.title")} description={t("ask.section.desc")} />
      {readOnly ? (
        <Callout title={t("snapshot.readonly")}>{t("snapshot.live_required")}</Callout>
      ) : null}
      <div className="chat-window">
        {!history.length ? <div className="empty">{t("ask.empty")}</div> : null}
        {history.map((message, index) => {
          if (message.role === "user") {
            return (
              <div className="chat-message chat-user" key={index}>
                <div className="chat-bubble">
                  <Markdown content={message.content || ""} />
                </div>
              </div>
            );
          }
          if (message.error) {
            return (
              <div className="chat-message chat-assistant" key={index}>
                <div className="chat-bubble">
                  <div className="error-text">{message.content}</div>
                </div>
              </div>
            );
          }
          const matched = Number(message.matched_records || 0);
          const total = Number(message.total_records || 0);
          const coverage = Math.round(Number(message.token_coverage || 0) * 100);
          const crawlRequest = message.crawlRequest;
          const crawlStatus = crawlRequest?.status || "queued";
          return (
            <div className="chat-message chat-assistant" key={index}>
              <div className="chat-bubble">
                <Markdown content={message.answer || ""} />
                <div className="caption">
                  {t("ask.match_stats", {
                    matched: fmtInt(matched),
                    total: fmtInt(total),
                    coverage,
                  })}
                </div>
                {(message.records || []).length ? (
                  <Collapsible
                    title={t("ask.evidence", { count: (message.records || []).length })}
                  >
                    <DataTable
                      rows={message.records || []}
                      maxHeight={280}
                      columns={[
                        {
                          key: "source_name",
                          label: t("col.source_name"),
                          render: (row) => row.source_name || row.source_id || "—",
                        },
                        { key: "title", label: t("col.title") },
                        {
                          key: "url",
                          label: t("col.url"),
                          render: (row) =>
                            row.url ? (
                              <a href={String(row.url)} target="_blank" rel="noreferrer noopener">
                                {String(row.url).slice(0, 64)}
                              </a>
                            ) : (
                              "—"
                            ),
                        },
                        { key: "published_at", label: t("col.published_at") },
                        { key: "collected_at", label: t("col.collected_at") },
                        { key: "snippet", label: t("col.snippet") },
                        { key: "score", label: t("col.score"), align: "right" },
                      ]}
                    />
                  </Collapsible>
                ) : null}
                {message.insufficient ? (
                  <>
                    <div className="sub-note" style={{ marginTop: 10 }}>
                      {t("ask.insufficient")}
                    </div>
                    {crawlRequest ? (
                      crawlStatus === "failed" ? (
                        <div className="warn-box">
                          {t("ask.crawl_failed", {
                            error: crawlRequest.error || statusLabel(crawlStatus, t),
                          })}
                        </div>
                      ) : (
                        <div className="success-box">
                          {t("ask.crawl_submitted", {
                            id: crawlRequest.id || "—",
                            status: statusLabel(crawlStatus, t),
                          })}
                        </div>
                      )
                    ) : (
                      <button
                        className="btn"
                        style={{ width: "100%", marginTop: 10 }}
                        onClick={() => void requestCrawlMore(index, message.question || "")}
                        disabled={lookingUpCrawl === index}
                      >
                        {lookingUpCrawl === index ? "…" : t("ask.crawl_more")}
                      </button>
                    )}
                  </>
                ) : null}
              </div>
            </div>
          );
        })}
        {asking ? <LoadingBlock label={t("ask.spinner")} /> : null}
      </div>

      <div className="chat-composer">
        <textarea
          ref={inputRef}
          value={prompt}
          onChange={(event) => setPrompt(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              void submitQuestion();
            }
          }}
          placeholder={t("ask.input.placeholder")}
          rows={2}
          disabled={asking || readOnly}
        />
        <button
          className="btn btn-primary"
          onClick={() => void submitQuestion()}
          disabled={asking || readOnly}
        >
          {asking ? "…" : "Ask"}
        </button>
      </div>
      {history.some((message) => message.error) ? (
        <Callout title={t("ask.error", { error: "" })} bad>
          {history.filter((message) => message.error).map((message) => message.content).join(" ")}
        </Callout>
      ) : null}
    </div>
  );
}
