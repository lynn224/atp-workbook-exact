"""Conservative process-local admission control for expensive API operations."""
from __future__ import annotations
import os
import threading
from contextlib import contextmanager


def _positive_env(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name, str(default))))
    except (TypeError, ValueError):
        return default

MAX_CONCURRENT_JOBS = _positive_env("ATP_API_MAX_CONCURRENT_JOBS", 1)
MAX_CONCURRENT_PREVIEWS = _positive_env("ATP_API_MAX_CONCURRENT_PREVIEWS", 1)
_job_slots = threading.BoundedSemaphore(MAX_CONCURRENT_JOBS)
_preview_slots = threading.BoundedSemaphore(MAX_CONCURRENT_PREVIEWS)


@contextmanager
def limited_resource(kind: str = "job"):
    semaphore = _preview_slots if kind == "preview" else _job_slots
    acquired = semaphore.acquire(blocking=False)
    try:
        yield acquired
    finally:
        if acquired:
            semaphore.release()


def resource_status() -> dict:
    return {
        "max_concurrent_jobs_per_process": MAX_CONCURRENT_JOBS,
        "max_concurrent_previews_per_process": MAX_CONCURRENT_PREVIEWS,
        "policy": "reject_when_busy",
        "note": "Batas berlaku per proses API; deployment disarankan satu worker untuk menjaga batas global sederhana.",
    }
