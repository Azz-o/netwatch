import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable
from types import TracebackType
from typing import Self

from app.discovery.models import ScanResult
from app.discovery.service import DiscoveryService

logger = logging.getLogger(__name__)

SubnetSupplier = Callable[[], str | Awaitable[str]]
ScanCallback = Callable[[ScanResult], Awaitable[None] | None]


class DiscoveryScheduler:
    """Runs periodic DiscoveryService scans on a hot-reloadable interval."""

    def __init__(
        self,
        service: DiscoveryService,
        subnet_supplier: SubnetSupplier,
        *,
        interval_seconds: float = 300.0,
        resolve_hostnames: bool = False,
        run_immediately: bool = False,
        on_scan: ScanCallback | None = None,
    ) -> None:
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be greater than zero.")
        self._service = service
        self._subnet_supplier = subnet_supplier
        self._interval_seconds = interval_seconds
        self._resolve_hostnames = resolve_hostnames
        self._run_immediately = run_immediately
        self._on_scan = on_scan

        self._stop_event = asyncio.Event()
        self._wake_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._scans_completed = 0
        self._last_result: ScanResult | None = None
        self._last_error: str | None = None

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def interval_seconds(self) -> float:
        return self._interval_seconds

    @property
    def scans_completed(self) -> int:
        return self._scans_completed

    @property
    def last_result(self) -> ScanResult | None:
        return self._last_result

    @property
    def last_error(self) -> str | None:
        return self._last_error

    def update_interval(self, interval_seconds: float) -> None:
        """Hot-reload the periodic discovery interval and wake the sleep timer."""
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be greater than zero.")
        self._interval_seconds = interval_seconds
        self._wake_event.set()

    async def _resolve_subnet(self) -> str:
        supplied = self._subnet_supplier()
        if inspect.isawaitable(supplied):
            return await supplied
        return supplied

    async def run_once(self) -> ScanResult:
        subnet = await self._resolve_subnet()
        result = await self._service.discover(
            subnet=subnet,
            resolve_hostnames=self._resolve_hostnames,
        )

        if self._on_scan is not None:
            callback_result = self._on_scan(result)
            if inspect.isawaitable(callback_result):
                await callback_result

        self._scans_completed += 1
        self._last_result = result
        self._last_error = None
        return result

    async def _wait_for_next_scan(self) -> bool:
        """Wait for interval expiry, wake signal, or stop signal."""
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
                return True
            return False
        except asyncio.CancelledError:
            stop_wait.cancel()
            wake_wait.cancel()
            await asyncio.gather(stop_wait, wake_wait, return_exceptions=True)
            raise

    async def _loop(self) -> None:
        if not self._run_immediately:
            while not self._stop_event.is_set():
                woken = await self._wait_for_next_scan()
                if not woken:
                    break

        while not self._stop_event.is_set():
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._last_error = f"{type(exc).__name__}: {exc}"
                logger.exception("Discovery scheduler scan failed")

            await self._wait_for_next_scan()

    async def start(self) -> None:
        """Start the background discovery loop (idempotent)."""
        if self.is_running:
            return
        self._stop_event.clear()
        self._wake_event.clear()
        self._task = asyncio.create_task(
            self._loop(),
            name="netwatch-discovery-scheduler",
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

