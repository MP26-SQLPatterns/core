import difflib
import json
import logging
import math
import re
import webbrowser
from collections import defaultdict
from pathlib import Path

import sqlparse  # usefull for formatting the corrected query nicely

from core.inform.informer import Informer
from core.models import PatternEndEvent
from core.models import PatternEvent
from core.models import PatternType
from core.pattern_storage.pattern_storage import _LITERAL_RE
from core.pattern_storage.pattern_storage import PatternStorage
from core.pattern_storage.pattern_storage import StorageEntry

logger = logging.getLogger("informer")


# =========================================================
# Data Model (aggregation layer)
# =========================================================


class DashboardModel:
    def __init__(
        self,
        storage: PatternStorage,
        events: list[PatternEndEvent],
        benchmarks: dict[int, dict] | None = None,
    ):
        self.storage = storage
        self._events = events
        self._benchmarks = benchmarks or {}

        self.events_by_type = defaultdict(list)
        for e in events:
            self.events_by_type[e.type].append(e)

    # -----------------------------
    # High-level stats (from storage)
    # -----------------------------
    def stats(self):
        instance_counts = {}
        line_counts = {}

        for pattern_type, entries in self.storage._store.items():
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

    def benchmark_stats(self) -> tuple[dict, dict]:
        event_type_by_id = {id(e): t.name for t, events in self.events_by_type.items() for e in events}

        speedups = defaultdict(list)
        accuracy_counts = defaultdict(lambda: {"accurate": 0, "inaccurate": 0, "unknown": 0})

        for eid, info in self._benchmarks.items():
            pattern_type = event_type_by_id.get(eid)
            if pattern_type is None:
                continue

            original = info.get("original")
            rewritten = info.get("rewritten")
            accurate = info.get("accurate")
            if accurate is True and original and rewritten and rewritten["mean"] > 0:
                speedups[pattern_type].append(original["mean"] / rewritten["mean"])

            if accurate is True:
                accuracy_counts[pattern_type]["accurate"] += 1
            elif accurate is False:
                accuracy_counts[pattern_type]["inaccurate"] += 1
            else:
                accuracy_counts[pattern_type]["unknown"] += 1

        # geometric mean: speedups are ratios, so averaging must happen in log space
        avg_speedup = {t: math.exp(sum(math.log(s) for s in v) / len(v)) for t, v in speedups.items() if v}
        return avg_speedup, dict(accuracy_counts)

    # -----------------------------
    # Pattern Storage Entry access
    # -----------------------------
    def entries(self, pattern_type):
        return self.storage.get(pattern_type)

    def types(self):
        return self.storage._store.keys()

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


class Binning:
    """Reusable binning logic for charts."""

    @staticmethod
    def length_bin(v: int) -> str:
        if v <= 10:
            return "1-10"
        if v <= 50:
            return "11-50"
        if v <= 100:
            return "51-100"
        if v <= 200:
            return "101-200"
        return "200+"

    @staticmethod
    def duration_bin(v: float) -> str:
        if v <= 0:
            return "0"

        exp = int(math.log2(v))
        lower = 2**exp
        upper = (2 ** (exp + 1)) - 1
        return f"{lower}-{upper}"

    @staticmethod
    def sort_duration_bins(bins: dict) -> list[str]:
        def lower_bound(label: str) -> int:
            if label == "0":
                return 0
            return int(label.split("-")[0])

        all_bins = set()
        for t in bins:
            all_bins.update(bins[t].keys())

        return sorted(all_bins, key=lower_bound)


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
        self._events: list[PatternEndEvent] = []
        self._events_by_type: dict = defaultdict(list)
        self._benchmarks: dict[int, dict] = {}
        self._concrete_events_by_entry: dict[int, list] = defaultdict(list)
        self._rendered_variant_cache: dict[int, str] = {}

        # -----------------------------
        # Public API
        # -----------------------------

    def inform(
        self,
        events: list[PatternEvent],
        final: bool = False,
        benchmarks: dict[int, dict] | None = None,
    ):
        new = [e for e in events if isinstance(e, PatternEndEvent)]

        if benchmarks:
            self._benchmarks.update(benchmarks)

        if new:
            for e in new:
                entry = self.storage.record(e)
                self._events.append(e)
                self._events_by_type[e.type].append(e)
                self._concrete_events_by_entry[id(entry)].append(e)

        if not new and not benchmarks and not final:
            return

        self._write_dashboard()

        if final and self.auto_open and not self._opened:
            webbrowser.open(self.output_path.resolve().as_uri())
            self._opened = True

    # -----------------------------
    # Build pipeline
    # -----------------------------
    def _write_dashboard(self):
        model = DashboardModel(self.storage, self._events, self._benchmarks)
        html = self._render(model)
        self.output_path.write_text(html, encoding="utf-8")

    def _render(self, model: DashboardModel) -> str:
        stats = model.stats()
        dists = model.distributions()
        avg_speedup, accuracy_counts = model.benchmark_stats()

        return self._html_template(
            charts=self._render_charts(stats, dists, avg_speedup, accuracy_counts),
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
        concrete_events: list = None,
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
            <p><b>Occurrences:</b> {entry.pattern_occurences} &emsp; <b>Avg length:</b> {entry.average_pattern_length:.2f} &emsp; <b>Variants:</b> {len(concrete_events)}</p>
            <p><b>Representative queries:</b></p>
            <pre>{self._format_queries_placeholder(entry.representative)}</pre>
            {concrete_section}
        </div>
        """

    def _format_query_sequence(self, records: list) -> str:
        return "<br>".join(record.sql for record in records)

    def _variant_description(self, event: PatternEndEvent) -> str:
        """Find a short description of the variant. Currently based on the literals that were replaced by mask_sql()."""
        if not event.records:
            return "unknown variant"

        first_sql = event.records[0].sql.strip()
        first_sql = re.sub(r"\s+", " ", first_sql)
        escaped_sql = first_sql.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

        literal_match = None
        for m in _LITERAL_RE.finditer(escaped_sql):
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
        events_for_type = self._events_by_type.get(pattern_type, [])
        entry_cards = "".join(
            self._render_entry(
                e,
                idx + 1,
                pattern_type,
                self._concrete_events_by_entry.get(id(e), []),
            )
            for idx, e in enumerate(sorted_entries)
        )

        return f"""
        <details class="pattern-section">
            <summary class="pattern-summary">
                {pattern_type.name} ({sum(e.pattern_occurences for e in entries)} Patterns, {sum(e.total_number_of_queries for e in entries)} Queries in total)
            </summary>
            <section class="pattern-content">
                {entry_cards}
            </section>
        </details>
        """

    # -----------------------------
    # Query formatting
    # -----------------------------
    def _highlight_question_marks(self, sql: str) -> str:
        return sql.replace("?", "<span class='question-mark'>?</span>")

    def _format_queries_placeholder(self, repr: list[str]) -> str:
        queries = [q.strip() for q in repr if q.strip()]

        out = []
        for i, query in enumerate(queries):
            sql = self._highlight_question_marks(query)
            out.append(f"<b>-- Query {i} --</b>\n{sql}")

        return "\n\n".join(out)

    def _highlight_literals(self, sql: str) -> str:
        """Highlight exactly the substrings mask_sql() would replace; uses the same regex"""
        return _LITERAL_RE.sub(lambda m: f"<span class='question-mark'>{m.group(0)}</span>", sql)

    def _escape_html(self, s: str) -> str:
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
            f"<b>-- Query {i} --</b>\n{self._highlight_literals(record.sql)}" for i, record in enumerate(event.records)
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
                    "<span class='corrected-placeholder'>TODO: benchmark data not available</span>"
                    "</div>"
                )
        else:
            corrected_html = (
                "<pre><span class='corrected-placeholder'>TODO: place the corrected query here</span></pre>"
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
            badge_text = "accurate: result count matches" if accurate else "inaccurate: result count mismatch"
            badge = f'<span class="benchmark-badge {badge_class}">{badge_text}</span>'

        return f"""
            <div class="benchmark-info">
                <span><b>{speedup:.1f}x faster</b> ({orig_ms:.1f} ms &rarr; {new_ms:.1f} ms)</span>
                {badge}
            </div>
            """

    # -----------------------------
    # Charts
    # -----------------------------
    def _render_charts(self, stats: dict, dists: dict, avg_speedup: dict, accuracy_counts: dict) -> str:
        length_bins = defaultdict(lambda: defaultdict(int))
        duration_bins = defaultdict(lambda: defaultdict(int))

        for t, values in dists["lengths"].items():
            for v in values:
                length_bins[t][Binning.length_bin(v)] += 1

        for t, values in dists["durations"].items():
            for v in values:
                duration_bins[t][Binning.duration_bin(v)] += 1

        duration_labels = Binning.sort_duration_bins(duration_bins)

        instance_labels = list(stats["instance_counts"].keys())
        instance_values = list(stats["instance_counts"].values())
        line_values = list(stats["line_counts"].values())

        speedup_labels = list(avg_speedup.keys())
        speedup_values = list(avg_speedup.values())

        accuracy_labels = list(accuracy_counts.keys())
        accurate_values = [accuracy_counts[t]["accurate"] for t in accuracy_labels]
        inaccurate_values = [accuracy_counts[t]["inaccurate"] for t in accuracy_labels]
        unknown_values = [accuracy_counts[t]["unknown"] for t in accuracy_labels]

        def to_pct(values, totals):
            return [round(v / t * 100, 1) if t else 0 for v, t in zip(values, totals)]

        accuracy_totals = [sum(vals) for vals in zip(accurate_values, inaccurate_values, unknown_values)]
        accurate_pct = to_pct(accurate_values, accuracy_totals)
        inaccurate_pct = to_pct(inaccurate_values, accuracy_totals)
        unknown_pct = to_pct(unknown_values, accuracy_totals)

        return f"""
        <div class="chart-grid">

        <details open class="chart-wrapper">
            <summary>Pattern Instances</summary>
            <div class="chart-card">
                <canvas id="pieInstances"></canvas>
            </div>
        </details>

        <details open class="chart-wrapper">
            <summary>Lines Containing Antipatterns</summary>
            <div class="chart-card">
                <canvas id="pieLines"></canvas>
            </div>
        </details>

        <details open class="chart-wrapper">
            <summary>Pattern Length Distribution</summary>
            <div class="chart-card">
                <canvas id="barLengths"></canvas>
            </div>
        </details>

        <details open class="chart-wrapper">
            <summary>Duration Distribution</summary>
            <div class="chart-card">
                <canvas id="barDurations"></canvas>
            </div>
        </details>

        <details open class="chart-wrapper">
            <summary>Speedup</summary>
            <div class="chart-card">
                <canvas id="barSpeedup"></canvas>
            </div>
        </details>

        <details open class="chart-wrapper">
            <summary>Correction Accuracy</summary>
            <div class="chart-card">
                <canvas id="barAccuracy"></canvas>
            </div>
        </details>

        </div>

        <script>
        const instanceLabels = {json.dumps(instance_labels)};
        const instanceData = {json.dumps(instance_values)};
        const lineData = {json.dumps(line_values)};

        const lengthBins = {json.dumps(length_bins)};
        const durationBins = {json.dumps(duration_bins)};

        const LENGTH_LABELS = ["1-10","11-50","51-100","101-200","200+"];
        const DURATION_LABELS = {json.dumps(duration_labels)};

        const speedupLabels = {json.dumps(speedup_labels)};
        const speedupData = {json.dumps(speedup_values)};

        const accuracyLabels = {json.dumps(accuracy_labels)};
        const accurateData = {json.dumps(accurate_values)};
        const inaccurateData = {json.dumps(inaccurate_values)};
        const unknownData = {json.dumps(unknown_values)};
        const accuratePct = {json.dumps(accurate_pct)};
        const inaccuratePct = {json.dumps(inaccurate_pct)};
        const unknownPct = {json.dumps(unknown_pct)};

        const PATTERN_PALETTE = [
        '#b1063a','#e2681d', '#f9a61a'
        ];

        const PATTERN_COLORS = {{}};
        instanceLabels.forEach((label, i) => {{
            PATTERN_COLORS[label] = PATTERN_PALETTE[i % PATTERN_PALETTE.length];
        }});

        // -------------------------
        // PIE: Instances
        // -------------------------
        new Chart(document.getElementById('pieInstances'), {{
            type: 'pie',
            data: {{
                labels: instanceLabels,
                datasets: [{{
                    data: instanceData,
                    backgroundColor: instanceLabels.map(l => PATTERN_COLORS[l])
                }}]
            }},
            options: {{
                maintainAspectRatio: false,
                plugins: {{
                    title: {{ display: true, text: "Pattern Instances per Type" }}
                }}
            }}
        }});

        // -------------------------
        // PIE: Lines
        // -------------------------
        new Chart(document.getElementById('pieLines'), {{
            type: 'pie',
            data: {{
                labels: instanceLabels,
                datasets: [{{
                    data: lineData,
                    backgroundColor: instanceLabels.map(l => PATTERN_COLORS[l])
                }}]
            }},
            options: {{
                maintainAspectRatio: false,
                plugins: {{
                    title: {{ display: true, text: "Lines Containing Antipatterns" }}
                }}
            }}
        }});

        // -------------------------
        // BAR: Lengths
        // -------------------------
        new Chart(document.getElementById('barLengths'), {{
            type: 'bar',
            data: {{
                labels: LENGTH_LABELS,
                datasets: Object.keys(lengthBins).map(type => ({{
                    label: type,
                    data: LENGTH_LABELS.map(b => lengthBins[type][b] || 0),
                    backgroundColor: PATTERN_COLORS[type]
                }}))
            }},
            options: {{
                maintainAspectRatio: false,
                plugins: {{
                    title: {{ display: true, text: "Pattern Length Distribution" }}
                }},
                scales: {{
                    x: {{ title: {{ display: true, text: "Pattern Length (records)" }} }},
                    y: {{
                        title: {{ display: true, text: "Count" }},
                        beginAtZero: true,
                        ticks: {{ stepSize: 1 }}
                    }}
                }}
            }}
        }});

        // -------------------------
        // BAR: Duration
        // -------------------------
        new Chart(document.getElementById('barDurations'), {{
            type: 'bar',
            data: {{
                labels: DURATION_LABELS,
                datasets: Object.keys(durationBins).map(type => ({{
                    label: type,
                    data: DURATION_LABELS.map(b => durationBins[type][b] || 0),
                    backgroundColor: PATTERN_COLORS[type]
                }}))
            }},
            options: {{
                maintainAspectRatio: false,
                plugins: {{
                    title: {{ display: true, text: "Duration Distribution (Exponential Buckets)" }}
                }},
                scales: {{
                    x: {{ title: {{ display: true, text: "Duration (log-scale buckets)" }} }},
                    y: {{
                        title: {{ display: true, text: "Count" }},
                        beginAtZero: true,
                        ticks: {{ stepSize: 1 }}
                    }}
                }}
            }}
        }});

        // -------------------------
        // BAR: Average Speedup
        // -------------------------
        new Chart(document.getElementById('barSpeedup'), {{
            type: 'bar',
            data: {{
                labels: speedupLabels,
                datasets: [{{
                    data: speedupData,
                    backgroundColor: speedupLabels.map(l => PATTERN_COLORS[l])
                }}]
            }},
            options: {{
            maintainAspectRatio: false,
            plugins: {{
                legend: {{ display: false }},
                title: {{ display: true, text: "Average Rewrite Speedup by Pattern Type (geometric mean)" }},
                annotation: {{
                    annotations: [{{
                        type: 'line',
                        scaleID: 'y',
                        value: 1,
                        borderColor: 'black',
                        borderWidth: 2,
                        borderDash: [6, 6],
                        label: {{ enabled: true, content: 'Speedup = 1', position: 'end' }}
                    }}],
                    drawTime: 'afterDraw'
                }}
            }},
            scales: {{
                y: {{
                    type: 'logarithmic',
                    // one decade below the smallest value so sub-1x bars stay visible
                    min: Math.pow(10, Math.floor(Math.log10(Math.min(...speedupData, 1)))),
                    // keep only the 1-2-5 series so every gridline has a label
                    afterBuildTicks: axis => {{
                        axis.ticks = axis.ticks.filter(t => {{
                            const mantissa = t.value / Math.pow(10, Math.floor(Math.log10(t.value)));
                            return [1, 2, 5].some(m => Math.abs(mantissa - m) < 1e-9);
                        }});
                    }},
                    ticks: {{ callback: value => value.toLocaleString() }},
                    title: {{ display: true, text: "Speedup (x, log scale)" }}
                }}
            }}
        }}
        }});

        // -------------------------
        // BAR: Accuracy (stacked, normalized)
        // -------------------------
        new Chart(document.getElementById('barAccuracy'), {{
            type: 'bar',
            data: {{
                labels: accuracyLabels,
                datasets: [
                    {{ label: 'Accurate', data: accuratePct, backgroundColor: '#4caf50' }},
                    {{ label: 'Inaccurate', data: inaccuratePct, backgroundColor: '#e57373' }},
                    {{ label: 'No rewrite / unknown', data: unknownPct, backgroundColor: '#bdbdbd' }}
                ]
            }},
            options: {{
                maintainAspectRatio: false,
                plugins: {{
                    title: {{ display: true, text: "Rewrite Result-Count Accuracy by Pattern Type (%)" }},
                    tooltip: {{
                        callbacks: {{
                            label: function(ctx) {{
                                const idx = ctx.dataIndex;
                                const raw = ctx.dataset.label === 'Accurate' ? accurateData[idx]
                                        : ctx.dataset.label === 'Inaccurate' ? inaccurateData[idx]
                                        : unknownData[idx];
                                return `${{ctx.dataset.label}}: ${{ctx.parsed.y}}% (n=${{raw}})`;
                            }}
                        }}
                    }}
                }},
                scales: {{
                    x: {{ stacked: true }},
                    y: {{ stacked: true, beginAtZero: true, max: 100, title: {{ display: true, text: "% of Patterns" }} }}
                }}
            }}
        }});
        </script>
        """

    # -----------------------------
    # HTML Shell
    # -----------------------------
    def _html_template(self, charts: str, sections: str) -> str:
        return f"""
        <html>
        <head>
            <title>Antipattern Dashboard</title>
            <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
            <script src="https://cdn.jsdelivr.net/npm/chartjs-plugin-annotation@3"></script>
            <style>
                body {{
                    font-family: Arial;
                    background: #f5f5f5;
                    margin: 20px;
                }}
                .card {{
                    background: white;
                    padding: 12px;
                    margin-bottom: 12px;
                    border-radius: 8px;
                }}
                .chart-grid {{
                    display: grid;
                    grid-template-columns: repeat(3, minmax(420px, 1fr));
                    gap: 16px;
                    align-items: stretch;
                }}

                .chart-card {{
                    height: 320px;
                    min-width: 420px;
                }}
                canvas {{
                    width: 100% !important;
                    height: 100% !important;
                }}
                pre {{
                    background: #eee;
                    padding: 10px;

                    white-space: pre-wrap;      /* allows line wrapping */
                    word-break: break-word;     /* breaks long tokens safely */
                    overflow-wrap: anywhere;     /* modern fallback */
                }}
                .pattern-section {{
                    margin-bottom: 16px;
                    border: 1px solid #ddd;
                    border-radius: 8px;
                    background: white;
                }}
                .pattern-summary {{
                    cursor: pointer;
                    font-weight: 600;
                    padding: 10px 12px;
                    background: #f5f5f5;
                    border-radius: 8px;
                    user-select: none;
                }}
                .pattern-section[open] .pattern-summary {{
                    border-bottom: 1px solid #ddd;
                }}
                .pattern-content {{
                    padding: 12px;
                }}
                .pattern-description {{
                    margin-top: 0;
                    margin-bottom: 12px;
                    color: #444;
                }}
                span.question-mark {{
                    background: #ffea75;
                    color: #000;
                    padding: 0 2px;
                    border-radius: 3px;
                }}
                .query-pair {{display: flex; gap: 12px; margin-bottom: 8px; }}
                .query-col {{ flex: 1; min-width: 0; }}
                .query-corrected {{ border-left: 2px dashed #ccc; padding-left: 12px}}
                .corrected-placeholder {{ font-style: italic; }}
                .missing-note {{ color: #b35c00; font-size: 0.9em; }}
                .benchmark-info {{
                    margin-top: 8px;
                    font-size: 0.85em;
                    color: #333;
                }}
                .benchmark-badge {{
                    display: inline-block;
                    margin-left: 8px;
                    padding: 2px 6px;
                    border-radius: 4px;
                    font-weight: 600;
                }}
                .benchmark-badge.accurate {{ background: #c8f7c5; color: #1a5c1a; }}
                .benchmark-badge.inaccurate {{ background: #f7c5c5; color: #7a1a1a; }}
                .benchmark-missing {{ font-style: italic; color: #888; }}
        </style>
        </head>
        <body>
            <h1>Antipattern Dashboard</h1>
            {charts}
            <h2>Detailed Antipattern Occurences</h2>
            {sections}
        </body>
        </html>
        """
