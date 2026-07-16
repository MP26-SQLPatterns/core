import logging
import sys
from collections import defaultdict
from pathlib import Path

import duckdb
import tqdm

from core.check.claude_checker import ClaudeGroundTruthChecker
from core.correct.rewriter import Rewriters
from core.detect.detector import DetectorOrchestrator
from core.detect.detector import PatternEventsPerDetector
from core.detect.simple_detector.loop_to_join.loop_to_join import LoopToJoinDetector
from core.detect.simple_detector.not_merging_projection_predicates.not_merging_projection_predicates import (
    NotMergingProjectionPredicatesDetector,
)
from core.detect.simple_detector.not_merging_selection_predicates.not_merging_selection_predicates import (
    NotMergingSelectionPredicatesDetector,
)
from core.inform.dashboard_informer import DashboardInformer
from core.inform.query_benchmarker import QueryBenchmarker
from core.models import PatternEvent, PatternEndEvent
from core.models import PatternType
from core.pattern_storage.pattern_storage import PatternStorage
from core.workload import get_log_stream
from core.workload import load_workload

WORKLOAD = "default"
INCLUDE_LOOKALIKES = False


def setup_logging(level: int = logging.DEBUG) -> None:
    logging.basicConfig(
        level=level,
        stream=sys.stdout,
        format="%(asctime)s [%(levelname)s] %(filename)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

def main():
    setup_logging(logging.INFO)
    workload_path = Path(__file__).parent.parent / "workloads" / WORKLOAD
    workload = load_workload(workload_path)

    db_connection = duckdb.connect()
    db_connection.execute("SET threads = 1")
    db_connection.execute("INSTALL tpch")
    db_connection.execute("LOAD tpch")

    db_connection.execute("CALL dbgen(sf=?)", [workload.manifest.config["data_sf"]])

    detector_orchestrator = DetectorOrchestrator()
    detector_orchestrator.load_detector(LoopToJoinDetector())
    detector_orchestrator.load_detector(NotMergingSelectionPredicatesDetector())
    detector_orchestrator.load_detector(NotMergingProjectionPredicatesDetector())
    enabled_pattern_types: set[PatternType] = {
        detector.PATTERN_TYPE
        for detector in detector_orchestrator.detectors
        if detector.PATTERN_TYPE is not None
    }

    rewriters = Rewriters()

    pattern_storage = PatternStorage(3)
    informer = DashboardInformer(storage=pattern_storage)

    log_stream = get_log_stream(workload)
    events_per_detector: PatternEventsPerDetector = defaultdict(list)
    all_events: list[PatternEvent] = []

    for log_record in tqdm.tqdm(
        log_stream,
        total=len(workload.entries),
        desc="Detecting",
        unit="query",
    ):
        events = detector_orchestrator.handle_query(log_record)
        current_events: list[PatternEvent] = []
        for detector, detector_events in events.items():
            current_events.extend(detector_events)
            events_per_detector[detector].extend(detector_events)
        if current_events:
            informer.inform(current_events)
            all_events.extend(current_events)

    current_events: list[PatternEvent] = []
    for detector in detector_orchestrator.detectors:
        events = detector.clean_up()
        current_events.extend(events)
        events_per_detector[detector].extend(events)
    if current_events:
        informer.inform(current_events)
        all_events.extend(current_events)

    checker = ClaudeGroundTruthChecker(workload, include_lookalikes=INCLUDE_LOOKALIKES)

    rewritten = [
        rewriters.rewrite_event(event)
        for event in tqdm.tqdm(all_events, desc="Rewriting", unit="event")
    ]
    benchmarker = QueryBenchmarker(db_connection)
    benchmark_events = tqdm.tqdm(all_events, desc="Benchmarking", unit="event")
    benchmark_map = QueryBenchmarker.create_benchmark_map(benchmark_events, rewritten, benchmarker)
    QueryBenchmarker.write_underperforming_cases(
        all_events,
        benchmark_map,
        Path(__file__).parent.parent / "reports" / "underperforming_corrected_queries.json",
    )
    informer.inform([], final=True, benchmarks=benchmark_map)

    pattern_storage.print_summary()
    checker.check(all_events, pattern_types=enabled_pattern_types)


if __name__ == "__main__":
    main()
