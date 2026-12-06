""" Module to handle go2rtc interactions """
from __future__ import annotations

import asyncio
import logging
import threading
import traceback
import aiohttp
from .const import GO2RTC_API_PORT, GO2RTC_API_URL, STREAM_TIMEOUT_SECONDS

_LOGGER: logging.Logger = logging.getLogger(__package__)


class P2PStreamSession:
    """State of one P2P livestream relay to go2rtc.

    Each start of the livestream gets its own session, so that the end of an old relay
    cannot change the state of a newer one.
    """

    def __init__(self, queue) -> None:
        self.queue = queue
        self.stopped = threading.Event()

    def stop(self) -> None:
        """End the relay: the upload to go2rtc finishes at once."""
        self.stopped.set()


class P2PStreamer:
    """Class to manage external stream provider and byte based ffmpeg streaming"""

    def __init__(self, camera) -> None:
        self.camera = camera

    async def chunk_generator(self, session: P2PStreamSession, queue_name):
        retry_count = 0
        max_retry_count = int(STREAM_TIMEOUT_SECONDS / 0.1)
        while retry_count < max_retry_count and not session.stopped.is_set():
            try:
                item = session.queue.popleft()
                retry_count = 0
                yield item
            except IndexError:
                retry_count = retry_count + 1
                await asyncio.sleep(0.1)

    async def write_bytes(self, session: P2PStreamSession, queue_name) -> bool:
        """Upload the session's video to go2rtc. Returns True if the relay should be restarted."""
        url = GO2RTC_API_URL.format(self.camera.config.rtsp_server_address, GO2RTC_API_PORT)
        url = f"{url}?dst={str(self.camera.serial_no)}"

        retry = False
        try:
            async with aiohttp.ClientSession() as http:
                resp = await http.post(url, data=self.chunk_generator(session, queue_name), timeout=aiohttp.ClientTimeout(total=None, connect=5))
                _LOGGER.debug(f"write_bytes {queue_name} - post response - {resp.status} - {await resp.text()}")
                if resp is not None and resp.status == 500:
                    retry = True
        except (asyncio.exceptions.TimeoutError, asyncio.exceptions.CancelledError) as ex:
            # live stream probabaly stopped, handle peacefully
            _LOGGER.debug(f"write_bytes {queue_name} timeout/cancelled NO RETRY exception {ex} - traceback: {traceback.format_exc()}")
        except aiohttp.client_exceptions.ServerDisconnectedError as ex:
            # connection to go2rtc server is broken, try again
            _LOGGER.debug(f"write_bytes {queue_name} server_disconnected RETRY exception {ex} - traceback: {traceback.format_exc()}")
            retry = True
        except Exception as ex:  # pylint: disable=broad-except
            # other exceptions, log the error
            _LOGGER.debug(f"write_bytes {queue_name} general exception NO RETRY {ex} - traceback: {traceback.format_exc()}")

        if session.stopped.is_set():
            # the relay was ended on purpose (livestream stopped or restarted), never restart it
            retry = False
        _LOGGER.debug(f"write_bytes {queue_name} - ended with retry {retry}")
        return retry

    async def _create_stream_on_go2rtc(self):
        parameters = {"name": str(self.camera.serial_no)}
        url = GO2RTC_API_URL.format(self.camera.config.rtsp_server_address, GO2RTC_API_PORT)
        url = f"{url}s"
        async with aiohttp.ClientSession() as session:
            async with session.delete(url, params=parameters) as response:
                result = response.status, await response.text()
                _LOGGER.debug(f"create_stream_on_go2rtc - delete stream response {result}")

        parameters = {"name": str(self.camera.serial_no), "src": "tcp://127.0.0.1:65535"}
        url = GO2RTC_API_URL.format(self.camera.config.rtsp_server_address, GO2RTC_API_PORT)
        url = f"{url}s"
        async with aiohttp.ClientSession() as session:
            async with session.put(url, params=parameters) as response:
                result = response.status, await response.text()
                _LOGGER.debug(f"create_stream_on_go2rtc - put stream response {result}")

    def _run(self, session: P2PStreamSession, name) -> bool:
        return asyncio.run(self.write_bytes(session, name))

    async def start(self, session: P2PStreamSession) -> bool:
        """Relay the session's video to go2rtc until it ends. Returns True if the relay should be restarted."""
        # send API command to go2rtc to create a new stream
        await self._create_stream_on_go2rtc()
        return await asyncio.to_thread(self._run, session, "video")
