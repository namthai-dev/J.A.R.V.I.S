"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { apiGet } from "@/lib/api";
import {
  configuredModelLabel,
  fmtInt,
  fmtTime,
  healthColor,
  healthLabel,
  shortPath,
  statusLabel,
} from "@/lib/format";
import { makeTranslate } from "@/lib/i18n";
import i18nStatic from "@/lib/i18n-data.json";
import type { DashboardData, I18nData, ViewKey } from "@/lib/types";
import { VIEWS } from "@/lib/types";
import { Callout, Dot, LoadingBlock } from "@/components/ui";
import OverviewView from "@/components/views/OverviewView";
import ChatView from "@/components/views/ChatView";
import AskView from "@/components/views/AskView";
import RecordsView from "@/components/views/RecordsView";
import CrawlsView from "@/components/views/CrawlsView";
import BrainView from "@/components/views/BrainView";
import SourcesView from "@/components/views/SourcesView";

const VIEW_KEYS: Record<ViewKey, string> = {
  overview: "view.overview",
  chat: "view.chat",
  ask: "view.ask",
  records: "view.records",
  crawls: "view.crawls",
  brain: "view.brain",
  sources: "view.sources",
};

const VIEW_GLYPHS: Record<ViewKey, string> = {
  overview: "◈",
  chat: "✉",
  ask: "?",
  records: "▤",
  crawls: "↻",
  brain: "✦",
  sources: "⚙",
};

function Hero({ dashboard, t }: { dashboard: DashboardData; t: ReturnType<typeof makeTranslate> }) {
  const supervisor = dashboard.supervisor || {};
  const totals = dashboard.totals || {};
  const rows = dashboard.sources || [];
  const available = Boolean(supervisor.available);
  const running = Number(totals.workers_running || 0);
  const total = Number(totals.workers_total || 0);
  const beacon = available
    ? total && running === total
      ? "dot dot-moss"
      : "dot dot-amber"
    : "dot dot-red";
  const statusText = available
    ? t("hero.supervisor_online_status", { running, total })
    : t("hero.supervisor_offline_status");

  const maxRecords = rows.reduce((max, row) => Math.max(max, Number(row.records || 0)), 0) || 1;
  const sortedRows = [...rows].sort((a, b) => Number(b.records || 0) - Number(a.records || 0));
  const metrics = [
    {
      value: fmtInt(totals.records),
      label: t("hero.metric.records_collected"),
      detail: t("hero.metric.records_collected_detail"),
    },
    {
      value: `${Number(totals.enabled_sources || 0)}/${Number(totals.sources || 0)}`,
      label: t("hero.metric.sources_enabled"),
      detail: t("hero.metric.sources_enabled_detail"),
    },
    {
      value: fmtInt(totals.recent_failed),
      label: t("hero.metric.recent_failed"),
      detail: t("hero.metric.recent_failed_detail", {
        count: Math.min(Number(totals.recent_runs || 0), 50),
      }),
    },
    {
      value: fmtInt(totals.brain_cycles),
      label: t("hero.metric.brain_cycles"),
      detail: t("hero.metric.brain_cycles_detail", {
        ok: Number(totals.brain_ok || 0),
        warnings: Number(totals.brain_warnings || 0),
      }),
    },
  ];

  return (
    <header className="hero">
      <div className="hero-top">
        <div>
          <div className="wordmark">J.A.R.V.I.S.</div>
          <div className="tagline">{t("hero.tagline")}</div>
        </div>
        <div className="hero-status">
          <Dot className={beacon} />
          <span>{statusText}</span>
        </div>
      </div>
      <div className="signal-band" role="img" aria-label={t("hero.signal_aria")}>
        {sortedRows.length ? (
          sortedRows.map((row) => {
            const records = Number(row.records || 0);
            const height = 6 + Math.round(48 * Math.sqrt(records / maxRecords));
            const tip = t("hero.bar_tip", {
              name: row.name,
              records: fmtInt(records),
              worker: statusLabel(row.worker_status, t),
              health: healthLabel(row.health, t),
            });
            return (
              <div
                className="signal"
                key={row.id}
                style={{ height, background: healthColor(row.health) }}
                title={tip}
                aria-label={tip}
              />
            );
          })
        ) : (
          <div className="signal" style={{ height: 6, background: "var(--line)" }} />
        )}
      </div>
      <div className="legend">
        <span className="legend-item">
          <Dot className="dot dot-moss" />
          {healthLabel("healthy", t)}
        </span>
        <span className="legend-item">
          <Dot className="dot dot-amber" />
          {healthLabel("duplicate-heavy", t)}
        </span>
        <span className="legend-item">
          <Dot className="dot dot-red" />
          {healthLabel("failed", t)}
        </span>
        <span className="legend-item">
          <Dot className="dot dot-muted" />
          {t("health.legend_disabled_idle")}
        </span>
        <span className="legend-note">{t("hero.legend_note")}</span>
      </div>
      <div className="metrics">
        {metrics.map((metric) => (
          <div className="metric" key={metric.label}>
            <div className="metric-value">{metric.value}</div>
            <div className="metric-label">{metric.label}</div>
            <div className="metric-detail">{metric.detail}</div>
          </div>
        ))}
      </div>
    </header>
  );
}

const STATIC_I18N = i18nStatic as unknown as I18nData;

export default function Observatory() {
  const [i18n, setI18n] = useState<I18nData>(STATIC_I18N);
  const [lang, setLang] = useState<string>(STATIC_I18N.default || "en");
  const [dashboard, setDashboard] = useState<DashboardData | null>(null);
  const [view, setView] = useState<ViewKey>("overview");
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [refreshToken, setRefreshToken] = useState(0);

  const loadDashboard = useCallback(async () => {
    try {
      const payload = await apiGet<DashboardData>("/api/dashboard");
      setDashboard(payload);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    apiGet<DashboardData>("/api/dashboard")
      .then((dashboardData) => {
        if (cancelled) return;
        setDashboard(dashboardData);
        setError(null);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    const hash = window.location.hash.replace("#", "") as ViewKey;
    if (VIEWS.includes(hash)) setView(hash);
  }, []);

  const changeView = (next: ViewKey) => {
    setView(next);
    window.history.replaceState(null, "", `#${next}`);
  };

  const changeLanguage = (next: string) => {
    setLang(next);
    try {
      window.localStorage.setItem("jarvis_lang", next);
    } catch {
      /* ignore storage errors */
    }
  };

  useEffect(() => {
    const saved = (() => {
      try {
        return window.localStorage.getItem("jarvis_lang");
      } catch {
        return null;
      }
    })();
    if (!saved || !i18n) return;
    if (i18n.languages[saved]) setLang(saved);
  }, [i18n]);

  const refresh = async () => {
    setRefreshing(true);
    await loadDashboard();
    setRefreshToken((value) => value + 1);
    setRefreshing(false);
  };

  const t = useMemo(() => {
    if (!i18n) {
      return (key: string) => key;
    }
    return makeTranslate(i18n.translations, i18n.default, lang);
  }, [i18n, lang]);

  if (loading) {
    return (
      <main className="boot-screen">
        <div className="boot-mark">J.A.R.V.I.S.</div>
        <LoadingBlock label={t("main.spinner")} />
      </main>
    );
  }

  if (error && !dashboard) {
    return (
      <main className="boot-screen">
        <div className="boot-mark">J.A.R.V.I.S.</div>
        <Callout title="Could not load observatory" bad>
          {error}
        </Callout>
        <button className="btn" onClick={() => void refresh()}>
          Retry
        </button>
      </main>
    );
  }

  if (!dashboard || !i18n) {
    return null;
  }

  const supervisor = dashboard.supervisor || {};
  const totals = dashboard.totals || {};
  const online = Boolean(supervisor.available);
  const running = Number(totals.workers_running || 0);
  const total = Number(totals.workers_total || 0);
  const beacon = online ? (total && running === total ? "dot dot-moss" : "dot dot-amber") : "dot dot-red";
  const sideStatus = online
    ? t("sidebar.supervisor_online", { running, total })
    : t("sidebar.supervisor_unavailable");

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="side-brand">
          <div className="side-mark">J.A.R.V.I.S.</div>
          <div className="side-sub">{t("sidebar.data_observatory")}</div>
        </div>
        <div className="side-rule" />
        <label className="side-lang">
          <span>{t("sidebar.language")}</span>
          <select
            value={lang}
            onChange={(event) => changeLanguage(event.target.value)}
            aria-label={t("sidebar.language")}
          >
            {Object.entries(i18n.languages).map(([code, label]) => (
              <option key={code} value={code}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <div className="side-rule" />
        <div className="side-live">
          <Dot className={beacon} />
          <span>{sideStatus}</span>
        </div>
        <div className="side-rule" />
        <nav className="side-nav" aria-label={t("sidebar.view")}>
          {VIEWS.map((key) => (
            <button
              key={key}
              className={`nav-item${view === key ? " active" : ""}`}
              onClick={() => changeView(key)}
            >
              <span className="nav-glyph" aria-hidden="true">
                {VIEW_GLYPHS[key]}
              </span>
              <span>{t(VIEW_KEYS[key])}</span>
            </button>
          ))}
        </nav>
        <div className="side-rule" />
        <button className="btn side-refresh" onClick={() => void refresh()} disabled={refreshing}>
          {refreshing ? "…" : t("sidebar.refresh")}
        </button>
        <div className="side-meta">
          <div>{t("sidebar.last_read", { time: fmtTime(totals.generated_at) })}</div>
          <div>
            {t("sidebar.config")}: {shortPath(dashboard.config_dir)}
          </div>
          <div>
            {t("sidebar.data")}: {shortPath(dashboard.data_dir)}
          </div>
        </div>
      </aside>

      <main className="main">
        <Hero dashboard={dashboard} t={t} />
        {error ? (
          <Callout title="Error" bad>
            {error}
          </Callout>
        ) : null}
        {dashboard.snapshot_mode ? (
          <Callout title={t("snapshot.readonly")}>
            {t("snapshot.generated", {
              time: fmtTime(dashboard.snapshot_generated_at),
            })}
          </Callout>
        ) : null}
        {view === "overview" ? (
          <OverviewView
            dashboard={dashboard}
            t={t}
            lang={lang}
            readOnly={Boolean(dashboard.snapshot_mode)}
          />
        ) : null}
        {view === "chat" ? <ChatView t={t} readOnly={Boolean(dashboard.snapshot_mode)} /> : null}
        {view === "ask" ? (
          <AskView t={t} lang={lang} readOnly={Boolean(dashboard.snapshot_mode)} />
        ) : null}
        {view === "records" ? <RecordsView dashboard={dashboard} t={t} /> : null}
        {view === "crawls" ? <CrawlsView dashboard={dashboard} t={t} /> : null}
        {view === "brain" ? <BrainView dashboard={dashboard} t={t} /> : null}
        {view === "sources" ? (
          <SourcesView dashboard={dashboard} t={t} refreshToken={refreshToken} />
        ) : null}
        <footer className="footer-note">
          {configuredModelLabel(dashboard.settings, t)}
        </footer>
      </main>
    </div>
  );
}
