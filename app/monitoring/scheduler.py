import asyncio
import inspect
from collections.abc import Awaitable, Callable, Sequence
from types import TracebackType
from typing import Self

from app.monitoring.models import MonitorTarget
from app.monitoring.service import MonitoringCycleResult, MonitoringService

TargetSupplier = Callable[
    [],
    Sequence[MonitorTarget] | Awaitable[Sequence[MonitorTarget]],
]
CycleCallback = Callable[[MonitoringCycleResult], Awaitable[None] | None]


class MonitoringScheduler:
    """Runs MonitoringService cycles on a fixed interval without blocking the event loop."""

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
        self._task: asyncio.Task[None] | None = None
        self._cycles_completed = 0
        self._last_result: MonitoringCycleResult | None = None
        self._last_error: str | None = None

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def cycles_completed(self) -> int:
        return self._cycles_completed

    @property
    def last_result(self) -> MonitoringCycleResult | None:
        return self._last_result

    @property
    def last_error(self) -> str | None:
        return self._last_error

    async def _resolve_targets(self) -> Sequence[MonitorTarget]:
        supplied = self._target_supplier()
        if inspect.isawaitable(supplied):
            return await supplied
        return supplied

    async def run_once(self) -> MonitoringCycleResult:
        targets = await self._resolve_targets()
        result = await self._service.check_targets(targets)
        self._cycles_completed += 1
        self._last_result = result
        self._last_error = None

        if self._on_cycle is not None:
            callback_result = self._on_cycle(result)
            if inspect.isawaitable(callback_result):
                await callback_result

        return result

    async def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except (OSError, RuntimeError, TimeoutError, ValueError) as exc:
                self._last_error = str(exc)

            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=self._interval_seconds,
                )
            except TimeoutError:
                continue

    async def start(self) -> None:
        """Start the background monitoring loop (idempotent if already running)."""
        if self.is_running:
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._loop(), name="netwatch-monitoring-scheduler")

    async def stop(self) -> None:
        """Signal shutdown and await clean task termination with zero orphaned tasks."""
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

