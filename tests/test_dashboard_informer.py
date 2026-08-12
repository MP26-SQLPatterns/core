from core.inform.dashboard_helper import _format_down
from core.inform.dashboard_helper import render_charts
from core.inform.dashboard_helper import render_summary_tiles
from core.inform.dashboard_informer import DashboardInformer
from core.pattern_storage import PatternStorage


def test_dashboard_numbers_round_down_to_two_decimal_places():
    assert _format_down(1.239) == "1.23"
    assert _format_down(1.2) == "1.20"
    assert _format_down(-1.231) == "-1.24"


def test_dashboard_summary_and_benchmark_use_downward_rounding():
    dashboard = DashboardInformer(PatternStorage(), auto_open=False)

    summary = render_summary_tiles(
        {"instance_counts": {}, "line_counts": {}},
        1.239,
        {"MPP": {"accurate": 2, "inaccurate": 1, "unknown": 0}},
    )
    benchmark = dashboard._render_benchmark(
        {
            "original": {"mean": 0.001239},
            "rewritten": {"mean": 0.001},
            "accurate": True,
        }
    )

    assert "1.23&times;" in summary
    assert "66.66%" in summary
    assert "1.23x faster" in benchmark
    assert "1.23 ms &rarr; 1.00 ms" in benchmark


def test_dashboard_chart_values_round_down_to_two_decimal_places():
    charts = render_charts(
        {"instance_counts": {}, "line_counts": {}},
        {"lengths": {}, "durations": {}},
        {"MPP": 1.239},
        {"MPP": {"accurate": 2, "inaccurate": 1, "unknown": 0}},
    )

    assert "const speedupData = [1.23];" in charts
    assert "const accuratePct = [66.66];" in charts
