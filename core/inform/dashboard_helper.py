"""HTML/CSS/JS rendering helpers for the dashboard.

These are the presentation-heavy, pure functions used by ``DashboardInformer``:
they turn already-aggregated data into HTML fragments and the page shell, with
no dependency on informer state.
"""

import json
import math
from collections import defaultdict
from decimal import ROUND_FLOOR
from decimal import Decimal

TWO_DECIMAL_PLACES = Decimal("0.01")


def _round_down(value: float) -> float:
    if not math.isfinite(value):
        return value
    return float(Decimal(str(value)).quantize(TWO_DECIMAL_PLACES, rounding=ROUND_FLOOR))


def _format_down(value: float) -> str:
    return f"{_round_down(value):.2f}"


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


def render_summary_tiles(stats: dict, overall_speedup: float | None, accuracy_counts: dict) -> str:
    total_instances = sum(stats["instance_counts"].values())
    total_queries = sum(stats["line_counts"].values())

    speedup_txt = "&ndash;"
    if overall_speedup is not None:
        speedup_txt = f"{_format_down(overall_speedup)}&times;"

    accurate = sum(c["accurate"] for c in accuracy_counts.values())
    checked = accurate + sum(c["inaccurate"] for c in accuracy_counts.values())
    accuracy_txt = f"{_format_down(accurate / checked * 100)}%" if checked else "&ndash;"

    tiles = [
        ("Pattern instances", str(total_instances)),
        ("Queries in patterns", str(total_queries)),
        ("Avg. rewrite speedup", speedup_txt),
        ("Accurate rewrites", accuracy_txt),
    ]
    tile_html = "".join(
        f"""
        <div class="stat">
            <div class="stat-label">{label}</div>
            <div class="stat-value">{value}</div>
        </div>
        """
        for label, value in tiles
    )
    return f'<div class="stat-strip">{tile_html}</div>'


def render_charts(stats: dict, dists: dict, avg_speedup: dict, accuracy_counts: dict) -> str:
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
    speedup_values = [_round_down(value) for value in avg_speedup.values()]

    accuracy_labels = list(accuracy_counts.keys())
    accurate_values = [accuracy_counts[t]["accurate"] for t in accuracy_labels]
    inaccurate_values = [accuracy_counts[t]["inaccurate"] for t in accuracy_labels]
    unknown_values = [accuracy_counts[t]["unknown"] for t in accuracy_labels]

    def to_pct(_values, _totals):
        return [_round_down(v / t * 100) if t else 0 for v, t in zip(_values, _totals, strict=False)]

    accuracy_totals = [sum(vals) for vals in zip(accurate_values, inaccurate_values, unknown_values, strict=False)]
    accurate_pct = to_pct(accurate_values, accuracy_totals)
    inaccurate_pct = to_pct(inaccurate_values, accuracy_totals)
    unknown_pct = to_pct(unknown_values, accuracy_totals)

    return f"""
    <div class="chart-grid">

    <details open class="chart-wrapper">
        <summary>Pattern instances per type</summary>
        <div class="chart-card">
            <canvas id="pieInstances"></canvas>
        </div>
    </details>

    <details open class="chart-wrapper">
        <summary>Lines containing antipatterns</summary>
        <div class="chart-card">
            <canvas id="pieLines"></canvas>
        </div>
    </details>

    <details open class="chart-wrapper">
        <summary>Pattern length distribution</summary>
        <div class="chart-card">
            <canvas id="barLengths"></canvas>
        </div>
    </details>

    <details open class="chart-wrapper">
        <summary>Duration distribution</summary>
        <div class="chart-card">
            <canvas id="barDurations"></canvas>
        </div>
    </details>

    <details open class="chart-wrapper">
        <summary>Average rewrite speedup (geometric mean)</summary>
        <div class="chart-card">
            <canvas id="barSpeedup"></canvas>
        </div>
    </details>

    <details open class="chart-wrapper">
        <summary>Rewrite accuracy</summary>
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
    // Shared chart styling
    // -------------------------
    const SURFACE = '#ffffff';
    const INK_MUTED = '#8a857f';
    Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
    Chart.defaults.font.size = 12;
    Chart.defaults.color = '#5c5854';
    Chart.defaults.maintainAspectRatio = false;
    Chart.defaults.plugins.legend.labels.usePointStyle = true;
    Chart.defaults.plugins.legend.labels.boxWidth = 8;
    Chart.defaults.plugins.legend.labels.boxHeight = 8;
    Chart.defaults.plugins.legend.labels.padding = 14;
    Chart.defaults.plugins.tooltip.backgroundColor = '#26231f';
    Chart.defaults.plugins.tooltip.padding = 10;
    Chart.defaults.plugins.tooltip.cornerRadius = 6;

    const GRID_Y = {{ color: '#eceae6' }};
    const NO_GRID = {{ display: false }};
    const axisTitle = text => ({{ display: true, text, color: INK_MUTED }});

    // -------------------------
    // PIE: Instances
    // -------------------------
    new Chart(document.getElementById('pieInstances'), {{
        type: 'pie',
        data: {{
            labels: instanceLabels,
            datasets: [{{
                data: instanceData,
                backgroundColor: instanceLabels.map(l => PATTERN_COLORS[l]),
                borderColor: SURFACE,
                borderWidth: 2
            }}]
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
                backgroundColor: instanceLabels.map(l => PATTERN_COLORS[l]),
                borderColor: SURFACE,
                borderWidth: 2
            }}]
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
                backgroundColor: PATTERN_COLORS[type],
                borderRadius: 3,
                maxBarThickness: 32
            }}))
        }},
        options: {{
            scales: {{
                x: {{ grid: NO_GRID, title: axisTitle("Pattern length (records)") }},
                y: {{
                    grid: GRID_Y,
                    title: axisTitle("Count"),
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
                backgroundColor: PATTERN_COLORS[type],
                borderRadius: 3,
                maxBarThickness: 32
            }}))
        }},
        options: {{
            scales: {{
                x: {{ grid: NO_GRID, title: axisTitle("Duration (log-scale buckets)") }},
                y: {{
                    grid: GRID_Y,
                    title: axisTitle("Count"),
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
                backgroundColor: speedupLabels.map(l => PATTERN_COLORS[l]),
                borderRadius: 3,
                maxBarThickness: 48
            }}]
        }},
        options: {{
            plugins: {{
                legend: {{ display: false }},
                annotation: {{
                    annotations: [{{
                        type: 'line',
                        scaleID: 'y',
                        value: 1,
                        borderColor: '#1f1d1b',
                        borderWidth: 2,
                        borderDash: [6, 6],
                        label: {{ enabled: true, content: 'Speedup = 1', position: 'end' }}
                    }}],
                    drawTime: 'afterDraw'
                }}
            }},
            scales: {{
                x: {{ grid: NO_GRID }},
                y: {{
                    type: 'logarithmic',
                    grid: GRID_Y,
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
                    title: axisTitle("Speedup (x, log scale)")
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
                {{ label: 'Accurate', data: accuratePct, backgroundColor: '#3f8f4a' }},
                {{ label: 'Inaccurate', data: inaccuratePct, backgroundColor: '#c65a52' }},
                {{ label: 'No rewrite / unknown', data: unknownPct, backgroundColor: '#c9c5bf' }}
            ].map(d => ({{ ...d, borderColor: SURFACE, borderWidth: 1 }}))
        }},
        options: {{
            plugins: {{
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
                x: {{ stacked: true, grid: NO_GRID }},
                y: {{ stacked: true, grid: GRID_Y, beginAtZero: true, max: 100, title: axisTitle("% of patterns") }}
            }}
        }}
    }});
    </script>
    """


def html_template(summary: str, charts: str, sections: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Antipattern Dashboard</title>
    <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
    <script src="https://cdn.jsdelivr.net/npm/chartjs-plugin-annotation@3"></script>
    <style>
        :root {{
            --bg: #f4f3f1;
            --surface: #ffffff;
            --surface-2: #f7f6f4;
            --border: #e4e2de;
            --ink: #1f1d1b;
            --ink-2: #5c5854;
            --ink-3: #8a857f;
            --accent: #b1063a;
            --radius: 10px;
            --shadow: 0 1px 2px rgba(30, 25, 20, 0.05);
        }}
        * {{ box-sizing: border-box; }}
        body {{
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI",
                Roboto, "Helvetica Neue", Arial, sans-serif;
            background: var(--bg);
            color: var(--ink);
            margin: 0;
            padding: 28px 32px 56px;
            font-size: 15px;
            line-height: 1.55;
            -webkit-font-smoothing: antialiased;
        }}
        h1 {{
            font-size: 26px;
            font-weight: 700;
            letter-spacing: -0.01em;
            margin: 0 0 20px;
        }}
        h1::after {{
            content: '';
            display: block;
            width: 48px;
            height: 3px;
            background: var(--accent);
            border-radius: 2px;
            margin-top: 10px;
        }}
        h2 {{
            font-size: 19px;
            font-weight: 650;
            margin: 40px 0 14px;
        }}
        h3 {{
            font-size: 15px;
            font-weight: 650;
            margin: 0 0 6px;
        }}

        /* Collapsible sections: shared marker */
        summary {{
            list-style: none;
            cursor: pointer;
            user-select: none;
        }}
        summary::-webkit-details-marker {{ display: none; }}
        summary::before {{
            content: '';
            display: inline-block;
            width: 6px;
            height: 6px;
            border-right: 1.5px solid var(--ink-3);
            border-bottom: 1.5px solid var(--ink-3);
            transform: rotate(-45deg);
            transition: transform 0.15s ease;
            margin-right: 10px;
            vertical-align: 2px;
        }}
        details[open] > summary::before {{ transform: rotate(45deg); }}
        summary:focus-visible {{
            outline: 2px solid var(--accent);
            outline-offset: 2px;
        }}

        /* Summary stat strip */
        .stat-strip {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
            gap: 14px;
            margin-bottom: 14px;
        }}
        .stat {{
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: var(--radius);
            box-shadow: var(--shadow);
            padding: 14px 16px 12px;
        }}
        .stat-label {{
            font-size: 11px;
            font-weight: 600;
            text-transform: uppercase;
            letter-spacing: 0.07em;
            color: var(--ink-3);
        }}
        .stat-value {{
            font-size: 26px;
            font-weight: 700;
            letter-spacing: -0.01em;
            font-variant-numeric: tabular-nums;
            margin-top: 2px;
        }}

        /* Chart grid */
        .chart-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(360px, 1fr));
            gap: 14px;
            align-items: start;
        }}
        .chart-wrapper {{
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: var(--radius);
            box-shadow: var(--shadow);
            overflow: hidden;
        }}
        .chart-wrapper > summary {{
            padding: 12px 16px;
            font-size: 12px;
            font-weight: 600;
            text-transform: uppercase;
            letter-spacing: 0.06em;
            color: var(--ink-2);
        }}
        .chart-wrapper[open] > summary {{
            border-bottom: 1px solid var(--border);
        }}
        .chart-card {{
            height: 300px;
            padding: 14px 16px 16px;
        }}
        canvas {{
            width: 100% !important;
            height: 100% !important;
        }}

        /* Detailed occurrences */
        .pattern-section {{
            margin-bottom: 14px;
            border: 1px solid var(--border);
            border-radius: var(--radius);
            background: var(--surface);
            box-shadow: var(--shadow);
            overflow: hidden;
        }}
        .pattern-summary {{
            font-weight: 600;
            padding: 12px 16px;
        }}
        .pattern-summary:hover {{ background: var(--surface-2); }}
        .pattern-section[open] .pattern-summary {{
            border-bottom: 1px solid var(--border);
        }}
        .pattern-content {{ padding: 16px; }}
        .pattern-description {{
            margin-top: 0;
            margin-bottom: 12px;
            color: var(--ink-2);
        }}
        .card {{
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: 8px;
            padding: 14px 16px;
            margin-bottom: 12px;
        }}
        .card > p {{ margin: 0 0 8px; }}
        .concrete-patterns > summary,
        .concrete-pattern > summary {{ padding: 4px 0; }}
        .concrete-pattern {{ margin: 8px 0 8px 16px; }}

        /* SQL blocks */
        pre {{
            background: var(--surface-2);
            border: 1px solid var(--border);
            border-radius: 6px;
            padding: 12px 14px;
            margin: 8px 0;
            font-family: ui-monospace, "SF Mono", "Cascadia Code",
                Menlo, Consolas, monospace;
            font-size: 12.5px;
            line-height: 1.6;
            white-space: pre-wrap;      /* allows line wrapping */
            word-break: break-word;     /* breaks long tokens safely */
            overflow-wrap: anywhere;     /* modern fallback */
        }}
        span.question-mark {{
            background: #fbe9a8;
            color: var(--ink);
            padding: 0 3px;
            border-radius: 3px;
        }}
        .query-pair {{ display: flex; gap: 16px; margin-bottom: 8px; }}
        .query-col {{ flex: 1; min-width: 0; }}
        .query-corrected {{
            border-left: 2px dashed var(--border);
            padding-left: 16px;
        }}
        .corrected-placeholder {{ font-style: italic; color: var(--ink-3); }}
        .missing-note {{ color: #b35c00; font-size: 0.9em; }}

        /* Benchmark results */
        .benchmark-info {{
            margin-top: 8px;
            font-size: 0.85em;
            color: var(--ink-2);
        }}
        .benchmark-badge {{
            display: inline-block;
            margin-left: 8px;
            padding: 2px 10px;
            border-radius: 999px;
            font-size: 12px;
            font-weight: 600;
        }}
        .benchmark-badge.accurate {{ background: #e2f0e4; color: #2c6435; }}
        .benchmark-badge.inaccurate {{ background: #f8e4e2; color: #8c2f28; }}
        .benchmark-missing {{ font-style: italic; color: var(--ink-3); }}

        @media (max-width: 720px) {{
            body {{ padding: 20px 16px 40px; }}
            .chart-grid {{ grid-template-columns: 1fr; }}
            .query-pair {{ flex-direction: column; }}
            .query-corrected {{
                border-left: none;
                border-top: 2px dashed var(--border);
                padding-left: 0;
                padding-top: 12px;
            }}
        }}
</style>
</head>
<body>
    <h1>Antipattern Dashboard</h1>
    {summary}
    {charts}
    <h2>Detailed Antipattern Occurrences</h2>
    {sections}
</body>
</html>
"""
