import difflib
import logging
import re
import webbrowser
from collections import defaultdict
from pathlib import Path

import sqlparse

from core.inform.dashboard_helper import _format_down
from core.inform.dashboard_helper import html_template
from core.inform.dashboard_helper import render_charts
from core.inform.dashboard_helper import render_summary_tiles
from core.inform.informer import Informer
from core.models import PatternEndEvent
from core.models import PatternEvent
from core.models import PatternType
from core.pattern_storage import PatternStorage
from core.pattern_storage import StorageEntry
from core.utils import LITERAL_RE
from core.utils import geometric_mean

logger = logging.getLogger("informer")


# =========================================================
# Data Model (aggregation layer)
# =========================================================


class DashboardModel:
    def __init__(
        self,
        storage: PatternStorage,
        benchmarks: dict[int, dict] | None = None,
    ):
        self.storage = storage
        self._benchmarks = benchmarks or {}

        # Events live on their StorageEntry now; the model just reads them back.
        self.events_by_type = defaultdict(list)
        for pattern_type, entries in storage.items():
            for entry in entries:
                self.events_by_type[pattern_type].extend(entry.events)

    # -----------------------------
    # High-level stats (from storage)
    # -----------------------------
    def stats(self):
        instance_counts = {}
        line_counts = {}

        for pattern_type, entries in self.storage.items():
            name = pattern_type.name

            instance_counts[name] = sum(e.pattern_occurences for e in entries)
            line_counts[name] = sum(e.total_number_of_queries for e in entries)

        return {
            "instance_counts": instance_counts,
            "line_counts": line_counts,
        }

    # -----------------------------
    # Distribution data
    # -----------------------------
    def distributions(self):
        lengths = defaultdict(list)
        durations = defaultdict(list)

        for t, events in self.events_by_type.items():
            name = t.name
            for e in events:
                if not e.records:
                    continue

                lengths[name].append(len(e.records))
                durations[name].append(e.records[-1].timestamp - e.records[0].timestamp)

        return {
            "lengths": lengths,
            "durations": durations,
        }

    def benchmark_stats(self) -> tuple[dict, float | None, dict]:
        event_type_by_id = {id(e): t.name for t, events in self.events_by_type.items() for e in events}

        speedups = defaultdict(list)
        accuracy_counts = defaultdict(lambda: {"accurate": 0, "inaccurate": 0, "unknown": 0})

        for event_id, info in self._benchmarks.items():
            pattern_type = event_type_by_id.get(event_id)
            if pattern_type is None:
                continue

            original = info.get("original")
            rewritten = info.get("rewritten")
            accurate = info.get("accurate")
            if accurate is True and original and rewritten and original["mean"] > 0 and rewritten["mean"] > 0:
                speedups[pattern_type].append(original["mean"] / rewritten["mean"])

            if accurate:
                accuracy_counts[pattern_type]["accurate"] += 1
            elif accurate is False:
                accuracy_counts[pattern_type]["inaccurate"] += 1
            else:
                accuracy_counts[pattern_type]["unknown"] += 1

        avg_speedup = {t: geometric_mean(v) for t, v in speedups.items() if v}
        # overall pooled over all events, so every rewrite counts once regardless of type
        all_speedups = [s for v in speedups.values() for s in v]
        overall_speedup = geometric_mean(all_speedups) if all_speedups else None
        return avg_speedup, overall_speedup, dict(accuracy_counts)

    # -----------------------------
    # Pattern Storage Entry access
    # -----------------------------
    def entries(self, pattern_type):
        return self.storage.get(pattern_type)

    def types(self):
        return self.storage.types()

    def bursts(self, pattern_type):
        return self.events_by_type[pattern_type]


# =========================================================
# Utilities
# =========================================================


class SQLDiffFormatter:
    """Reusable SQL diff helper."""

    @staticmethod
    def diff(a: str, b: str) -> str:
        diff = difflib.ndiff(a.split(), b.split())
        out = []

        for token in diff:
            if token.startswith("+ "):
                out.append(f"<span style='background:#c8f7c5'>{token[2:]}</span>")
            elif token.startswith("  "):
                out.append(token[2:])

        return " ".join(out)


# =========================================================
# Dashboard Informer (main component)
# =========================================================


class DashboardInformer(Informer):
    """
    Builds an HTML dashboard from PatternEndEvents.
    """

    def __init__(
        self,
        storage: PatternStorage,
        output_path: str = "dashboard.html",
        auto_open: bool = True,
    ):
        self.storage = storage
        self.output_path = Path(output_path)
        self.auto_open = auto_open
        self._opened = False
        self._benchmarks: dict[int, dict] = {}
        self._rendered_variant_cache: dict[int, str] = {}

        # -----------------------------
        # Public API
        # -----------------------------

    def inform(
        self,
        events: list[PatternEvent] | None = None,
        final: bool = False,
        benchmarks: dict[int, dict] | None = None,
    ):
        """Render the dashboard from the (already populated) PatternStorage.

        Ingestion into storage is owned by the pipeline, not the informer, so
        this only reads. The dashboard is rendered once, when finalised, since
        it is not shown to the user until then.
        """
        if benchmarks:
            self._benchmarks.update(benchmarks)

        if not final:
            return

        self._write_dashboard()

        if self.auto_open and not self._opened:
            webbrowser.open(self.output_path.resolve().as_uri())
            self._opened = True

    # -----------------------------
    # Build pipeline
    # -----------------------------
    def _write_dashboard(self):
        model = DashboardModel(self.storage, self._benchmarks)
        html = self._render(model)
        self.output_path.write_text(html, encoding="utf-8")

    def _render(self, model: DashboardModel) -> str:
        stats = model.stats()
        dists = model.distributions()
        avg_speedup, overall_speedup, accuracy_counts = model.benchmark_stats()

        return html_template(
            summary=render_summary_tiles(stats, overall_speedup, accuracy_counts),
            charts=render_charts(stats, dists, avg_speedup, accuracy_counts),
            sections=self._render_sections(model),
        )

    # -----------------------------
    # Sections
    # -----------------------------
    def _render_sections(self, model: DashboardModel) -> str:
        return "".join(self._render_pattern_section(t, model.entries(t)) for t in model.types())

    def _render_entry(
        self,
        entry: StorageEntry,
        pattern_id: int,
        pattern_type: PatternType,
        concrete_events: list | None = None,
    ) -> str:
        concrete_events = concrete_events or []

        concrete_section = ""
        if concrete_events:
            concrete_items = "".join(
                f"""
                <details class="concrete-pattern">
                    <summary><b>Variant {idx + 1}:</b> {self._variant_description(event)}</summary>
                    {self._format_concrete_query_sequence(event)}
                </details>
                """
                for idx, event in enumerate(concrete_events)
            )
            concrete_section = f"""
            <details class="concrete-patterns">
                <summary> <b>{len(concrete_events)} concrete pattern variant(s) and suggested corrections.</b></summary>
                {concrete_items}
            </details>
            """

        return f"""
        <div class="card">
            <h3>Pattern {pattern_type.value}{pattern_id}</h3>
            <p><b>Occurrences:</b> {entry.pattern_occurences} &emsp;
            <b>Avg length:</b> {entry.average_pattern_length:.2f} &emsp;
            <b>Variants:</b> {len(concrete_events)}</p>
            <p><b>Representative queries:</b></p>
            <pre>{self._format_queries_placeholder(entry.representative)}</pre>
            {concrete_section}
        </div>
        """

    def _variant_description(self, event: PatternEndEvent) -> str:
        """Find a short description of the variant. Currently based on the literals that were replaced by mask_sql()."""
        if not event.records:
            return "unknown variant"

        first_sql = event.records[0].sql.strip()
        first_sql = re.sub(r"\s+", " ", first_sql)
        escaped_sql = first_sql.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

        literal_match = None
        for m in LITERAL_RE.finditer(escaped_sql):
            literal = m.group(0)
            if len(literal) == 1 and literal.isdigit():
                continue
            literal_match = m
            break

        if literal_match:
            start = max(0, literal_match.start() - 20)
            end = min(len(escaped_sql), literal_match.end() + 20)
            snippet = escaped_sql[start:end]
            if start > 0:
                snippet = "..." + snippet
            if end < len(escaped_sql):
                snippet = snippet + "..."
        else:
            snippet = escaped_sql[:50]
            if len(escaped_sql) > 50:
                snippet += "..."

        return self._highlight_literals(snippet)

    def _render_pattern_section(self, pattern_type, entries) -> str:
        sorted_entries = sorted(
            entries,
            key=lambda e: e.pattern_occurences * e.average_pattern_length,
            reverse=True,
        )
        entry_cards = "".join(
            self._render_entry(e, idx + 1, pattern_type, e.events) for idx, e in enumerate(sorted_entries)
        )

        return f"""
        <details class="pattern-section">
            <summary class="pattern-summary">
                {pattern_type.name} ({sum(e.pattern_occurences for e in entries)} Patterns,
                {sum(e.total_number_of_queries for e in entries)} Queries in total)
            </summary>
            <section class="pattern-content">
                {entry_cards}
            </section>
        </details>
        """

    # -----------------------------
    # Query formatting
    # -----------------------------
    @staticmethod
    def _highlight_question_marks(sql: str) -> str:
        return sql.replace("?", "<span class='question-mark'>?</span>")

    def _format_queries_placeholder(self, repr: list[str]) -> str:
        queries = [q.strip() for q in repr if q.strip()]

        out = []
        for i, query in enumerate(queries):
            sql = self._highlight_question_marks(self._escape_html(query))
            out.append(f"<b>-- Query {i} --</b>\n{sql}")

        return "\n\n".join(out)

    @staticmethod
    def _highlight_literals(sql: str) -> str:
        """Highlight exactly the substrings mask_sql() would replace; uses the same regex"""
        return LITERAL_RE.sub(lambda m: f"<span class='question-mark'>{m.group(0)}</span>", sql)

    @staticmethod
    def _escape_html(s: str) -> str:
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    @staticmethod
    def _format_sql(sql: str) -> str:
        return sqlparse.format(sql, reindent=True, keyword_case="upper")

    def _format_concrete_query_sequence(self, event):
        cache_key = id(event)
        has_benchmark = id(event) in self._benchmarks
        cached = self._rendered_variant_cache.get(cache_key)
        if cached is not None and not has_benchmark:
            return cached
        html = self._format_concrete_query_sequence_uncached(event)
        if not has_benchmark:
            self._rendered_variant_cache[cache_key] = html
        return html

    def _format_concrete_query_sequence_uncached(self, event: PatternEndEvent) -> str:
        originals = "\n\n".join(
            f"<b>-- Query {i} --</b>\n{self._highlight_literals(self._escape_html(record.sql))}"
            for i, record in enumerate(event.records)
        )

        info = self._benchmarks.get(id(event))
        rewritten_sql = info.get("rewritten_sql") if info else None

        if rewritten_sql:
            pretty_sql = self._format_sql(rewritten_sql)
            corrected_body = (
                f"<b>-- Corrected Query --</b>\n{self._highlight_question_marks(self._escape_html(pretty_sql))}"
            )
            corrected_html = f"<pre class='query-corrected-content'>{corrected_body}</pre>"

            benchmark_html = self._render_benchmark(info)
            if benchmark_html:
                corrected_html += benchmark_html
            else:
                corrected_html += (
                    "<div class='benchmark-info benchmark-missing'>"
                    "<span class='corrected-placeholder'>No benchmark data available.</span>"
                    "</div>"
                )
        else:
            corrected_html = (
                "<pre><span class='corrected-placeholder'>No automatic rewrite available for this pattern.</span></pre>"
            )

        return f"""
            <div class="query-pair">
                <div class="query-col query-original">
                    <pre>{originals}</pre>
                </div>
                <div class="query-col query-corrected">
                    {corrected_html}
                </div>
            </div>
            """

    def _render_benchmark(self, info: dict) -> str:
        original = info.get("original")
        rewritten = info.get("rewritten")
        if not original or not rewritten:
            return ""

        orig_ms = original["mean"] * 1000
        new_ms = rewritten["mean"] * 1000
        speedup = orig_ms / new_ms if new_ms > 0 else float("inf")

        accurate = info.get("accurate")
        badge = ""
        if accurate is not None:
            badge_class = "accurate" if accurate else "inaccurate"
            badge_text = "accurate: result set matches" if accurate else "inaccurate: result set mismatch"
            badge = f'<span class="benchmark-badge {badge_class}">{badge_text}</span>'

        return f"""
            <div class="benchmark-info">
                <span><b>{_format_down(speedup)}x faster</b>
                ({_format_down(orig_ms)} ms &rarr; {_format_down(new_ms)} ms)</span>
                {badge}
            </div>
            """
