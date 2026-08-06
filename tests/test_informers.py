from core.inform.std_out_informer import StdOutInformer
from core.pattern_storage import PatternStorage


def test_benchmark_footer_survives_zero_mean_original():
    # A zero original mean yields a 0 speedup; feeding that into geometric_mean
    # would hit log(0). The footer must skip it instead of crashing.
    informer = StdOutInformer(PatternStorage())
    informer.inform(
        final=True,
        benchmarks={
            1: {"accurate": True, "original": {"mean": 0.0}, "rewritten": {"mean": 0.01}},
            2: {"accurate": True, "original": {"mean": 0.02}, "rewritten": {"mean": 0.01}},
        },
    )
