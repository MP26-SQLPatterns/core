import json
from collections.abc import Iterator
from pathlib import Path

from core.models import LogRecord
from core.models import Manifest
from core.models import Workload
from core.models import WorkloadEntry
import csv
import logging


def load_workload(path: Path) -> Workload:
    with open(path / "manifest.json") as fp:
        manifest = json.load(fp)

    with open(path / "workload.jsonl") as fp:
        workload = [json.loads(line) for line in fp]

    manifest = Manifest(**manifest)
    entries = [
        WorkloadEntry(idx=idx, **workload_entry)
        for idx, workload_entry in enumerate(workload)
    ]
    return Workload(manifest=manifest, entries=entries)


def _parse_sap_line(line: str, idx: int) -> LogRecord | None:
    parts = next(csv.reader([line], delimiter=";"))
    if len(parts) < 22:
        return None
    (
        date,
        time,
        instance_name,
        duration,
        hana_processing_time,
        hana_cpu_time,
        hana_max_memory,
        number_of_rows,
        object_name,
        statement_with_values,
        cursor,
        array_size,
        transaction,
        program,
        db_connection_name,
        db_connection_id,
        operation,
        return_code,
        wp_id,
        wp_type,
        user_name,
        client,
    ) = parts[:22]

    ts = int(
        (f"{date} {time}")
        .replace("-", "")
        .replace(":", "")
        .replace(" ", "")
        .replace(".", "")
    )
    sql = statement_with_values
    user_id = f"{user_name}_{client}"
    return LogRecord(idx=idx, timestamp=ts, sql=sql, user_id=user_id)


def load_sap_workload(path: Path) -> Workload:
    entries: list[WorkloadEntry] = []
    with open(path, encoding="cp1252") as fp:
        for i, line in enumerate(fp):
            if i <= 1:
                continue  #  skip header and first line
            record = _parse_sap_line(line, idx=i - 2)
            if record is None:
                continue
            # if the record is not a SELECT statement, we ignore it
            if not record.sql.strip().lower().startswith("select"):
                continue
            entries.append(
                WorkloadEntry(
                    idx=len(entries),
                    ts=record.timestamp,
                    # remove escaped single quotes from the SQL statement
                    sql=record.sql.replace("\'", ""),
                    user_id=record.user_id,
                    pattern=None,
                    lookalike_for=None,
                    burst_id=None,
                    position=None,
                    template_id=None,
                    equivalent_query_id=None,
                    cardinality_profile=None,
                )
            )

    logging.info(f"Loaded SAP workload from {path} with {len(entries)} entries")
    if entries:
        logging.debug(f"First 5 entries: {entries[:5]}")

    return Workload(manifest=None, entries=entries)


def get_log_stream(workload: Workload) -> Iterator[LogRecord]:
    for workload_entry in workload.entries:
        yield LogRecord.from_workload_entry(workload_entry)
