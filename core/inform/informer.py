import logging
import webbrowser
from pathlib import Path
import difflib
from collections import defaultdict, Counter
from abc import ABC, abstractmethod
from core.models import PatternEndEvent, PatternEvent
import math

logger = logging.getLogger("informer")


class Informer(ABC):
    @abstractmethod
    def inform(self, event: PatternEvent):
        raise NotImplementedError


class StdOutInformer(Informer):
    def inform(self, events: list[PatternEvent]):
        for event in events:
            if isinstance(event, PatternEndEvent):
                logger.debug(
                    f"PATTERN DETECTED: {event.type.name} with {len(event.records)} queries"
                    f" starting from {event.records[-1].idx}"
                )


class DashboardModel:
    def __init__(self, events):
        self.by_type = defaultdict(list)
        for e in events:
            self.by_type[e.type].append(e)

    def get_types(self):
        return self.by_type.keys()

    def get_bursts(self, pattern_type):
        return self.by_type[pattern_type]

    def summary_stats(self):
        instance_counts = Counter()
        line_counts = Counter()
        lengths_by_type = defaultdict(list)
        durations_by_type = defaultdict(list)

        for t, events in self.by_type.items():
            instance_counts[t.name] = len(events)
            line_counts[t.name] = sum(len(e.records) for e in events)

            for e in events:
                lengths_by_type[t.name].append(len(e.records))
                durations_by_type[t.name].append(
                    e.records[-1].timestamp - e.records[0].timestamp
                )

        return {
            "instance_counts": instance_counts,
            "line_counts": line_counts,
            "lengths_by_type": lengths_by_type,
            "durations_by_type": durations_by_type,
        }


class DashboardInformer(Informer):
    def __init__(self, output_path: str = "dashboard.html"):
        self.output_path = Path(output_path)
        self._opened = False
        self._all_events = []

    def inform(self, events: list[PatternEvent], final: bool = False):
        new_events = [e for e in events if isinstance(e, PatternEndEvent)]
        if not new_events:
            return

        self._all_events.extend(new_events)

        html = self._build_html(self._all_events)
        self.output_path.write_text(html, encoding="utf-8")

        if final and not self._opened:
            webbrowser.open(self.output_path.resolve().as_uri())
            self._opened = True

    def _group_events(self, events):
        grouped = defaultdict(list)
        for e in events:
            grouped[e.type].append(e)
        return grouped

    def _enrich_event(self, event):
        start = event.records[0].timestamp
        end = event.records[-1].timestamp

        return {
            "type": event.type.name,
            "size": len(event.records),
            "start_idx": event.records[0].idx,
            "start_time": start,
            "end_time": end,
            "duration": end - start,
            "records": event.records,
        }

    def _diff_sql(self, a: str, b: str) -> str:
        diff = difflib.ndiff(a.split(), b.split())

        html = []
        for token in diff:
            # added tokens
            if token.startswith("+ "):
                html.append(f'<span style="background:#c8f7c5"> {token[2:]} </span>')
            # removed tokens
            # elif token.startswith("- "):
            #    html.append(f'<span style="background:#f7c5c5"> {token[2:]} </span>')
            elif token.startswith("  "):
                html.append(token[2:])
        return " ".join(html)

    def _format_queries(self, event: PatternEndEvent) -> str:
        return "\n\n".join(
            f"-- Query {i}\n{r.sql}" for i, r in enumerate(event.records)
        )

    def _format_queries_diff(self, event: PatternEndEvent) -> str:
        records = event.records
        out = []

        for i in range(len(records)):
            sql = records[i].sql

            if i > 0:
                prev = records[i - 1].sql
                sql = self._diff_sql(prev, sql)

            out.append(f"-- Query {i}\n{sql}")

        return "\n\n".join(out)

    def _render_burst(self, e):
        start = e.records[0].timestamp
        end = e.records[-1].timestamp
        duration = end - start

        return f"""
            <div class="card">
                <p><b>Size:</b> {len(e.records)} log records</p>
                <p><b>Duration:</b> {duration} logical timesteps </p>
                <p><b>Start idx:</b> {e.records[0].idx}</p>

                <details>
                    <summary>Queries</summary>
                    <pre>{self._format_queries_diff(e)}</pre>
                </details>
            </div>
        """

    def _render_pattern_section(self, pattern_type, bursts):
        cards = []

        for b in bursts:
            cards.append(self._render_burst(b))

        return f"""
            <section>
                <h2>{pattern_type.name} ({len(bursts)} bursts)</h2>
                {''.join(cards)}
            </section>
        """

    def _render_charts(self, stats):
        import json
        from collections import defaultdict

        # -------------------------
        # Helpers: histogram bins
        # -------------------------
        def length_bin(v):
            if v <= 10:
                return "1-10"
            elif v <= 50:
                return "11-50"
            elif v <= 100:
                return "51-100"
            elif v <= 200:
                return "101-200"
            else:
                return "200+"

        # -------------------------
        # Pie charts
        # -------------------------
        instance_labels = list(stats["instance_counts"].keys())
        instance_values = list(stats["instance_counts"].values())

        line_values = list(stats["line_counts"].values())

        # -------------------------
        # Histogram: lengths grouped by type
        # -------------------------
        length_bins_by_type = defaultdict(lambda: defaultdict(int))

        for t, values in stats["lengths_by_type"].items():
            for v in values:
                length_bins_by_type[t][length_bin(v)] += 1

        # -------------------------
        # graph duration based on histogram
        # -------------------------
        def duration_bin(v):
            if v < 0:
                return "0"

            if v <= 1:
                return "0-1"

            # find highest power of 2 <= v
            exp = int(math.log2(v))
            lower = 2**exp
            upper = (2 ** (exp + 1)) - 1

            # if lower >= 1000000:
            #    return "1000000+"

            return f"{lower}-{upper}"

        # fill bins
        duration_bins_by_type = defaultdict(lambda: defaultdict(int))

        for t, values in stats["durations_by_type"].items():
            for v in values:
                duration_bins_by_type[t][duration_bin(v)] += 1

        # compute labels
        all_bins = set()
        for t in duration_bins_by_type:
            all_bins.update(duration_bins_by_type[t].keys())

        bin_labels = sorted(
            all_bins, key=lambda x: int(x.split("-")[0].replace("+", ""))
        )

        return f"""
        <div class="chart-grid">

            <div class="chart-card">
                <canvas id="pieInstances"></canvas>
            </div>

            <div class="chart-card">
                <canvas id="pieLines"></canvas>
            </div>

            <div class="chart-card">
                <canvas id="barLengths"></canvas>
            </div>

            <div class="chart-card">
                <canvas id="barDurations"></canvas>
            </div>

        </div>

        <script>
            const instanceLabels = {json.dumps(instance_labels)};
            const instanceData = {json.dumps(instance_values)};
            const lineData = {json.dumps(line_values)};

            const lengthBinsByType = {json.dumps(length_bins_by_type)};
            const durationBinsByType = {json.dumps(duration_bins_by_type)};

            const BIN_LABELS_LENGTH = ["1-10", "11-50", "51-100", "101-200", "200+"];
            const BIN_LABELS_DURATION = {json.dumps(bin_labels)}

            // -------------------------
            // Pie: instances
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
            // Pie: lines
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
            // Bar: pattern lengths (grouped histogram)
            // -------------------------
            new Chart(document.getElementById('barLengths'), {{
                type: 'bar',
                data: {{
                    labels: BIN_LABELS_LENGTH,
                    datasets: Object.keys(lengthBinsByType).map(type => ({{
                        label: type,
                        data: BIN_LABELS_LENGTH.map(b => lengthBinsByType[type][b] || 0)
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
                                text: "Pattern Length"
                            }}
                        }},
                        y: {{
                            title: {{
                                display: true,
                                text: "Count"
                            }},
                            beginAtZero: true,
                            ticks: {{
                                stepSize: 1,
                                callback: function(value) {{
                                        return Number.isInteger(value) ? value : null;
                                }}
                            }}
                        }}
                    }}
                }}
            }});

            // -------------------------
            // Ldurations
            // -------------------------
            new Chart(document.getElementById('barDurations'), {{
                type: 'bar',
                data: {{
                    labels: BIN_LABELS_DURATION,
                    datasets: Object.keys(durationBinsByType).map(type => ({{
                        label: type,
                        data: BIN_LABELS_DURATION.map(b => durationBinsByType[type][b] || 0),
                    }}))
                }},
                options: {{
                    maintainAspectRatio: false,
                    plugins: {{
                        title: {{
                            display: true,
                            text: "Duration Distribution"
                        }}
                    }},
                    scales: {{
                        x: {{
                            title: {{
                                display: true,
                                text: "Duration (logical time)"
                            }},
                            beginAtZero: true,
                        }},
                        y: {{
                            title: {{
                                display: true,
                                text: "Count"
                            }},
                            beginAtZero: true,
                            ticks: {{
                                stepSize: 1,
                                callback: function(value) {{
                                        return Number.isInteger(value) ? value : null;
                                }}
                            }}
                        }}
                    }}
                }}
            }});

        </script>
        """

    def _build_html(self, events):
        model = DashboardModel(events)
        stats = model.summary_stats()
        charts_html = self._render_charts(stats)

        sections = []

        for pattern_type in model.get_types():
            bursts = model.get_bursts(pattern_type)

            sections.append(self._render_pattern_section(pattern_type, bursts))

        return f"""
        <html>
        <head>
            <title>Antipattern Dashboard</title>
            <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
            <style> 
                body {{
                    font-family: Arial, sans-serif; 
                    background: #f5f5f5;
                    margin: 20px;
                }} 
                .card {{
                    background: white;
                    padding: 15px;
                    margin-bottom: 15px;
                    border-radius: 8px;
                    box-shadow: 0 2px 5px rgba(0,0,0,0.1);
                }}
                h1 {{
                      margin-bottom: 20px;
                }} 
                pre {{
                    background: #eee;
                    padding: 10px;
                    overflow-x: auto; 
                }}
                .chart-grid {{
                    display: grid;
                    grid-template-columns: repeat(2, minmax(300px, 1fr));
                    gap: 15px;
                    align-items: start;
                    margin-bottom: 20px;
                }}
                .chart-card {{
                    background: white;
                    padding: 10px;
                    border-radius: 8px;
                    box-shadow: 0 2px 5px rgba(0,0,0,0.1);

                    /* prevents full-page stretching */
                    height: 280px;
                }}
                canvas {{
                    width: 100% !important;
                    height: 100% !important;
                }}
            </style></head>
        <body>
            <h1>Antipattern Dashboard</h1>
            {charts_html}
            {''.join(sections)}
        </body>
        </html>
        """
