from core.detect.detector import Detector
from core.models import Query
from core.models import PatternEvent

type PatternEventsPerDetector = dict[Detector, list[PatternEvent]]

class DetectorOrchestrator:
    def __init__(self):
        self.detectors = []

    def load_detector(self, detector_cls: Detector):
        self.detectors.append(detector_cls)

    def handle_query(self, query: Query) -> PatternEventsPerDetector:
        # todo: threads?
        event_per_detector = {}
        for detector in self.detectors:
            pattern_event = detector.handle_query(query)
            if pattern_event:
                event_per_detector[detector] = pattern_event
        return event_per_detector
