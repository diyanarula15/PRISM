"""O(1)-RAM streaming bulk CSV / JSONL importer for Kaggle & TBO static hotel dumps (#01 / Scalability).

Streams arbitrarily large tabular hotel/sightseeing dumps in bounded chunks (`chunk_size=1000`),
persisting each chunk with `defer_tier2_jobs=True` into the V6 `prism_jobs` transactional outbox
and optionally draining pending clustering jobs in lock-free per-neighborhood commits.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
import time
from typing import Any, Iterator

from app.prism.telemetry import prism_span, set_span_attributes
from app.repositories import prism_catalogue as cat_repo
from app.services.prism_ingestion import ingest_batch


def _iter_source_rows(file_path: Path, fmt: str) -> Iterator[dict[str, Any]]:
    resolved_fmt = fmt.lower()
    if resolved_fmt == "auto":
        suffix = file_path.suffix.lower()
        if suffix == ".csv":
            resolved_fmt = "csv"
        elif suffix in (".jsonl", ".ndjson"):
            resolved_fmt = "jsonl"
        elif suffix == ".json":
            resolved_fmt = "json"
        else:
            raise ValueError(f"Unsupported bulk import file extension '{suffix}'. Use .csv, .jsonl, or .json.")

    if resolved_fmt == "csv":
        with file_path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                yield dict(row)
        return

    if resolved_fmt == "jsonl":
        with file_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                stripped = line.strip()
                if not stripped:
                    continue
                obj = json.loads(stripped)
                if isinstance(obj, dict):
                    yield obj
        return

    if resolved_fmt == "json":
        data = json.loads(file_path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    yield item
        elif isinstance(data, dict):
            for key in ("rows", "hotels", "HotelResult", "SightseeingResult", "experiences"):
                if isinstance(data.get(key), list):
                    for item in data[key]:
                        if isinstance(item, dict):
                            yield item
                    return
        return

    raise ValueError(f"Unsupported bulk import format '{fmt}'. Expected auto, csv, jsonl, or json.")


def import_bulk_file(
    file_path: str | Path,
    *,
    kind: str = "hotel",
    fmt: str = "auto",
    adapter_name: str = "csv_static_hotel",
    source_name: str | None = None,
    supplier: str | None = None,
    destination: str | None = None,
    chunk_size: int = 1000,
    data_mode: str = "sample_feed",
    policy: str = "strict",
    defer_tier2_jobs: bool = True,
    drain_jobs: bool = True,
    max_rows: int | None = None,
    dataset_profile: str = "bulk_import",
) -> dict[str, Any]:
    """Stream a CSV / JSONL / JSON hotel or sightseeing dump in bounded chunks via PRISM ingestion."""
    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(f"Bulk import file not found: {path}")
    safe_chunk = max(1, min(10_000, int(chunk_size)))
    src_label = source_name or f"bulk:{path.name}"

    started = time.perf_counter()
    totals = {
        "rows_read": 0,
        "chunks_processed": 0,
        "inserted": 0,
        "updated": 0,
        "unchanged": 0,
        "quarantined": 0,
        "conflicts": 0,
    }
    run_ids: list[str] = []
    pending_job_ids: list[str] = []
    reason_counts: dict[str, int] = {}

    def _flush_chunk(chunk_rows: list[dict[str, Any]], chunk_idx: int) -> None:
        if not chunk_rows:
            return
        if adapter_name == "csv_static_hotel":
            payload: dict[str, Any] = {"rows": chunk_rows}
        elif adapter_name == "tbo_staging":
            payload = {"HotelResult": chunk_rows} if kind == "hotel" else {"SightseeingResult": chunk_rows}
        else:
            payload = {"hotels": chunk_rows} if kind == "hotel" else {"experiences": chunk_rows}
        if supplier:
            payload["supplier"] = supplier
        if destination:
            payload["destination"] = destination

        res = ingest_batch(
            payload,
            source_name=f"{src_label}#chunk-{chunk_idx}",
            adapter_name=adapter_name,
            data_mode=data_mode,
            policy=policy,
            dataset_profile=dataset_profile,
            defer_tier2_jobs=defer_tier2_jobs,
        )
        run_ids.append(res["run_id"])
        counts = res.get("counts") or {}
        totals["chunks_processed"] += 1
        totals["inserted"] += counts.get("inserted", 0)
        totals["updated"] += counts.get("updated", 0)
        totals["unchanged"] += counts.get("unchanged", 0)
        totals["quarantined"] += counts.get("quarantined", 0)
        totals["conflicts"] += counts.get("conflicts", 0)
        for code, cnt in (res.get("reason_counts") or {}).items():
            reason_counts[code] = reason_counts.get(code, 0) + cnt
        for jid in (res.get("queued_jobs") or res.get("queued_job_ids") or []):
            pending_job_ids.append(jid)

    with prism_span("prism.bulk_import", {"file": path.name, "adapter": adapter_name, "chunk_size": safe_chunk}) as span:
        buf: list[dict[str, Any]] = []
        chunk_idx = 0
        for row in _iter_source_rows(path, fmt):
            if max_rows is not None and totals["rows_read"] >= max_rows:
                break
            buf.append(row)
            totals["rows_read"] += 1
            if len(buf) >= safe_chunk:
                chunk_idx += 1
                _flush_chunk(buf, chunk_idx)
                buf.clear()
        if buf:
            chunk_idx += 1
            _flush_chunk(buf, chunk_idx)
            buf.clear()

        jobs_drained = 0
        if drain_jobs and pending_job_ids:
            drained = cat_repo.process_pending_prism_jobs(job_ids=pending_job_ids, bump_revision=True, coalesce=True)
            jobs_drained = sum(int(item.get("coalesced_jobs", 1)) for item in drained)

        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        rows_per_sec = round(totals["rows_read"] / max(0.001, elapsed_ms / 1000.0), 1)
        set_span_attributes(span, {
            "rows_read": totals["rows_read"],
            "chunks": totals["chunks_processed"],
            "rows_per_sec": rows_per_sec,
            "quarantined": totals["quarantined"],
            "jobs_drained": jobs_drained,
        })

    return {
        "file": str(path),
        "adapter": adapter_name,
        "chunk_size": safe_chunk,
        "defer_tier2_jobs": defer_tier2_jobs,
        "jobs_queued": len(pending_job_ids),
        "jobs_drained": jobs_drained,
        "elapsed_ms": elapsed_ms,
        "rows_per_sec": rows_per_sec,
        "counts": totals,
        "reason_counts": dict(sorted(reason_counts.items())),
        "run_ids": run_ids,
    }
