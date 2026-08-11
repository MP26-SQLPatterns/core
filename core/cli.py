import argparse

DEFAULT_WORKLOAD = "tiny"
INCLUDE_LOOKALIKES = False
# Occurrences of the same pattern share a fingerprint but differ in literals and
# length; benchmark a representative sample per distinct pattern instead of all.
BENCHMARK_SAMPLES_PER_PATTERN = 3


def _non_negative_int(value: str) -> int:
    parsed = int(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError(f"must be >= 0 (0 benchmarks all), got {value}")
    return parsed


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Detect, rewrite and benchmark inefficient SQL access patterns in a workload."
    )
    parser.add_argument(
        "--workload",
        default=DEFAULT_WORKLOAD,
        help="workload directory under workloads/ (default: %(default)s)",
    )
    parser.add_argument(
        "--include-lookalikes",
        action="store_true",
        default=INCLUDE_LOOKALIKES,
        help="count annotated lookalike queries as ground-truth instances",
    )
    parser.add_argument(
        "--samples-per-pattern",
        type=_non_negative_int,
        default=BENCHMARK_SAMPLES_PER_PATTERN,
        help="max occurrences to benchmark per distinct pattern; 0 benchmarks all (default: %(default)s)",
    )
    return parser.parse_args()
