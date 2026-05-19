from abc import abstractmethod, ABC

from core.models import LogRecord, PatternEvent


class Detector(ABC):
    @abstractmethod
    def handle_query(self, log_record: LogRecord) -> PatternEvent | None:
        raise NotImplementedError


type PatternEventPerDetector = dict[Detector, PatternEvent]
type PatternEventsPerDetector = dict[Detector, list[PatternEvent]]


class DetectorOrchestrator:
    def __init__(self):
        self.detectors = []

    def load_detector(self, detector_cls: Detector):
        self.detectors.append(detector_cls)

    def handle_query(self, log_record: LogRecord) -> PatternEventPerDetector:
        # todo: threads?
        event_per_detector = {}
        for detector in self.detectors:
            pattern_event = detector.handle_query(log_record)
            if pattern_event:
                event_per_detector[detector] = pattern_event
        return event_per_detector
