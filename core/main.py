import logging
import sys
from pathlib import Path

import tqdm

from core.check import GroundTruthChecker
from core.cli import parse_args
from core.correct.benchmarker import QueryBenchmarker
from core.correct.database import create_tpch_database
from core.correct.rewriter import Rewriters
from core.detect.loop_to_join import LoopToJoinDetector
from core.detect.not_merging_projection_predicates import NotMergingProjectionPredicatesDetector
from core.detect.not_merging_selection_predicates import NotMergingSelectionPredicatesDetector
from core.inform.dashboard_informer import DashboardInformer
from core.inform.std_out_informer import StdOutInformer
from core.models import PatternEndEvent
from core.models import PatternEvent
from core.models import PatternType
from core.pattern_storage import PatternStorage
from core.workload import get_log_stream
from core.workload import load_workload

logger = logging.getLogger("main")

DEFAULT_WORKLOAD = "tiny"
INCLUDE_LOOKALIKES = False
# Occurrences of the same pattern share a fingerprint but differ in literals and
# length; benchmark a representative sample per distinct pattern instead of all.
BENCHMARK_SAMPLES_PER_PATTERN = 3


def setup_logging(level: int = logging.INFO) -> None:
    # The ground-truth report uses box-drawing characters (│ ═). Windows consoles
    # default to cp1252, which cannot encode them and would crash the final report;
    # force UTF-8 (backslashreplace as a last resort for exotic targets).
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")

    logging.basicConfig(
        level=level,
        stream=sys.stdout,
        format="%(asctime)s [%(levelname)s] %(filename)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def detect(detectors, workload) -> list[PatternEvent]:
    """Stream the workload through the detectors. Ctrl+C stops reading further
    queries but still finalises the patterns found so far."""
    all_events: list[PatternEvent] = []
    detect_bar = tqdm.tqdm(
        get_log_stream(workload),
        total=len(workload.entries),
        desc="Detecting patterns",
        unit=" queries",
    )
    patterns_found = 0
    try:
        for log_record in detect_bar:
            for detector in detectors:
                events = detector.handle_query(log_record)
                all_events.extend(events)
                patterns_found += sum(1 for e in events if isinstance(e, PatternEndEvent))
            detect_bar.set_postfix(found=patterns_found, refresh=False)
    except KeyboardInterrupt:
        logger.warning("Detection interrupted — finalising patterns found so far.")
    finally:
        detect_bar.close()

    for detector in detectors:
        all_events.extend(detector.clean_up())
    return all_events


def benchmark(end_events, rewritten, benchmarker) -> dict[int, dict]:
    """Benchmark each rewrite. Ctrl+C stops early and returns whatever is done."""
    benchmark_map: dict[int, dict] = {}
    bar = tqdm.tqdm(
        zip(end_events, rewritten, strict=False),
        total=len(end_events),
        desc="Benchmarking rewrites",
        unit=" patterns",
    )
    try:
        for event, rewritten_event in bar:
            benchmark_map[id(event)] = QueryBenchmarker.benchmark_event(event, rewritten_event, benchmarker)
    except KeyboardInterrupt:
        logger.warning("Benchmarking interrupted — reporting %d of %d rewrites.", len(benchmark_map), len(end_events))
    finally:
        bar.close()
    return benchmark_map


def sample_pure_detections(
    end_events: list[PatternEndEvent], checker: GroundTruthChecker, samples_per_pattern: int
) -> tuple[list[PatternEvent], int]:
    """Sample rewrite candidates after excluding detections that cross burst boundaries."""
    pure_end_events = [event for event in end_events if checker.is_detection_pure(event)]
    rewrite_storage = PatternStorage(match_n=3)
    rewrite_storage.record_many(pure_end_events)
    return rewrite_storage.sample_events(samples_per_pattern), len(end_events) - len(pure_end_events)


def main():
    setup_logging()
    args = parse_args(DEFAULT_WORKLOAD, INCLUDE_LOOKALIKES, BENCHMARK_SAMPLES_PER_PATTERN)
    workload_path = Path(__file__).parent.parent / "workloads" / args.workload
    workload = load_workload(workload_path)

    db_connection = create_tpch_database(workload.manifest.config["data_sf"])

    detectors = [
        LoopToJoinDetector(),
        NotMergingSelectionPredicatesDetector(),
        NotMergingProjectionPredicatesDetector(),
    ]
    enabled_pattern_types: set[PatternType] = {
        detector.PATTERN_TYPE for detector in detectors if detector.PATTERN_TYPE is not None
    }

    pattern_storage = PatternStorage(match_n=3)
    # Write the dashboard to the project root, not the current working directory,
    # so it lands in the same place as reports/ regardless of where it is launched.
    dashboard_path = Path(__file__).parent.parent / "dashboard.html"
    informers = [
        DashboardInformer(storage=pattern_storage, output_path=dashboard_path),
        StdOutInformer(storage=pattern_storage),
    ]

    all_events = detect(detectors, workload)

    # Only completed patterns are rewritten, benchmarked or reported; the interim
    # PatternStartEvents are internal to the streaming detectors.
    end_events = [e for e in all_events if isinstance(e, PatternEndEvent)]
    pattern_storage.record_many(end_events)

    checker = GroundTruthChecker(workload, include_lookalikes=args.include_lookalikes)
    benchmark_events, impure_count = sample_pure_detections(end_events, checker, args.samples_per_pattern)
    if impure_count:
        logger.info("Skipping %d impure detections before rewriting.", impure_count)

    # Storage groups occurrences by fingerprint; benchmark a representative sample
    # per distinct pattern rather than every occurrence. Sampling has already
    # excluded impure detections, so none can reach the rewriter.

    rewriters = Rewriters()
    rewritten = [
        rewriters.rewrite_event(event)
        for event in tqdm.tqdm(benchmark_events, desc="Rewriting patterns", unit=" patterns")
    ]

    benchmarker = QueryBenchmarker(db_connection)
    benchmark_map = benchmark(benchmark_events, rewritten, benchmarker)
    QueryBenchmarker.write_underperforming_cases(
        benchmark_events,
        benchmark_map,
        Path(__file__).parent.parent / "reports" / "underperforming_corrected_queries.json",
    )

    for informer in informers:
        informer.inform(final=True, benchmarks=benchmark_map)

    checker.check(end_events, pattern_types=enabled_pattern_types)


if __name__ == "__main__":
    main()
