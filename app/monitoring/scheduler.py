import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable, Sequence
from types import TracebackType
from typing import Self

from app.monitoring.models import MonitorTarget
from app.monitoring.service import MonitoringCycleResult, MonitoringService

logger = logging.getLogger(__name__)

TargetSupplier = Callable[
    [],
    Sequence[MonitorTarget] | Awaitable[Sequence[MonitorTarget]],
]
CycleCallback = Callable[[MonitoringCycleResult], Awaitable[None] | None]


class MonitoringScheduler:
    """Runs MonitoringService cycles on a configurable interval."""

    def __init__(
        self,
        service: MonitoringService,
        target_supplier: TargetSupplier,
        *,
        interval_seconds: float = 30.0,
        on_cycle: CycleCallback | None = None,
    ) -> None:
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be greater than zero.")
        self._service = service
        self._target_supplier = target_supplier
        self._interval_seconds = interval_seconds
        self._on_cycle = on_cycle

        self._stop_event = asyncio.Event()
        self._wake_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._cycles_completed = 0
        self._last_result: MonitoringCycleResult | None = None
        self._last_error: str | None = None

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def interval_seconds(self) -> float:
        return self._interval_seconds

    @property
    def cycles_completed(self) -> int:
        return self._cycles_completed

    @property
    def last_result(self) -> MonitoringCycleResult | None:
        return self._last_result

    @property
    def last_error(self) -> str | None:
        return self._last_error

    def update_interval(self, interval_seconds: float) -> None:
        """Hot-reload the cycle interval and wake the sleep timer."""
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be greater than zero.")
        self._interval_seconds = interval_seconds
        self._wake_event.set()

    async def _resolve_targets(self) -> Sequence[MonitorTarget]:
        supplied = self._target_supplier()
        if inspect.isawaitable(supplied):
            return await supplied
        return supplied

    async def run_once(self) -> MonitoringCycleResult:
        targets = await self._resolve_targets()
        result = await self._service.check_targets(targets)

        if self._on_cycle is not None:
            callback_result = self._on_cycle(result)
            if inspect.isawaitable(callback_result):
                await callback_result

        self._cycles_completed += 1
        self._last_result = result
        self._last_error = None
        return result

    async def _wait_for_next_cycle(self) -> None:
        stop_wait = asyncio.create_task(self._stop_event.wait())
        wake_wait = asyncio.create_task(self._wake_event.wait())
        try:
            done, pending = await asyncio.wait(
                {stop_wait, wake_wait},
                timeout=self._interval_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            if wake_wait in done:
                self._wake_event.clear()
        except asyncio.CancelledError:
            stop_wait.cancel()
            wake_wait.cancel()
            await asyncio.gather(stop_wait, wake_wait, return_exceptions=True)
            raise

    async def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._last_error = f"{type(exc).__name__}: {exc}"
                logger.exception("Monitoring scheduler cycle failed")

            await self._wait_for_next_cycle()

    async def start(self) -> None:
        """Start the background monitoring loop (idempotent)."""
        if self.is_running:
            return
        self._stop_event.clear()
        self._wake_event.clear()
        self._task = asyncio.create_task(
            self._loop(),
            name="netwatch-monitoring-scheduler",
        )

    async def stop(self) -> None:
        """Signal shutdown and await clean task termination."""
        if self._task is None:
            return
        self._stop_event.set()
        task = self._task
        self._task = None
        try:
            await task
        except asyncio.CancelledError:
            pass

    async def __aenter__(self) -> Self:
        await self.start()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.stop()

