import logging
import sys
from collections import defaultdict
from pathlib import Path

from core.check.claude_checker import ClaudeGroundTruthChecker
from core.db.mock_db import MockDB
from core.detect.detector_orchestrator import DetectorOrchestrator
from core.detect.detector_orchestrator import PatternEventsPerDetector
from core.detect.result_detector import LoopToJoinResultDetector
from core.inform.informer import StdOutInformer
from core.models import PatternEvent
from core.models import PatternType
from core.workload import get_query_stream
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

    workload_path = Path(__file__).parent.parent / "workloads" / WORKLOAD
    workload = load_workload(workload_path)

    mock_db = MockDB(workload)

    detector_orchestrator = DetectorOrchestrator()
    # detector_orchestrator.load_detector(LoopToJoinDetector())
    detector_orchestrator.load_detector(LoopToJoinResultDetector())
    # detector_orchestrator.load_detector(NotMergingProjectionPredicatesDetector())
    enabled_pattern_types: set[PatternType] = {
        detector.PATTERN_TYPE for detector in detector_orchestrator.detectors if detector.PATTERN_TYPE is not None
    }

    informer = StdOutInformer()

    query_stream = get_query_stream(workload)
    events_per_detector: PatternEventsPerDetector = defaultdict(list)
    for query in query_stream:
        result = mock_db.query(query.timestamp)

        events = detector_orchestrator.handle_query(query, result)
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
