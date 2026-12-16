"""The single execution worker. A lock on the shared data folder makes it single across containers too."""
import fcntl
import logging
import sqlite3
import threading
import time
from contextlib import contextmanager

from service.adapters import ExecutionAdapter, Outcome
from service.config import Config
from service.progress import Reporter
from service.store import Store

log = logging.getLogger("netcore.worker")


class WorkerAlreadyRunning(Exception):
    pass


class Worker:
    def __init__(self, config: Config, store: Store, adapter: ExecutionAdapter) -> None:
        self.config, self.store, self.adapter = config, store, adapter
        self._stop = threading.Event()
        self._beaten = 0.0

    def stop(self) -> None:
        self._stop.set()

    def _stopping(self) -> bool:
        if time.monotonic() - self._beaten > 1:
            self._beaten = time.monotonic()
            try:
                self.store.beat()
            except sqlite3.Error:               # must never cost a running job
                log.error("the heartbeat could not be stored")
        return self._stop.is_set()

    @contextmanager
    def lock(self):
        with open(self.config.data_dir / "worker.lock", "w") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise WorkerAlreadyRunning() from None
            yield

    def recover(self) -> None:
        if count := self.store.mark_interrupted():
            log.warning("%d interrupted job(s) marked; none is run again", count)

    def run(self) -> int:
        try:
            with self.lock():
                self.recover()
                log.info("worker ready, execution mode: %s", self.config.mode)
                while not self._stopping():
                    if not self.run_one():
                        self._stop.wait(0.5)
        except WorkerAlreadyRunning:
            log.error("another worker is already running on this data folder")
            return 1
        return 0

    def run_one(self) -> bool:
        """Run the oldest queued job. False when there was none."""
        job = self.store.claim(self.config.mode)
        if job is None:
            return False
        log.info("job %s (%s, %s) started", job["id"], job["operation"], job["mode"])
        directory = self.config.data_dir / "jobs" / job["id"]
        progress = Reporter(self.store, job)
        progress.begin()
        try:
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            outcome = self.adapter.execute(job, directory, progress.watch(self._stopping))
        except Exception as exc:                # its message could hold private detail
            log.error("job %s: %s in the execution adapter", job["id"], type(exc).__name__)
            outcome = Outcome("needs_reconciliation" if job["mode"] == "live" else "failed", None,
                              {"code": "internal_error", "message": "the service failed while running this job"})
        self.store.finish(job["id"], outcome.status, outcome.result, outcome.error,
                          progress.final(outcome.status, outcome.result))
        log.info("job %s finished: %s", job["id"], outcome.status)
        return True
