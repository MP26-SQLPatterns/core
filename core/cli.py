import argparse


def _non_negative_int(value: str) -> int:
    parsed = int(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError(f"must be >= 0 (0 benchmarks all), got {value}")
    return parsed


def parse_args(
    default_workload: str,
    include_lookalikes: bool,
    samples_per_pattern: int,
) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Detect, rewrite and benchmark inefficient SQL access patterns in a workload."
    )
    parser.add_argument(
        "--workload",
        default=default_workload,
        help="workload directory under workloads/ (default: %(default)s)",
    )
    parser.add_argument(
        "--include-lookalikes",
        action="store_true",
        default=include_lookalikes,
        help="count annotated lookalike queries as ground-truth instances",
    )
    parser.add_argument(
        "--samples-per-pattern",
        type=_non_negative_int,
        default=samples_per_pattern,
        help="max occurrences to benchmark per distinct pattern; 0 benchmarks all (default: %(default)s)",
    )
    return parser.parse_args()
