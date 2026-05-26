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
from core.detect.simple_detector.not_merging_selection_predicates.not_merging_selection_predicates import (
    NotMergingSelectionPredicatesDetector,
)
from core.inform.informer import StdOutInformer
from core.models import PatternEvent
from core.models import PatternType
from core.workload import get_log_stream
from core.workload import load_workload

WORKLOAD = "default"
INCLUDE_LOOKALIKES = True


def setup_logging(level: int = logging.DEBUG) -> None:
    logging.basicConfig(
        level=level,
        stream=sys.stdout,
        format="%(asctime)s [%(levelname)s] %(filename)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def main():
    setup_logging(logging.INFO)
    with open("file.txt", "w", encoding="utf-8") as f:
        f.write("\n")
    workload_path = Path(__file__).parent.parent / "workloads" / WORKLOAD
    workload = load_workload(workload_path)

    detector_orchestrator = DetectorOrchestrator()
    detector_orchestrator.load_detector(LoopToJoinDetector())
    detector_orchestrator.load_detector(NotMergingProjectionPredicatesDetector())
    detector_orchestrator.load_detector(NotMergingSelectionPredicatesDetector())
    enabled_pattern_types: set[PatternType] = {
        detector.PATTERN_TYPE
        for detector in detector_orchestrator.detectors
        if detector.PATTERN_TYPE is not None
    }

    enabled_pattern_types: set[PatternType] = {
        detector.PATTERN_TYPE
        for detector in detector_orchestrator.detectors
        if detector.PATTERN_TYPE is not None
    }

    informer = StdOutInformer()

    log_stream = get_log_stream(workload)
    events_per_detector: PatternEventsPerDetector = defaultdict(list)
    for log_record in log_stream:
        events = detector_orchestrator.handle_query(log_record)
        current_events: list[PatternEvent] = []
        for detector, detector_events in events.items():
            current_events.extend(detector_events)
            events_per_detector[detector].extend(detector_events)
        informer.inform(current_events)

    current_events: list[PatternEvent] = []
    for detector in detector_orchestrator.detectors:
        events = detector.clean_up()
        current_events.extend(events)
        events_per_detector[detector].extend(events)
    informer.inform(current_events)

    checker = ClaudeGroundTruthChecker(workload, include_lookalikes=INCLUDE_LOOKALIKES)
    all_events: list[PatternEvent] = []
    for events in events_per_detector.values():
        all_events.extend(events)
    checker.check(all_events, pattern_types=enabled_pattern_types)


if __name__ == "__main__":
    main()
