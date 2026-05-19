import json
from pathlib import Path
from typing import Iterator

from core.models import LogRecord, Manifest, WorkloadEntry, Workload


def load_workload(path: Path) -> Workload:
    with open(path / "manifest.json", "r") as fp:
        manifest = json.load(fp)

    with open(path / "workload.jsonl", "r") as fp:
        workload = [json.loads(line) for line in fp]

    manifest = Manifest(**manifest)
    entries = [WorkloadEntry(idx=idx, **workload_entry) for idx, workload_entry in enumerate(workload)]
    return Workload(manifest=manifest, entries=entries)


def get_log_stream(workload: Workload) -> Iterator[LogRecord]:
    for workload_entry in workload.entries:
        yield LogRecord.from_workload_entry(workload_entry)
