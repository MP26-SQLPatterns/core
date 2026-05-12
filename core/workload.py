import json
from pathlib import Path
from typing import Iterator

from core.models import LogRecord


def load_workload(path: Path) -> list:
    with open(path, "r") as fp:
        workload_json = json.load(fp, lines=True)
    return workload_json

def parse_log_record(log_record_json: dict) -> LogRecord:
    return LogRecord(
        query=log_record_json["query"],
        userId=log_record_json["userId"],
        timestamp=log_record_json["ts"],
    )

def get_log_stream(path: Path) -> Iterator[LogRecord]:

    workload_json = load_workload(path)
    for log_record in workload_json:
        yield parse_log_record(log_record)
