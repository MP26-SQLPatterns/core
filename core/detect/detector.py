from abc import ABC
from abc import abstractmethod

from core.models import LogRecord
from core.models import PatternEvent


class Detector(ABC):
    @abstractmethod
    def handle_query(self, log_record: LogRecord) -> list[PatternEvent]:
        raise NotImplementedError
    
    @abstractmethod
    def clean_up(self) -> list[PatternEvent]:
        raise NotImplementedError


type PatternEventsPerDetector = dict[Detector, list[PatternEvent]]

class DetectorOrchestrator:
    def __init__(self):
        self.detectors = []

    def load_detector(self, detector_cls: Detector):
        self.detectors.append(detector_cls)

    def handle_query(self, log_record: LogRecord) -> PatternEventsPerDetector:
        # todo: threads?
        event_per_detector = {}
        for detector in self.detectors:
            pattern_event = detector.handle_query(log_record)
            if pattern_event:
                event_per_detector[detector] = pattern_event
        return event_per_detector
