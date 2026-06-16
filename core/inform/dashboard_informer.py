import logging
import webbrowser
import json
import math
import difflib
from pathlib import Path
from abc import ABC, abstractmethod
from collections import defaultdict, Counter
from core.models import PatternEndEvent, PatternEvent
from core.inform.informer import Informer

logger = logging.getLogger("informer")


# =========================================================
# Data Model (aggregation layer)                            # TODO: can be replaced in the future once we have the pattern storage implemented
# =========================================================


class DashboardModel:
    """
    Aggregates PatternEndEvents for dashboard rendering.
    """

    def __init__(self, events: list[PatternEvent]):
        self.events_by_type = defaultdict(list)
        for e in events:
            self.events_by_type[e.type].append(e)

    def types(self):
        return self.events_by_type.keys()

    def bursts(self, pattern_type):
        return self.events_by_type[pattern_type]

    def stats(self):
        instance_counts = Counter()
        line_counts = Counter()
        lengths = defaultdict(list)
        durations = defaultdict(list)

        for t, events in self.events_by_type.items():
            name = t.name

            instance_counts[name] = len(events)
            line_counts[name] = sum(len(e.records) for e in events)

            for e in events:
                if not e.records:
                    continue

                lengths[name].append(len(e.records))
                durations[name].append(e.records[-1].timestamp - e.records[0].timestamp)

        return {
            "instance_counts": instance_counts,
            "line_counts": line_counts,
            "lengths": lengths,
            "durations": durations,
        }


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

    def __init__(self, output_path: str = "dashboard.html", auto_open: bool = True):
        self.output_path = Path(output_path)
        self.auto_open = auto_open
        self._opened = False
        self._events: list[PatternEndEvent] = []

    # -----------------------------
    # Public API
    # -----------------------------
    def inform(self, events: list[PatternEvent], final: bool = False):
        new = [e for e in events if isinstance(e, PatternEndEvent)]
        if not new:
            return

        self._events.extend(new)
        self._write_dashboard()

        if final and self.auto_open and not self._opened:
            webbrowser.open(self.output_path.resolve().as_uri())
            self._opened = True

    # -----------------------------
    # Build pipeline
    # -----------------------------
    def _write_dashboard(self):
        model = DashboardModel(self._events)
        html = self._render(model)
        self.output_path.write_text(html, encoding="utf-8")

    def _render(self, model: DashboardModel) -> str:
        stats = model.stats()

        return self._html_template(
            charts=self._render_charts(stats),
            sections=self._render_sections(model),
        )

    # -----------------------------
    # Sections
    # -----------------------------
    def _render_sections(self, model: DashboardModel) -> str:
        return "".join(
            self._render_pattern_section(t, model.bursts(t)) for t in model.types()
        )

    def _render_pattern_section(self, pattern_type, bursts) -> str:
        cards = "".join(self._render_burst(b) for b in bursts)

        # description texts, specific to the pattern type
        description = "No description available for this pattern type."
        if pattern_type.name == "LoopToJoin":
            description = "This pattern indicates that a loop of queries is being executed, which could potentially be optimized into a single JOIN query. Each occurrence represents a sequence of similar queries that share a common structure but differ in specific values (e.g., different parameters)."
        elif pattern_type.name == "NotMergingProjectionPredicates":
            description = "This pattern indicates that there are multiple queries that could potentially be merged into a single query with combined projection and predicate logic. Each occurrence represents a set of queries that access the same tables and could be optimized by merging their logic together."
        elif pattern_type.name == "NotMergingSelectionPredicates":
            description = "This pattern indicates that there are multiple queries that could potentially be merged into a single query with combined selection predicates. Each occurrence represents a set of queries that access the same tables and could be optimized by merging their selection logic together."
        else:
            description = "No description available for this pattern type."
        return f"""
        <details class="pattern-section" open>
            <summary class="pattern-summary">
                {pattern_type.name} ({len(bursts)})
            </summary>

            <section class="pattern-content">
                <p class="pattern-description">{description}</p>
                {cards}
            </section>
        </details>
        """

    def _render_burst(self, e: PatternEndEvent) -> str:
        if not e.records:
            return ""

        start = e.records[0].timestamp
        end = e.records[-1].timestamp

        return f"""
        <div class="card">
            <p><b>Size:</b> {len(e.records)}</p>
            <p><b>Duration:</b> {end - start}</p>
            <p><b>Start idx:</b> {e.records[0].idx}</p>

            <details>
                <summary>Queries</summary>
                <pre>{self._format_queries_diff(e)}</pre>
            </details>
        </div>
        """

    # -----------------------------
    # Query formatting
    # -----------------------------
    def _format_queries_diff(self, event: PatternEndEvent) -> str:
        out = []
        for i, r in enumerate(event.records):
            sql = r.sql
            if i > 0:
                sql = SQLDiffFormatter.diff(event.records[i - 1].sql, sql)

            out.append(f"-- Query {i}\n{sql}")

        return "\n\n".join(out)

    # -----------------------------
    # Charts
    # -----------------------------
    def _render_charts(self, stats: dict) -> str:
        length_bins = defaultdict(lambda: defaultdict(int))
        duration_bins = defaultdict(lambda: defaultdict(int))

        for t, values in stats["lengths"].items():
            for v in values:
                length_bins[t][Binning.length_bin(v)] += 1

        for t, values in stats["durations"].items():
            for v in values:
                duration_bins[t][Binning.duration_bin(v)] += 1

        duration_labels = Binning.sort_duration_bins(duration_bins)

        instance_labels = list(stats["instance_counts"].keys())
        instance_values = list(stats["instance_counts"].values())
        line_values = list(stats["line_counts"].values())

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

        </div>

        <script>
        const instanceLabels = {json.dumps(instance_labels)};
        const instanceData = {json.dumps(instance_values)};
        const lineData = {json.dumps(line_values)};

        const lengthBins = {json.dumps(length_bins)};
        const durationBins = {json.dumps(duration_bins)};

        const LENGTH_LABELS = ["1-10","11-50","51-100","101-200","200+"];
        const DURATION_LABELS = {json.dumps(duration_labels)};

        // -------------------------
        // PIE: Instances
        // -------------------------
        new Chart(document.getElementById('pieInstances'), {{
            type: 'pie',
            data: {{
                labels: instanceLabels,
                datasets: [{{ data: instanceData }}]
            }},
            options: {{
                maintainAspectRatio: false,
                plugins: {{
                    title: {{
                        display: true,
                        text: "Pattern Instances per Type"
                    }}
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
                datasets: [{{ data: lineData }}]
            }},
            options: {{
                maintainAspectRatio: false,
                plugins: {{
                    title: {{
                        display: true,
                        text: "Lines Containing Antipatterns"
                    }}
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
                    data: LENGTH_LABELS.map(b => lengthBins[type][b] || 0)
                }}))
            }},
            options: {{
                maintainAspectRatio: false,
                plugins: {{
                    title: {{
                        display: true,
                        text: "Pattern Length Distribution"
                    }}
                }},
                scales: {{
                    x: {{
                        title: {{
                            display: true,
                            text: "Pattern Length (records)"
                        }}
                    }},
                    y: {{
                        title: {{
                            display: true,
                            text: "Count"
                        }},
                        beginAtZero: true,
                        ticks: {{
                            stepSize: 1
                        }}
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
                    data: DURATION_LABELS.map(b => durationBins[type][b] || 0)
                }}))
            }},
            options: {{
                maintainAspectRatio: false,
                plugins: {{
                    title: {{
                        display: true,
                        text: "Duration Distribution (Exponential Buckets)"
                    }}
                }},
                scales: {{
                    x: {{
                        title: {{
                            display: true,
                            text: "Duration (log-scale buckets)"
                        }},
                    }},
                    y: {{
                        title: {{
                            display: true,
                            text: "Count"
                        }},
                        beginAtZero: true,
                        ticks: {{
                            stepSize: 1
                        }}
                    }}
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
                    grid-template-columns: repeat(2, minmax(420px, 1fr));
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
        </style>
        </head>
        <body>
            <h1>Antipattern Dashboard</h1>
            <p>We tested your log records for antipatterns (specifically, LoopToJoin, NotMergingProjectionPredicates, NotMergingSelectionPredicates):</p>
            <p>For each antipattern, we show statistics about how many times it was detected, how many log records were involved, and distributions of their lengths and durations. You can also expand each antipattern type to see detailed information about each occurrence, including the queries involved and how they evolved. The differences between two consecutive queries are highlighted.</p>
            <h2>Statistics</h2>
            {charts}
            <h2>Detailed Antipattern Occurences</h2>
            {sections}
        </body>
        </html>
        """
