import time
from dataclasses import dataclass


MAX_SCAN_DURATION_SECONDS = 60.0
FAILURE_PERSISTENCE_RESERVE_SECONDS = 8.0


class ScanDeadlineExceeded(TimeoutError):
    """Raised when a repository scan exceeds its allotted work or finalization time."""


@dataclass(frozen=True)
class ScanDeadline:
    started_at: float

    @classmethod
    def start(cls) -> "ScanDeadline":
        return cls(started_at=time.monotonic())

    @property
    def ends_at(self) -> float:
        return self.started_at + MAX_SCAN_DURATION_SECONDS

    @property
    def work_ends_at(self) -> float:
        return self.ends_at - FAILURE_PERSISTENCE_RESERVE_SECONDS

    def work_remaining(self) -> float:
        remaining = self.work_ends_at - time.monotonic()
        if remaining <= 0:
            raise ScanDeadlineExceeded("Repository scan exceeded its work deadline.")
        return remaining

    def finalization_remaining(self) -> float:
        remaining = self.ends_at - time.monotonic()
        if remaining <= 0:
            raise ScanDeadlineExceeded("Repository scan exceeded its total deadline.")
        return remaining
