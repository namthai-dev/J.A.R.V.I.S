"""Translations for the J.A.R.V.I.S. web interface (English / Vietnamese)."""

from __future__ import annotations

from typing import Any

DEFAULT_LANGUAGE = "en"
SUPPORTED_LANGUAGES: dict[str, str] = {
    "en": "English",
    "vi": "Tiếng Việt",
}

TRANSLATIONS: dict[str, dict[str, str]] = {
    "en": {
        # Sidebar / navigation
        "sidebar.data_observatory": "Data observatory",
        "sidebar.language": "Language",
        "sidebar.supervisor_online": "Supervisor online · {running}/{total} workers",
        "sidebar.supervisor_unavailable": "Supervisor unavailable",
        "sidebar.view": "View",
        "view.overview": "Overview",
        "view.chat": "Chat",
        "view.ask": "Ask data",
        "view.records": "Records",
        "view.crawls": "Crawls",
        "view.brain": "Brain",
        "view.sources": "Sources",
        "sidebar.refresh": "Refresh data",
        "sidebar.last_read": "Last read: {time}",
        "sidebar.config": "Config",
        "sidebar.data": "Data",
        # Hero
        "hero.tagline": (
            "Autonomous data observatory — crawls, signals, and the brain that keeps them honest."
        ),
        "hero.supervisor_online_status": (
            "Supervisor online — {running} of {total} workers running"
        ),
        "hero.supervisor_offline_status": "Supervisor offline — showing files on disk",
        "hero.bar_tip": "{name} — {records} records — worker {worker} — {health}",
        "hero.signal_aria": "Record count by source, coloured by crawl health",
        "hero.legend_note": "bar height = records stored · colour = crawl health",
        "hero.metric.records_collected": "Records collected",
        "hero.metric.records_collected_detail": "across all sources",
        "hero.metric.sources_enabled": "Sources enabled",
        "hero.metric.sources_enabled_detail": "configured in config/sources",
        "hero.metric.recent_failed": "Recent failed crawls",
        "hero.metric.recent_failed_detail": "out of last {count} runs",
        "hero.metric.brain_cycles": "Brain cycles",
        "hero.metric.brain_cycles_detail": "{ok} ok · {warnings} flagged",
        "health.healthy": "healthy",
        "health.duplicate-heavy": "duplicate-heavy",
        "health.failed": "failed",
        "health.disabled": "disabled",
        "health.idle": "idle",
        "health.legend_disabled_idle": "disabled / idle",
        "status.ok": "ok",
        "status.failed": "failed",
        "status.skipped": "skipped",
        "status.running": "running",
        "status.starting": "starting",
        "status.no_worker": "no worker",
        "status.stopped": "stopped",
        "status.unknown": "unknown",
        "status.completed": "completed",
        "status.queued": "queued",
        "reason.timer": "timer",
        "reason.worker_completed": "worker_completed",
        "reason.investigation": "investigation",
        "reason.manual": "manual",
        "yield.none": "no yield yet",
        "yield.new_pct": "{pct}% new",
        "yield.detail": "{stored} new · {duplicates} dup",
        # Daily insight
        "insight.section.title": "Daily insight",
        "insight.section.desc": (
            "AI briefing synthesized from the records collected across all sources"
        ),
        "insight.regenerate": "Regenerate insight",
        "insight.regenerate_help": "Generate a fresh insight from the current stored data",
        "insight.spinner": "Generating insight from collected data…",
        "insight.spinner_today": "Generating today's insight from collected data…",
        "insight.error.title": "Insight generation failed",
        "insight.error.api_key_hint": (
            " Export OPENCODE_API_KEY in the shell running `make web` and regenerate."
        ),
        "insight.empty": (
            'No insight has been generated yet. Use "Regenerate insight" to build one '
            "from the collected data."
        ),
        "insight.kv.date": "Date",
        "insight.kv.generated": "Generated",
        "insight.kv.model": "Model",
        "insight.kv.sources": "Sources",
        "insight.kv.in_window": "In 24h window",
        "insight.kv.in_window_value": "{window} / {total} total",
        "insight.kv.records_reviewed": "Records reviewed",
        "insight.kv.failed_crawls": "Failed crawls",
        "insight.showing_old": (
            "Showing the insight from {date} — today's insight is not available yet."
        ),
        "insight.fallback_to_en": (
            "Showing the English version — the Vietnamese insight is not available yet."
        ),
        "insight.fallback_to_vi": (
            "Showing the Vietnamese version — the English insight is not available yet."
        ),
        "insight.history": "Insight history ({days} days)",
        # Overview
        "overview.sources.title": "Sources on watch",
        "overview.sources.desc": (
            "{count} configured sources, ordered by attention needed"
        ),
        "overview.sources.empty": "No source configurations found in config/sources.",
        "overview.table.source": "Source",
        "overview.table.worker_latest": "Worker · latest run",
        "overview.table.records": "Records",
        "overview.table.new_yield": "New-item yield",
        "overview.crawls.title": "Latest crawls",
        "overview.crawls.desc": "Most recent runs across all workers",
        "overview.crawls.empty": "No crawl runs recorded yet.",
        "overview.crawls.counts": "{stored} new · {updated} updated · {duplicates} dup",
        "overview.brain.title": "Brain pulse",
        "overview.brain.desc": "Latest autonomous cycles and discovery topics",
        "overview.brain.meta": "{reason} · {iterations} iter · {tools} tools",
        "overview.brain.no_summary": "No final summary (cycle skipped or truncated).",
        "overview.brain.empty": "No brain cycles recorded yet.",
        "overview.active_model": "Active model: {model}",
        "model.auto": "auto (best free model from OpenCode Go)",
        "overview.fallback": " · fallback: {models}",
        # Records
        "records.section.title": "Records explorer",
        "records.section.desc": (
            "Search and inspect normalized records stored per source"
        ),
        "records.empty_sources": "No sources or records are available yet.",
        "records.source": "Source",
        "records.search.label": "Search within record data",
        "records.search.placeholder": "Title, topic, author, keyword…",
        "records.limit": "Limit",
        "records.error.read": "Could not read records",
        "records.kv.total": "Total stored",
        "records.kv.showing": "Showing",
        "records.kv.filter": "Filter",
        "records.kv.health": "Source health",
        "records.filter.none": "none",
        "records.empty_match": (
            "No records match this query. Try another source or clear the search."
        ),
        "records.download_csv": "Download CSV",
        "records.download_json": "Download JSON",
        "records.inspect": "Inspect record",
        # Crawls
        "crawls.section.title": "Crawl ledger",
        "crawls.section.desc": (
            "Run history with logs, raw captures, and failure details"
        ),
        "crawls.filter.source": "Source filter",
        "crawls.filter.status": "Status filter",
        "crawls.filter.all_sources": "All sources",
        "crawls.filter.all_statuses": "All statuses",
        "crawls.limit": "Runs shown",
        "crawls.empty": (
            "No runs match these filters. Trigger a crawl with <code>make trigger</code>."
        ),
        "crawls.inspect": "Inspect run",
        "crawls.not_found": "Run record not found",
        "crawls.run_failed": "Run failed",
        "crawls.duration_value": "{seconds} s",
        "crawls.log.title": "Run log",
        "crawls.log.desc": "Structured JSON lines, tail of the run",
        "crawls.log.empty": "No log lines recorded for this run.",
        "crawls.raw.title": "Raw captures",
        "crawls.raw.desc": "{count} captured responses",
        "crawls.raw.preview": "Preview first raw capture",
        "crawls.raw.empty": (
            "No raw captures recorded (run may have failed before writing)."
        ),
        # Brain view
        "brain.section.title": "Brain activity",
        "brain.section.desc": (
            "Autonomous cycles, discovery budget, and reasoning trail"
        ),
        "brain.kv.total": "Total cycles",
        "brain.kv.ok": "OK",
        "brain.kv.skipped": "Skipped",
        "brain.kv.failed": "Failed",
        "brain.kv.warnings": "With warning",
        "brain.kv.avg_iterations": "Avg iterations",
        "brain.model_line": "Active model {model}",
        "brain.fallback": " · fallback {models}",
        "brain.cap_line": (
            " · source cap {cap} · discovery budget {budget} calls/cycle"
        ),
        "brain.cycles.title": "Recent cycles",
        "brain.cycles.desc": "Newest first; select a cycle to read its audit trail",
        "brain.cycles.empty": "No brain cycles recorded yet.",
        "brain.inspect": "Inspect cycle",
        "brain.inspect_option": "{status} · {reason} · {iterations} iter · {cycle_id}",
        "brain.cycle.failed": "Cycle failed",
        "brain.cycle.flagged": "Cycle flagged",
        "brain.final_summary": "Final summary",
        "brain.no_final_summary": "No final summary recorded.",
        "brain.tool_calls.title": "Tool calls",
        "brain.tool_calls.desc": "{count} calls executed in this cycle",
        "brain.tool_calls.empty": "No tool calls recorded.",
        "brain.tool.arguments": "**Arguments**",
        "brain.tool.result": "**Result**",
        "brain.reasoning.title": "Reasoning & observation",
        "brain.reasoning.desc": "Model turns and the observation snapshot",
        "brain.observation": "Observation snapshot",
        "brain.model_turns": "Model turns ({count})",
        "brain.turn_line": "**Turn {index}** — calls: {calls}",
        "brain.turn_none": "none",
        "brain.raw_events": "Raw audit events",
        # Ask data (grounded Q&A)
        "ask.section.title": "Ask the crawled data",
        "ask.section.desc": (
            "Answer questions from records already crawled; when evidence is thin, "
            "offer to trigger the brain to crawl more"
        ),
        "ask.empty": (
            "Ask a question about the data already crawled — answers are grounded in "
            "stored records with evidence and links. If coverage is thin, you can ask "
            "the brain to crawl more data about your question. Examples: “latest Mini PC "
            "reviews”, “Vietnam semiconductor investment news”, or “which companies are "
            "hiring in Vietnam?”"
        ),
        "ask.input.placeholder": "Ask a question about the crawled data…",
        "ask.spinner": "Searching crawled data and drafting an answer…",
        "ask.error": "Could not answer from crawled data: {error}",
        "ask.evidence": "Evidence from crawled data ({count} records)",
        "ask.insufficient": "Not much relevant information was found in the crawled data.",
        "ask.crawl_more": "Ask brain to crawl more data about this question",
        "ask.crawl_submitted": (
            "Crawl request submitted to the brain (request {id}, status: {status}). "
            "It will look for new public sources and start crawling."
        ),
        "ask.crawl_failed": "Could not start crawling: {error}",
        "ask.match_stats": (
            "{matched} matching records of {total} crawled · question-term coverage {coverage}%"
        ),
        # Chat
        "chat.section.title": "Investigate with J.A.R.V.I.S.",
        "chat.section.desc": (
            "Give the brain a topic; it finds a public source, validates it, and adds a "
            "worker to crawl the data"
        ),
        "chat.empty": (
            "Start with a topic you want tracked — for example “Vietnamese startup "
            "funding news”, “open-source LLM releases”, or “climate tech research”. The "
            "brain searches for a public JSON API or RSS feed, validates it, and adds a "
            "worker to crawl it."
        ),
        "chat.input.placeholder": "Topic to investigate and crawl…",
        "chat.submit_error": "Could not submit investigation: {error}",
        "chat.request_not_found": "This investigation request record could not be found.",
        "chat.finished": "Investigation finished.",
        "chat.sources_added": "**Sources added:** {sources}",
        "chat.sources_updated": "**Sources updated:** {sources}",
        "chat.meta": "Request {id} · cycle {cycle}",
        "chat.failed": "Investigation failed.",
        "chat.request": "Request {id}",
        "chat.state.queued": "Queued",
        "chat.state.running": "The brain is investigating",
        "chat.running_line": (
            "_{state} — searching public sources and configuring a worker for this topic…_"
        ),
        "chat.status_line": "Request {id} · status {status}",
        "chat.recent.title": "Recent investigation requests",
        # Sources view
        "sources.section.title": "Sources & config",
        "sources.section.desc": (
            "Source YAML, supervisor processes, settings, and service logs"
        ),
        "sources.select": "Source",
        "sources.config.title": "Source configuration",
        "sources.config.desc": "Validated YAML from config/sources",
        "sources.config.not_found": "Source YAML file not found.",
        "sources.state.title": "Source state",
        "sources.state.desc": "Worker, crawl health, and recent yield",
        "sources.empty": "No source configurations found.",
        "sources.processes.title": "Supervisor processes",
        "sources.processes.desc": "Processes currently owned by the supervisor",
        "sources.processes.unavailable": (
            "Supervisor is not reachable; process table unavailable."
        ),
        "sources.settings.title": "Global settings",
        "sources.settings.not_found": "Settings file not found.",
        "sources.logs.title": "Service logs",
        "sources.logs.desc": "Tail of supervisor and brain logs",
        "sources.logs.supervisor": "**Supervisor**",
        "sources.logs.brain": "**Brain**",
        "sources.logs.no_supervisor": "No supervisor log yet.",
        "sources.logs.no_brain": "No brain log yet.",
        # Shared KV labels / columns
        "kv.worker": "Worker",
        "kv.records": "Records",
        "kv.health": "Health",
        "kv.latest_run": "Latest run",
        "kv.found": "Found",
        "kv.stored": "Stored",
        "kv.updated": "Updated",
        "kv.duplicates": "Duplicates",
        "kv.schedule": "Schedule",
        "kv.mode": "Mode",
        "kv.source": "Source",
        "kv.status": "Status",
        "kv.via": "Via",
        "kv.started": "Started",
        "kv.duration": "Duration",
        "col.date": "date",
        "col.generated_at": "generated_at",
        "col.headline": "headline",
        "col.model": "model",
        "col.records_used": "records_used",
        "col.records_in_window": "records_in_window",
        "col.started_at": "started_at",
        "col.source": "source",
        "col.source_id": "source_id",
        "col.status": "status",
        "col.run_id": "run_id",
        "col.found": "found",
        "col.stored": "stored",
        "col.updated": "updated",
        "col.duplicates": "duplicates",
        "col.duration_s": "duration_s",
        "col.error": "error",
        "col.cycle_id": "cycle_id",
        "col.reason": "reason",
        "col.depth": "depth",
        "col.iterations": "iterations",
        "col.tools": "tools",
        "col.discovery": "discovery",
        "col.warning": "warning",
        "col.summary": "summary",
        "col.created": "created",
        "col.topic": "topic",
        "col.sources_added": "sources_added",
        "col.collected_at": "collected_at",
        "col.via": "via",
        "col.title": "title",
        "col.url": "url",
        "col.summary_text": "summary",
        "col.author": "author",
        "col.published_at": "published_at",
        "col.description": "description",
        "col.name": "name",
        "col.score": "score",
        "col.comments": "comments",
        "col.category": "category",
        "col.tags": "tags",
        "col.location": "location",
        "col.company": "company",
        "col.salary": "salary",
        "col.job_type": "job_type",
        "col.source_name": "source_name",
        "col.snippet": "snippet",
        # Main / errors
        "main.sources_error": "Source configs could not be loaded",
        "main.spinner": "Reading observatory state…",
        "page.title": "J.A.R.V.I.S. — Data Observatory",
    },
    "vi": {
        # Sidebar / navigation
        "sidebar.data_observatory": "Đài quan sát dữ liệu",
        "sidebar.language": "Ngôn ngữ",
        "sidebar.supervisor_online": "Supervisor trực tuyến · {running}/{total} worker",
        "sidebar.supervisor_unavailable": "Supervisor không khả dụng",
        "sidebar.view": "Màn hình",
        "view.overview": "Tổng quan",
        "view.chat": "Trò chuyện",
        "view.ask": "Hỏi dữ liệu",
        "view.records": "Bản ghi",
        "view.crawls": "Thu thập",
        "view.brain": "Bộ não",
        "view.sources": "Nguồn",
        "sidebar.refresh": "Làm mới dữ liệu",
        "sidebar.last_read": "Đọc lần cuối: {time}",
        "sidebar.config": "Cấu hình",
        "sidebar.data": "Dữ liệu",
        # Hero
        "hero.tagline": (
            "Đài quan sát dữ liệu tự động — thu thập, tín hiệu và bộ não luôn giữ "
            "mọi thứ chính xác."
        ),
        "hero.supervisor_online_status": (
            "Supervisor trực tuyến — {running}/{total} worker đang chạy"
        ),
        "hero.supervisor_offline_status": "Supervisor ngoại tuyến — đang hiển thị tệp trên ổ đĩa",
        "hero.bar_tip": "{name} — {records} bản ghi — worker {worker} — {health}",
        "hero.signal_aria": "Số bản ghi theo nguồn, tô màu theo tình trạng thu thập",
        "hero.legend_note": "chiều cao cột = số bản ghi đã lưu · màu = tình trạng thu thập",
        "hero.metric.records_collected": "Bản ghi đã thu thập",
        "hero.metric.records_collected_detail": "trên tất cả nguồn",
        "hero.metric.sources_enabled": "Nguồn đang bật",
        "hero.metric.sources_enabled_detail": "cấu hình trong config/sources",
        "hero.metric.recent_failed": "Lượt thu thập lỗi gần đây",
        "hero.metric.recent_failed_detail": "trong {count} lượt chạy gần nhất",
        "hero.metric.brain_cycles": "Chu kỳ bộ não",
        "hero.metric.brain_cycles_detail": "{ok} thành công · {warnings} có cảnh báo",
        "health.healthy": "tốt",
        "health.duplicate-heavy": "nhiều trùng lặp",
        "health.failed": "lỗi",
        "health.disabled": "đã tắt",
        "health.idle": "chờ",
        "health.legend_disabled_idle": "đã tắt / chờ",
        "status.ok": "thành công",
        "status.failed": "lỗi",
        "status.skipped": "bỏ qua",
        "status.running": "đang chạy",
        "status.starting": "đang khởi động",
        "status.no_worker": "không có worker",
        "status.stopped": "đã dừng",
        "status.unknown": "không rõ",
        "status.completed": "hoàn tất",
        "status.queued": "đang xếp hàng",
        "reason.timer": "hẹn giờ",
        "reason.worker_completed": "worker hoàn tất",
        "reason.investigation": "điều tra",
        "reason.manual": "thủ công",
        "yield.none": "chưa có hiệu suất",
        "yield.new_pct": "{pct}% mới",
        "yield.detail": "{stored} mới · {duplicates} trùng",
        # Daily insight
        "insight.section.title": "Góc nhìn hằng ngày",
        "insight.section.desc": (
            "Bản tóm tắt AI được tổng hợp từ các bản ghi thu thập trên tất cả nguồn"
        ),
        "insight.regenerate": "Tạo lại góc nhìn",
        "insight.regenerate_help": "Tạo góc nhìn mới từ dữ liệu hiện có trong kho",
        "insight.spinner": "Đang tạo góc nhìn từ dữ liệu đã thu thập…",
        "insight.spinner_today": "Đang tạo góc nhìn hôm nay từ dữ liệu đã thu thập…",
        "insight.error.title": "Tạo góc nhìn thất bại",
        "insight.error.api_key_hint": (
            " Hãy export OPENCODE_API_KEY trong terminal chạy `make web` rồi tạo lại."
        ),
        "insight.empty": (
            "Chưa có góc nhìn nào được tạo. Nhấn “Tạo lại góc nhìn” để tạo từ dữ liệu "
            "đã thu thập."
        ),
        "insight.kv.date": "Ngày",
        "insight.kv.generated": "Thời điểm tạo",
        "insight.kv.model": "Mô hình",
        "insight.kv.sources": "Nguồn",
        "insight.kv.in_window": "Trong cửa sổ 24 giờ",
        "insight.kv.in_window_value": "{window} / tổng {total}",
        "insight.kv.records_reviewed": "Bản ghi đã xem xét",
        "insight.kv.failed_crawls": "Lượt thu thập lỗi",
        "insight.showing_old": (
            "Đang hiển thị góc nhìn ngày {date} — góc nhìn hôm nay chưa có."
        ),
        "insight.fallback_to_en": (
            "Đang hiển thị phiên bản tiếng Anh — phiên bản tiếng Việt chưa có."
        ),
        "insight.fallback_to_vi": (
            "Đang hiển thị phiên bản tiếng Việt — phiên bản tiếng Anh chưa có."
        ),
        "insight.history": "Lịch sử góc nhìn ({days} ngày)",
        # Overview
        "overview.sources.title": "Nguồn đang theo dõi",
        "overview.sources.desc": (
            "{count} nguồn đã cấu hình, sắp xếp theo mức cần chú ý"
        ),
        "overview.sources.empty": "Không tìm thấy cấu hình nguồn nào trong config/sources.",
        "overview.table.source": "Nguồn",
        "overview.table.worker_latest": "Worker · lượt chạy gần nhất",
        "overview.table.records": "Bản ghi",
        "overview.table.new_yield": "Tỷ lệ mục mới",
        "overview.crawls.title": "Lượt thu thập gần nhất",
        "overview.crawls.desc": "Các lượt chạy gần nhất trên tất cả worker",
        "overview.crawls.empty": "Chưa có lượt thu thập nào được ghi nhận.",
        "overview.crawls.counts": "{stored} mới · {updated} cập nhật · {duplicates} trùng",
        "overview.brain.title": "Nhịp bộ não",
        "overview.brain.desc": "Các chu kỳ tự động gần nhất và chủ đề khám phá",
        "overview.brain.meta": "{reason} · {iterations} vòng · {tools} công cụ",
        "overview.brain.no_summary": "Không có tóm tắt cuối (chu kỳ bị bỏ qua hoặc bị cắt ngắn).",
        "overview.brain.empty": "Chưa có chu kỳ bộ não nào được ghi nhận.",
        "overview.active_model": "Mô hình đang dùng: {model}",
        "model.auto": "tự động (mô hình miễn phí tốt nhất từ OpenCode Go)",
        "overview.fallback": " · dự phòng: {models}",
        # Records
        "records.section.title": "Khám phá bản ghi",
        "records.section.desc": (
            "Tìm kiếm và xem các bản ghi đã chuẩn hóa được lưu theo từng nguồn"
        ),
        "records.empty_sources": "Chưa có nguồn hoặc bản ghi nào.",
        "records.source": "Nguồn",
        "records.search.label": "Tìm trong dữ liệu bản ghi",
        "records.search.placeholder": "Tiêu đề, chủ đề, tác giả, từ khóa…",
        "records.limit": "Giới hạn",
        "records.error.read": "Không thể đọc bản ghi",
        "records.kv.total": "Tổng đã lưu",
        "records.kv.showing": "Đang hiển thị",
        "records.kv.filter": "Bộ lọc",
        "records.kv.health": "Tình trạng nguồn",
        "records.filter.none": "không có",
        "records.empty_match": (
            "Không có bản ghi phù hợp. Hãy thử nguồn khác hoặc xóa tìm kiếm."
        ),
        "records.download_csv": "Tải CSV",
        "records.download_json": "Tải JSON",
        "records.inspect": "Xem bản ghi",
        # Crawls
        "crawls.section.title": "Sổ theo dõi thu thập",
        "crawls.section.desc": (
            "Lịch sử lượt chạy kèm nhật ký, dữ liệu thô và chi tiết lỗi"
        ),
        "crawls.filter.source": "Lọc theo nguồn",
        "crawls.filter.status": "Lọc theo trạng thái",
        "crawls.filter.all_sources": "Tất cả nguồn",
        "crawls.filter.all_statuses": "Tất cả trạng thái",
        "crawls.limit": "Số lượt hiển thị",
        "crawls.empty": (
            "Không có lượt chạy nào phù hợp các bộ lọc. Kích hoạt thu thập bằng "
            "<code>make trigger</code>."
        ),
        "crawls.inspect": "Xem lượt chạy",
        "crawls.not_found": "Không tìm thấy bản ghi lượt chạy",
        "crawls.run_failed": "Lượt chạy thất bại",
        "crawls.duration_value": "{seconds} giây",
        "crawls.log.title": "Nhật ký lượt chạy",
        "crawls.log.desc": "Các dòng JSON có cấu trúc, phần cuối của lượt chạy",
        "crawls.log.empty": "Không có dòng nhật ký cho lượt chạy này.",
        "crawls.raw.title": "Dữ liệu thô đã thu",
        "crawls.raw.desc": "{count} phản hồi đã ghi lại",
        "crawls.raw.preview": "Xem trước phản hồi thô đầu tiên",
        "crawls.raw.empty": (
            "Không có dữ liệu thô được ghi (lượt chạy có thể đã lỗi trước khi ghi)."
        ),
        # Brain view
        "brain.section.title": "Hoạt động của bộ não",
        "brain.section.desc": (
            "Các chu kỳ tự động, ngân sách khám phá và dấu vết suy luận"
        ),
        "brain.kv.total": "Tổng chu kỳ",
        "brain.kv.ok": "OK",
        "brain.kv.skipped": "Bỏ qua",
        "brain.kv.failed": "Lỗi",
        "brain.kv.warnings": "Có cảnh báo",
        "brain.kv.avg_iterations": "Vòng lặp TB",
        "brain.model_line": "Mô hình đang dùng {model}",
        "brain.fallback": " · dự phòng {models}",
        "brain.cap_line": (
            " · giới hạn nguồn {cap} · ngân sách khám phá {budget} lượt/chu kỳ"
        ),
        "brain.cycles.title": "Chu kỳ gần đây",
        "brain.cycles.desc": (
            "Mới nhất trước; chọn một chu kỳ để xem nhật ký kiểm toán"
        ),
        "brain.cycles.empty": "Chưa có chu kỳ bộ não nào được ghi nhận.",
        "brain.inspect": "Xem chu kỳ",
        "brain.inspect_option": "{status} · {reason} · {iterations} vòng · {cycle_id}",
        "brain.cycle.failed": "Chu kỳ thất bại",
        "brain.cycle.flagged": "Chu kỳ bị gắn cảnh báo",
        "brain.final_summary": "Tóm tắt cuối",
        "brain.no_final_summary": "Không có tóm tắt cuối được ghi.",
        "brain.tool_calls.title": "Lệnh gọi công cụ",
        "brain.tool_calls.desc": "{count} lệnh được thực thi trong chu kỳ này",
        "brain.tool_calls.empty": "Không có lệnh gọi công cụ nào.",
        "brain.tool.arguments": "**Đối số**",
        "brain.tool.result": "**Kết quả**",
        "brain.reasoning.title": "Suy luận & quan sát",
        "brain.reasoning.desc": "Các lượt mô hình và ảnh chụp quan sát",
        "brain.observation": "Ảnh chụp quan sát",
        "brain.model_turns": "Lượt mô hình ({count})",
        "brain.turn_line": "**Lượt {index}** — gọi: {calls}",
        "brain.turn_none": "không có",
        "brain.raw_events": "Sự kiện kiểm toán thô",
        # Ask data (grounded Q&A)
        "ask.section.title": "Hỏi dữ liệu đã thu thập",
        "ask.section.desc": (
            "Trả lời câu hỏi từ các bản ghi đã thu thập; khi dẫn chứng còn mỏng, có tùy chọn "
            "yêu cầu bộ não thu thập thêm dữ liệu"
        ),
        "ask.empty": (
            "Đặt câu hỏi về dữ liệu đã thu thập — câu trả lời dựa trên các bản ghi trong kho "
            "kèm dẫn chứng và liên kết. Nếu dữ liệu còn ít, bạn có thể yêu cầu bộ não thu thập "
            "thêm về câu hỏi của mình. Ví dụ: “đánh giá Mini PC mới nhất”, “tin đầu tư bán dẫn "
            "Việt Nam” hoặc “công ty nào đang tuyển dụng tại Việt Nam?”"
        ),
        "ask.input.placeholder": "Đặt câu hỏi về dữ liệu đã thu thập…",
        "ask.spinner": "Đang tìm trong dữ liệu đã thu thập và soạn câu trả lời…",
        "ask.error": "Không thể trả lời từ dữ liệu đã thu thập: {error}",
        "ask.evidence": "Dẫn chứng từ dữ liệu đã thu thập ({count} bản ghi)",
        "ask.insufficient": "Không tìm thấy nhiều thông tin liên quan trong dữ liệu đã thu thập.",
        "ask.crawl_more": "Yêu cầu bộ não thu thập thêm dữ liệu về câu hỏi này",
        "ask.crawl_submitted": (
            "Đã gửi yêu cầu thu thập tới bộ não (yêu cầu {id}, trạng thái: {status}). "
            "Bộ não sẽ tìm nguồn công khai mới và bắt đầu thu thập."
        ),
        "ask.crawl_failed": "Không thể bắt đầu thu thập: {error}",
        "ask.match_stats": (
            "{matched} bản ghi khớp trong {total} bản ghi đã thu thập · độ phủ từ khóa {coverage}%"
        ),
        # Chat
        "chat.section.title": "Điều tra cùng J.A.R.V.I.S.",
        "chat.section.desc": (
            "Nhập chủ đề cho bộ não; nó tìm nguồn công khai, kiểm tra rồi thêm worker "
            "để thu thập dữ liệu"
        ),
        "chat.empty": (
            "Bắt đầu với một chủ đề bạn muốn theo dõi — ví dụ “tin gọi vốn startup "
            "Việt Nam”, “bản phát hành LLM mã nguồn mở” hoặc “nghiên cứu công nghệ "
            "khí hậu”. Bộ não sẽ tìm API JSON hoặc nguồn RSS công khai, kiểm tra rồi "
            "thêm worker để thu thập."
        ),
        "chat.input.placeholder": "Chủ đề cần điều tra và thu thập…",
        "chat.submit_error": "Không thể gửi yêu cầu điều tra: {error}",
        "chat.request_not_found": "Không tìm thấy bản ghi yêu cầu điều tra này.",
        "chat.finished": "Điều tra đã hoàn tất.",
        "chat.sources_added": "**Nguồn đã thêm:** {sources}",
        "chat.sources_updated": "**Nguồn đã cập nhật:** {sources}",
        "chat.meta": "Yêu cầu {id} · chu kỳ {cycle}",
        "chat.failed": "Điều tra thất bại.",
        "chat.request": "Yêu cầu {id}",
        "chat.state.queued": "Đang xếp hàng",
        "chat.state.running": "Bộ não đang điều tra",
        "chat.running_line": (
            "_{state} — đang tìm nguồn công khai và cấu hình worker cho chủ đề này…_"
        ),
        "chat.status_line": "Yêu cầu {id} · trạng thái {status}",
        "chat.recent.title": "Yêu cầu điều tra gần đây",
        # Sources view
        "sources.section.title": "Nguồn & cấu hình",
        "sources.section.desc": (
            "YAML nguồn, tiến trình supervisor, cài đặt và nhật ký dịch vụ"
        ),
        "sources.select": "Nguồn",
        "sources.config.title": "Cấu hình nguồn",
        "sources.config.desc": "YAML đã kiểm tra từ config/sources",
        "sources.config.not_found": "Không tìm thấy tệp YAML của nguồn.",
        "sources.state.title": "Trạng thái nguồn",
        "sources.state.desc": "Worker, tình trạng thu thập và hiệu suất gần đây",
        "sources.empty": "Không tìm thấy cấu hình nguồn nào.",
        "sources.processes.title": "Tiến trình supervisor",
        "sources.processes.desc": "Các tiến trình hiện do supervisor quản lý",
        "sources.processes.unavailable": (
            "Không thể kết nối supervisor; bảng tiến trình không khả dụng."
        ),
        "sources.settings.title": "Cài đặt chung",
        "sources.settings.not_found": "Không tìm thấy tệp cài đặt.",
        "sources.logs.title": "Nhật ký dịch vụ",
        "sources.logs.desc": "Phần cuối nhật ký supervisor và bộ não",
        "sources.logs.supervisor": "**Supervisor**",
        "sources.logs.brain": "**Bộ não**",
        "sources.logs.no_supervisor": "Chưa có nhật ký supervisor.",
        "sources.logs.no_brain": "Chưa có nhật ký bộ não.",
        # Shared KV labels / columns
        "kv.worker": "Worker",
        "kv.records": "Bản ghi",
        "kv.health": "Tình trạng",
        "kv.latest_run": "Lượt chạy gần nhất",
        "kv.found": "Tìm thấy",
        "kv.stored": "Đã lưu",
        "kv.updated": "Đã cập nhật",
        "kv.duplicates": "Trùng lặp",
        "kv.schedule": "Lịch",
        "kv.mode": "Chế độ",
        "kv.source": "Nguồn",
        "kv.status": "Trạng thái",
        "kv.via": "Phương thức",
        "kv.started": "Bắt đầu",
        "kv.duration": "Thời lượng",
        "col.date": "ngày",
        "col.generated_at": "thời điểm tạo",
        "col.headline": "tiêu đề",
        "col.model": "mô hình",
        "col.records_used": "bản ghi đã xem",
        "col.records_in_window": "bản ghi trong cửa sổ",
        "col.started_at": "bắt đầu lúc",
        "col.source": "nguồn",
        "col.source_id": "mã nguồn",
        "col.status": "trạng thái",
        "col.run_id": "mã lượt chạy",
        "col.found": "tìm thấy",
        "col.stored": "đã lưu",
        "col.updated": "đã cập nhật",
        "col.duplicates": "trùng lặp",
        "col.duration_s": "thời lượng (giây)",
        "col.error": "lỗi",
        "col.cycle_id": "mã chu kỳ",
        "col.reason": "lý do",
        "col.depth": "độ sâu",
        "col.iterations": "số vòng",
        "col.tools": "công cụ",
        "col.discovery": "khám phá",
        "col.warning": "cảnh báo",
        "col.summary": "tóm tắt",
        "col.created": "thời điểm tạo",
        "col.topic": "chủ đề",
        "col.sources_added": "nguồn đã thêm",
        "col.collected_at": "thời điểm thu thập",
        "col.via": "phương thức",
        "col.title": "tiêu đề",
        "col.url": "liên kết",
        "col.summary_text": "tóm tắt",
        "col.author": "tác giả",
        "col.published_at": "xuất bản lúc",
        "col.description": "mô tả",
        "col.name": "tên",
        "col.score": "điểm",
        "col.comments": "bình luận",
        "col.category": "danh mục",
        "col.tags": "thẻ",
        "col.location": "địa điểm",
        "col.company": "công ty",
        "col.salary": "mức lương",
        "col.job_type": "loại công việc",
        "col.source_name": "nguồn dữ liệu",
        "col.snippet": "trích đoạn",
        # Main / errors
        "main.sources_error": "Không thể tải cấu hình nguồn",
        "main.spinner": "Đang đọc trạng thái đài quan sát…",
        "page.title": "J.A.R.V.I.S. — Đài quan sát dữ liệu",
    },
}


def translate(
    lang: str, key: str, *, default: str | None = None, **params: Any
) -> str:
    """Look up a UI string for `lang`, falling back to English and then `default`."""
    table = TRANSLATIONS.get(lang, TRANSLATIONS[DEFAULT_LANGUAGE])
    template = table.get(key)
    if template is None:
        template = TRANSLATIONS[DEFAULT_LANGUAGE].get(
            key, default if default is not None else key
        )
    if params:
        try:
            return template.format(**params)
        except (KeyError, IndexError, ValueError):
            return template
    return template


TRANSLATIONS["en"].update(
    {
        "snapshot.readonly": "Read-only snapshot — the live J.A.R.V.I.S. backend is not connected.",
        "snapshot.generated": "Snapshot generated {time}.",
        "snapshot.live_required": "This action requires the live J.A.R.V.I.S. backend.",
    }
)

TRANSLATIONS["vi"].update(
    {
        "snapshot.readonly": "Bản chụp chỉ đọc — chưa kết nối backend J.A.R.V.I.S. trực tiếp.",
        "snapshot.generated": "Bản chụp được tạo lúc {time}.",
        "snapshot.live_required": "Hành động này cần backend J.A.R.V.I.S. trực tiếp.",
    }
)
