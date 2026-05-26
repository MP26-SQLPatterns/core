import logging
import sys
from collections import defaultdict
from pathlib import Path

from core.check.claude_checker import ClaudeGroundTruthChecker
from core.detect.detector import DetectorOrchestrator
from core.detect.detector import PatternEventsPerDetector
from core.detect.simple_detector.loop_to_join.loop_to_join import LoopToJoinDetector
from core.detect.simple_detector.not_merging_projection_predicates.not_merging_projection_predicates import (
    NotMergingProjectionPredicatesDetector,
)
from core.detect.simple_detector.not_merging_selection_predicates.not_merging_selection_predicates import (
    NotMergingSelectionPredicatesDetector,
)
from core.inform.informer import StdOutInformer
from core.workload import get_log_stream
from core.workload import load_workload

WORKLOAD = "default"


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

    detector_orchestrator = DetectorOrchestrator()
    detector_orchestrator.load_detector(LoopToJoinDetector())
    detector_orchestrator.load_detector(NotMergingProjectionPredicatesDetector())
    detector_orchestrator.load_detector(NotMergingSelectionPredicatesDetector())

    informer = StdOutInformer()

    log_stream = get_log_stream(workload)
    events_per_detector: PatternEventsPerDetector = defaultdict(list)
    for log_record in log_stream:
        events = detector_orchestrator.handle_query(log_record)
        informer.inform(list(*events.values()))
        for d, e in events.items():
            events_per_detector[d].extend(e)

    checker = ClaudeGroundTruthChecker(workload)
    for events in events_per_detector.values():
        checker.check(events)


if __name__ == "__main__":
    main()
