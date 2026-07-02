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
from core.inform.result_count_checker import ResultCountChecker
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
    db_connection.execute("INSTALL tpch")
    db_connection.execute("LOAD tpch")

    # Generate data at scale factor 1 (~1GB)
    db_connection.execute("CALL dbgen(sf=0.01)")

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
    for i, log_record in enumerate(tqdm.tqdm(log_stream, total=len(workload.entries))):
        events = detector_orchestrator.handle_query(log_record)
        current_events: list[PatternEvent] = []
        for detector, detector_events in events.items():
            current_events.extend(detector_events)
            events_per_detector[detector].extend(detector_events)
        if current_events:
            informer.inform(current_events)

    current_events: list[PatternEvent] = []
    for detector in detector_orchestrator.detectors:
        events = detector.clean_up()
        current_events.extend(events)
        events_per_detector[detector].extend(events)

    checker = ClaudeGroundTruthChecker(workload, include_lookalikes=INCLUDE_LOOKALIKES)
    all_events: list[PatternEvent] = []
    for events in events_per_detector.values():
        for event in events:
            pattern_storage.record(event)
        all_events.extend(events)
    informer.inform(current_events, final=True)
    rewritten = rewriters.rewrite(all_events)
    benchmarker = QueryBenchmarker(db_connection)
    for event, rewritten_event in zip(all_events, rewritten):
        event_sql_list = [r.sql for r in event.records]
        event_result_counts = benchmarker.result_counts(event_sql_list)
        print("Event", benchmarker.benchmark(event_sql_list))
        print("Event (txn)", benchmarker.benchmark(event_sql_list, as_transaction=True))
        if rewritten_event is None:
            print("Event (rewritten) skipped")
        else:
            rewritten_benchmark = benchmarker.benchmark([rewritten_event])
            accuracy = ResultCountChecker.is_accurate(event, event_result_counts, rewritten_benchmark[3])
            print("Event (rewritten)", rewritten_benchmark)
            print("Event (rewritten result count accurate)", accuracy)
            if accuracy is False:
                print("Original queries (first 2):")
                for query in event_sql_list[:2]:
                    print(query)
                print("Rewritten query:")
                print(rewritten_event)
    pattern_storage.print_summary()
    checker.check(all_events, pattern_types=enabled_pattern_types)


if __name__ == "__main__":
    main()
