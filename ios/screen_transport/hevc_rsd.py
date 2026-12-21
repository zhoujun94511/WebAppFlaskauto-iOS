"""HEVC screen transport over pymobiledevice3's own userspace RSD tunnel.

go-ios's tunnel stays in the go-ios process and cannot be shared. This
transport opens a second, in-process tunnel (one per process) and reads
CoreDevice Display RTP/HEVC. usbmux / WDA are not claimed.

Requires pymobiledevice3 >= 11.17.0. Older pins (including 9.16.0) do not
ship ``screen_stream``; callers fall back to WDA MJPEG.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import struct
import threading
import time
import uuid
from contextlib import suppress
from collections.abc import Callable
from queue import Empty, Full, Queue
from typing import Optional, cast

from ios.screen_transport.base import BaseScreenTransport, EncodedPacket
from ios.screen_transport.framing import frame_access_unit
from utils.app_errors import AppError, ErrorCode, classify_ios_error
from utils.logging_setup import get_logger

_log = get_logger(__name__)

_READY_TIMEOUT = 25.0
_QUEUE_MAX = 45
_SILENCE_TIMEOUT = 8.0
_STALL_TIMEOUT = 3.0
_PLI_RETRY_INTERVAL = 0.2
_RECV_POLL_TIMEOUT = 0.2
_SWITCH_AFTER = 30
_INITIAL_SSRC_NEED = 2
_MAX_HELD_SSRCS = 8

IN_CALL_ERROR_MESSAGE = (
    "设备当前正在语音或视频通话中（CoreDevice 9022），请先挂断通话再重试"
)


def extend_seq(highest: int, seq: int) -> int:
    """RFC 3550 extended 32-bit highest sequence number."""
    seq16 = seq & 0xFFFF
    if highest == 0:
        return seq16
    cycles = (highest >> 16) & 0xFFFF
    last = highest & 0xFFFF
    if seq16 < last and (last - seq16) > 0x8000:
        cycles = (cycles + 1) & 0xFFFF
    ext = (cycles << 16) | seq16
    if ((ext - highest) & 0xFFFFFFFF) < 0x80000000:
        return ext
    return highest


class SsrcPicker:
    """Lock onto the primary RTP video SSRC and ignore stray lone packets.

    iOS/iPadOS 27 periodically emits a lone RTP packet (seq=12) from a fresh
    random SSRC on the video UDP port. Feeding it directly to the HEVC
    depacketizer corrupts sequence tracking and can stall the stream.
    """

    def __init__(
        self,
        initial_need: int = _INITIAL_SSRC_NEED,
        switch_after: int = _SWITCH_AFTER,
    ) -> None:
        self.main: Optional[int] = None
        self._initial_need = initial_need
        self._switch_after = switch_after
        self._held: dict[int, list[tuple[int, bytes, bool]]] = {}

    def push(
        self, ssrc: int, packet: tuple[int, bytes, bool]
    ) -> Optional[tuple[bool, list[tuple[int, bytes, bool]]]]:
        if self.main == ssrc:
            return False, [packet]
        need = self._switch_after if self.main is not None else self._initial_need
        bucket = self._held.setdefault(ssrc, [])
        bucket.append(packet)
        if len(bucket) >= need:
            accepted = self._held.pop(ssrc)
            self._held.clear()
            self.main = ssrc
            return True, accepted
        if len(self._held) > _MAX_HELD_SSRCS:
            self._held = {k: v for k, v in self._held.items() if len(v) > 1}
        return None


def format_coredevice_error(exc: BaseException) -> str:
    """Turn verbose CoreDevice plist exceptions into concise actionable messages."""
    return classify_ios_error(exc, default_code=ErrorCode.SCREEN_PROVIDER_FAILED).message


def hevc_api_available() -> bool:
    """True when this interpreter can open a CoreDevice HEVC stream."""
    try:
        from pymobiledevice3.remote.core_device.screen_stream import (  # noqa: F401
            depacketize_hevc,
            hevc_codec_string_from_sps,
            hevc_decoder_configuration_record,
            open_media_receiver,
        )
        from pymobiledevice3.remote.userspace_tunnel import UserspaceRsdTunnel  # noqa: F401
    except ImportError:
        return False
    return True


def _schedule(loop: asyncio.AbstractEventLoop, callback: Callable[[], None]) -> None:
    """Run a zero-arg callback on ``loop``.

    typeshed types ``call_soon_threadsafe`` as ``callback, *args: Unpack[_Ts]``.
    A zero-arg callback leaves that tuple looking unfilled. The runtime call is
    still ``callback(*args)`` with no extra arguments.
    """
    schedule = cast(Callable[[Callable[[], None]], object], loop.call_soon_threadsafe)
    _ = schedule(callback)


def _wake_loop() -> None:
    return None


def build_rtcp_pli(local_ssrc: int, remote_ssrc: int) -> bytes:
    return struct.pack("!BBHII", 0x81, 0xCE, 2, local_ssrc & 0xFFFFFFFF, remote_ssrc & 0xFFFFFFFF)


def build_rtcp_rr(local_ssrc: int, remote_ssrc: int, highest_seq: int) -> bytes:
    """RR + empty SDES/CNAME. The device stalls the encoder if RR never arrives."""
    rr = struct.pack(
        "!BBHIIBBBBIIII",
        0x81,
        0xC9,
        7,
        local_ssrc & 0xFFFFFFFF,
        remote_ssrc & 0xFFFFFFFF,
        0,
        0,
        0,
        0,
        highest_seq & 0xFFFFFFFF,
        0,
        0,
        0,
    )
    sdes = struct.pack(
        "!BBHIBBBB",
        0x81,
        0xCA,
        2,
        local_ssrc & 0xFFFFFFFF,
        0x01,
        0x00,
        0x00,
        0x00,
    )
    return rr + sdes


_AUDIO_ASC = bytes([0xF8, 0xE6, 0x50, 0x00])
_AUDIO_QUEUE_MAX = 40


class PyAvAacEldDecoder:
    """Cross-platform AAC-ELD -> 48 kHz stereo s16le PCM decoder via PyAV."""

    def __init__(self, asc: bytes = _AUDIO_ASC) -> None:
        import av

        self._av = av
        ctx = av.CodecContext.create("aac", "r")
        ctx.extradata = asc
        ctx.open()
        self._ctx = ctx
        self._resampler = av.AudioResampler(format="s16", layout="stereo", rate=48000)
        # PyAV 16+ renamed av.AVError -> av.FFmpegError; support both safely.
        av_err = getattr(av, "FFmpegError", None) or getattr(av, "AVError", None)
        errs: list[type[BaseException]] = [ValueError, RuntimeError, OSError]
        if isinstance(av_err, type) and issubclass(av_err, BaseException):
            errs.insert(0, av_err)
        self._decode_errors: tuple[type[BaseException], ...] = tuple(errs)

    def decode(self, au: bytes) -> bytes:
        if not au:
            return b""
        try:
            frames = self._ctx.decode(self._av.Packet(au))
        except self._decode_errors:
            return b""
        out = bytearray()
        for frame in frames:
            for rf in self._resampler.resample(frame):
                out.extend(bytes(rf.planes[0]))
        return bytes(out)


class HevcRsdTransport(BaseScreenTransport):
    name = "hevc"

    def __init__(self, udid: str, session=None, enable_audio: bool = False):
        self.udid = udid
        self._shared_session = session
        self._enable_audio = bool(enable_audio)
        self._queue: Queue[EncodedPacket] = Queue(maxsize=_QUEUE_MAX)
        self._audio_queue: Queue[bytes] = Queue(maxsize=_AUDIO_QUEUE_MAX)
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._shared_future: Optional[concurrent.futures.Future] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._key_event: Optional[asyncio.Event] = None
        self._error: Optional[BaseException] = None
        self._healthy = False
        self._codec_string: Optional[str] = None
        self._description: Optional[bytes] = None
        self._want_key = False
        self._highest_seq = 0
        self._main_ssrc: Optional[int] = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        if self._shared_future and not self._shared_future.done():
            return
        if not hevc_api_available():
            raise AppError(
                ErrorCode.SCREEN_PROVIDER_FAILED,
                "This pymobiledevice3 build has no CoreDevice HEVC API (need >= 11.17.0)",
            )
        self._stop.clear()
        self._ready.clear()
        self._error = None
        self._healthy = False
        if (
            self._shared_session is not None
            and self._shared_session.alive
            and self._shared_session.loop is not None
        ):
            self._shared_future = asyncio.run_coroutine_threadsafe(
                self._run_guarded(), self._shared_session.loop
            )
        else:
            self._thread = threading.Thread(
                target=self._thread_main, name=f"hevc-{self.udid[:8]}", daemon=True
            )
            self._thread.start()
        if not self._ready.wait(_READY_TIMEOUT):
            self.stop()
            raise AppError(
                ErrorCode.SCREEN_PROVIDER_FAILED,
                "HEVC stream did not produce a keyframe in time",
            )
        if self._error is not None:
            err = self._error
            self.stop()
            raise classify_ios_error(
                err,
                default_code=ErrorCode.SCREEN_PROVIDER_FAILED,
                context="HEVC stream failed",
            ) from err

    def stop(self) -> None:
        self._stop.set()
        self._healthy = False
        loop = self._loop
        if loop is not None and loop.is_running():
            _schedule(loop, _wake_loop)
        fut = self._shared_future
        if fut is not None:
            with suppress(Exception):
                fut.result(timeout=5.0)
            self._shared_future = None
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5)
        self._thread = None

    def read_packet(self) -> Optional[EncodedPacket]:
        if self._stop.is_set() and self._queue.empty():
            return None
        try:
            return self._queue.get(timeout=0.5)
        except Empty:
            return None

    def read_audio(self) -> Optional[bytes]:
        if not self._enable_audio or (self._stop.is_set() and self._audio_queue.empty()):
            return None
        try:
            return self._audio_queue.get(timeout=0.5)
        except Empty:
            return None

    def health(self) -> bool:
        alive = (
            (self._thread is not None and self._thread.is_alive())
            or (self._shared_future is not None and not self._shared_future.done())
        )
        return bool(self._healthy and alive and not self._stop.is_set())

    def request_keyframe(self) -> None:
        loop = self._loop
        ev = self._key_event
        if loop is None or ev is None or not loop.is_running():
            return

        def _ask_keyframe() -> None:
            ev.set()

        _schedule(loop, _ask_keyframe)

    def _fail(self, exc: BaseException) -> None:
        self._error = exc
        self._healthy = False
        self._ready.set()

    async def _run_guarded(self) -> None:
        try:
            await self._run()
        except Exception as exc:  # noqa: BLE001 — surfaced via start()/health
            _log.warning("hevc transport %s ended: %s", self.udid[:8], exc)
            self._fail(exc)
        finally:
            self._healthy = False
            self._ready.set()

    def _thread_main(self) -> None:
        asyncio.run(self._run_guarded())

    async def _run(self) -> None:
        from pymobiledevice3.remote.core_device.display_service import DisplayService
        from pymobiledevice3.remote.core_device.screen_stream import open_media_receiver
        from pymobiledevice3.remote.userspace_tunnel import UserspaceRsdTunnel

        self._loop = asyncio.get_running_loop()
        self._key_event = asyncio.Event()
        if self._shared_session is not None and self._shared_session.alive:
            if self._stop.is_set():
                return
            await self._stream(self._shared_session.rsd, DisplayService, open_media_receiver)
            return

        # Callers already gate on iOS 27. Refuse the pre-17.4 RemotePairing
        # fallback so a mis-detected version cannot open that path either.
        tunnel = UserspaceRsdTunnel(serial=self.udid, remotepairing_fallback=False)
        rsd = await tunnel.aopen()
        try:
            if self._stop.is_set():
                return
            await self._stream(rsd, DisplayService, open_media_receiver)
        finally:
            with suppress(Exception):
                await tunnel.aclose()

    async def _stream(self, rsd, display_cls, open_media_receiver) -> None:
        sender_ip = rsd.service.address[0]
        session_id = uuid.uuid4()
        async with display_cls(rsd) as service:
            transport, receiver_ip = open_media_receiver(
                service, (8 * 1024 * 1024, 4 * 1024 * 1024)
            )
            audio_transport = None
            audio_task = None
            audio_service = None
            try:
                answer = await service.start_video_stream(
                    receiver_ip=receiver_ip,
                    receiver_port=transport.port,
                    sender_ip=sender_ip,
                    display_id=1,
                    client_session_id=session_id,
                )
                cfg = (answer.get("connection") or {}).get("streamConfig") or {}
                source_port = int(cfg.get("SourcePort") or 0)
                local_ssrc = int(cfg.get("RemoteSSRC") or 0)
                remote_ssrc = int(cfg.get("LocalSSRC") or 0)
                rtcp_dest = (sender_ip, source_port) if source_port else None

                if self._enable_audio:
                    try:
                        audio_service = display_cls(rsd)
                        await audio_service.connect()
                        audio_transport, audio_ip = open_media_receiver(
                            audio_service, (2 * 1024 * 1024, 1 * 1024 * 1024)
                        )
                        a_ans = await audio_service.start_audio_stream(
                            receiver_ip=audio_ip,
                            receiver_port=audio_transport.port,
                            sender_ip=sender_ip,
                            client_session_id=session_id,
                        )
                        a_cfg = (a_ans.get("connection") or {}).get("streamConfig") or {}
                        a_src_port = int(a_cfg.get("SourcePort") or 0)
                        a_local_ssrc = int(a_cfg.get("RemoteSSRC") or 0)
                        a_remote_ssrc = int(a_cfg.get("LocalSSRC") or 0)
                        a_rtcp_dest = (sender_ip, a_src_port) if a_src_port else None
                        audio_task = asyncio.create_task(
                            self._audio_loop(
                                audio_transport, a_rtcp_dest, a_local_ssrc, a_remote_ssrc
                            )
                        )
                    except Exception as exc:  # noqa: BLE001 — audio failure must not block video
                        _log.info("audio stream skipped for %s: %s", self.udid[:8], exc)
                        if audio_transport is not None:
                            with suppress(Exception):
                                audio_transport.close()
                            audio_transport = None
                        if audio_service is not None:
                            with suppress(Exception):
                                await audio_service.close()
                            audio_service = None

                self._healthy = True
                if self._shared_session is not None:
                    self._shared_session.set_media_stream_active(True)
                rtcp_task = None
                if rtcp_dest and local_ssrc and remote_ssrc:
                    rtcp_task = asyncio.create_task(
                        self._rtcp_loop(transport, rtcp_dest, local_ssrc, remote_ssrc)
                    )
                try:
                    await self._recv_loop(transport, rtcp_dest, local_ssrc, remote_ssrc)
                finally:
                    if rtcp_task is not None:
                        rtcp_task.cancel()
                        with suppress(asyncio.CancelledError):
                            await rtcp_task
            finally:
                if self._shared_session is not None:
                    self._shared_session.set_media_stream_active(False)
                if audio_task is not None:
                    audio_task.cancel()
                    with suppress(asyncio.CancelledError):
                        await audio_task
                if audio_transport is not None:
                    with suppress(Exception):
                        audio_transport.close()
                if audio_service is not None:
                    with suppress(Exception):
                        await audio_service.close()
                with suppress(Exception):
                    await display_cls.stop_all_streams(rsd)
                with suppress(Exception):
                    transport.close()

    async def _audio_loop(self, transport, rtcp_dest, local_ssrc: int, remote_ssrc: int) -> None:
        try:
            decoder = PyAvAacEldDecoder()
        except Exception as exc:  # noqa: BLE001
            _log.info("PyAV AAC-ELD decoder unavailable: %s", exc)
            return
        audio_seq = 0
        last_rr = time.monotonic()
        pcm_batch = bytearray()
        batch_target = 1920 * 4  # ~40ms (4 AAC-ELD frames) to cut Socket.IO emit rate 4x
        while not self._stop.is_set():
            now = time.monotonic()
            if rtcp_dest and local_ssrc and remote_ssrc and audio_seq and (now - last_rr) >= 1.0:
                last_rr = now
                with suppress(Exception):
                    await transport.sendto(
                        build_rtcp_rr(local_ssrc, remote_ssrc, audio_seq), *rtcp_dest
                    )
            try:
                data = await asyncio.wait_for(transport.recv(), timeout=0.5)
            except asyncio.TimeoutError:
                if pcm_batch:
                    self._enqueue_audio(bytes(pcm_batch))
                    pcm_batch.clear()
                continue
            except (OSError, RuntimeError, EOFError, ConnectionError):
                return
            if len(data) < 12:
                continue
            pt = data[1] & 0x7F
            if 64 <= pt <= 95:
                continue
            cc = data[0] & 0x0F
            header_len = 12 + cc * 4
            if data[0] & 0x10 and header_len + 4 <= len(data):
                ext_len = int.from_bytes(data[header_len + 2 : header_len + 4], "big")
                header_len += 4 + ext_len * 4
            if header_len >= len(data):
                continue
            seq = int.from_bytes(data[2:4], "big")
            audio_seq = extend_seq(audio_seq, seq)
            pcm = decoder.decode(data[header_len:])
            if not pcm:
                continue
            pcm_batch.extend(pcm)
            if len(pcm_batch) >= batch_target:
                self._enqueue_audio(bytes(pcm_batch))
                pcm_batch.clear()

    def _enqueue_audio(self, pcm: bytes) -> None:
        if self._audio_queue.full():
            with suppress(Empty):
                self._audio_queue.get_nowait()
        with suppress(Full):
            self._audio_queue.put_nowait(pcm)

    async def _rtcp_loop(self, transport, dest, local_ssrc: int, remote_ssrc: int) -> None:
        while not self._stop.is_set():
            await asyncio.sleep(1.0)
            if self._stop.is_set():
                return
            seq = self._highest_seq
            if not seq:
                continue
            target_ssrc = self._main_ssrc or remote_ssrc
            with suppress(Exception):
                await transport.sendto(build_rtcp_rr(local_ssrc, target_ssrc, seq), *dest)

    async def _recv_loop(self, transport, rtcp_dest, local_ssrc: int, remote_ssrc: int) -> None:
        from pymobiledevice3.remote.core_device.screen_stream import (
            depacketize_hevc,
            hevc_codec_string_from_sps,
            hevc_decoder_configuration_record,
        )

        fu = bytearray()
        current: list[bytes] = []
        au_key = False
        au_corrupt = False
        reset_next_key = False
        last_seq: Optional[int] = None
        vps = sps = pps = None
        picker = SsrcPicker()
        self._highest_seq = 0
        self._main_ssrc = None
        now = time.monotonic()
        last_packet_at = now
        last_frame_at = now
        last_pli_at = 0.0
        silence_probed = False
        main_packets_since_frame = 0

        while not self._stop.is_set():
            if self._key_event is not None and self._key_event.is_set():
                self._key_event.clear()
                self._want_key = True
                reset_next_key = True

            now = time.monotonic()
            if self._want_key and (now - last_pli_at) >= _PLI_RETRY_INTERVAL:
                last_pli_at = now
                target_ssrc = self._main_ssrc or remote_ssrc
                await self._send_pli(transport, rtcp_dest, local_ssrc, target_ssrc)

            try:
                data = await asyncio.wait_for(transport.recv(), timeout=_RECV_POLL_TIMEOUT)
            except asyncio.TimeoutError:
                silent_for = time.monotonic() - last_packet_at
                if silent_for > _SILENCE_TIMEOUT and not silence_probed:
                    # Static screen may pause RTP; probe with PLI before failing.
                    silence_probed = True
                    self._want_key = True
                    target_ssrc = self._main_ssrc or remote_ssrc
                    await self._send_pli(transport, rtcp_dest, local_ssrc, target_ssrc)
                elif silent_for > (_SILENCE_TIMEOUT * 2.0):
                    self._fail(RuntimeError("HEVC stream silent: device stopped sending frames"))
                    return
                continue
            except Exception as exc:  # noqa: BLE001
                self._fail(exc)
                return

            now = time.monotonic()
            last_packet_at = now
            silence_probed = False
            if len(data) < 12:
                continue
            pt = data[1] & 0x7F
            if 64 <= pt <= 95:
                continue
            marker = bool((data[1] >> 7) & 1)
            cc = data[0] & 0x0F
            header_len = 12 + cc * 4
            if data[0] & 0x10 and header_len + 4 <= len(data):
                ext_len = int.from_bytes(data[header_len + 2 : header_len + 4], "big")
                header_len += 4 + ext_len * 4
            if header_len > len(data):
                continue

            seq = int.from_bytes(data[2:4], "big")
            ssrc = int.from_bytes(data[8:12], "big")
            payload = data[header_len:]
            picked = picker.push(ssrc, (seq, payload, marker))
            if picked is None:
                continue
            fresh, batch = picked
            if fresh:
                _log.info("hevc %s locked onto RTP SSRC %08x", self.udid[:8], ssrc)
                self._main_ssrc = ssrc
                self._highest_seq = 0
                fu.clear()
                current = []
                au_key = False
                au_corrupt = False
                last_seq = None

            for pkt_seq, pkt_payload, pkt_marker in batch:
                main_packets_since_frame += 1
                self._highest_seq = extend_seq(self._highest_seq, pkt_seq)
                if last_seq is not None and pkt_seq != ((last_seq + 1) & 0xFFFF):
                    forward = ((pkt_seq - last_seq) & 0xFFFF) < 0x8000
                    if forward:
                        fu.clear()
                        au_corrupt = True
                        reset_next_key = True
                        self._want_key = True
                        last_pli_at = now
                        target_ssrc = self._main_ssrc or remote_ssrc
                        await self._send_pli(transport, rtcp_dest, local_ssrc, target_ssrc)
                if last_seq is None or ((pkt_seq - last_seq) & 0xFFFF) < 0x8000:
                    last_seq = pkt_seq
                nals: list[bytes] = []
                depacketize_hevc(pkt_payload, fu, nals)
                for nal in nals:
                    if not nal:
                        continue
                    nt = (nal[0] >> 1) & 0x3F
                    if nt == 32:
                        vps = nal
                    elif nt == 33:
                        sps = nal
                        if self._codec_string is None:
                            with suppress(Exception):
                                self._codec_string = hevc_codec_string_from_sps(nal)
                    elif nt == 34:
                        pps = nal
                    if nt in (19, 20, 21):
                        au_key = True
                    current.append(nal)
                if not pkt_marker:
                    continue
                if au_corrupt or not current:
                    current = []
                    au_key = False
                    au_corrupt = False
                    continue
                if vps and sps and pps and self._description is None and self._codec_string:
                    with suppress(Exception):
                        self._description = hevc_decoder_configuration_record(vps, sps, pps)
                reset = bool(au_key and reset_next_key)
                if au_key:
                    self._want_key = False
                    if reset:
                        reset_next_key = False
                last_frame_at = now
                main_packets_since_frame = 0
                packet = EncodedPacket(
                    codec="hevc",
                    keyframe=au_key,
                    reset=reset,
                    data=frame_access_unit(current, key=au_key, reset=reset),
                    codec_string=self._codec_string,
                    description=self._description,
                )
                current = []
                au_key = False
                self._enqueue(packet)
                if packet.keyframe and packet.description and packet.codec_string:
                    self._ready.set()

            if main_packets_since_frame > 0 and (now - last_frame_at) > _STALL_TIMEOUT:
                _log.warning(
                    "hevc %s packets arriving but no frame for %.1fs; resetting depacketizer",
                    self.udid[:8],
                    now - last_frame_at,
                )
                last_frame_at = now
                main_packets_since_frame = 0
                fu.clear()
                current = []
                au_key = False
                au_corrupt = False
                reset_next_key = True
                self._want_key = True

    def _arm_resync(self) -> None:
        """A dropped delta leaves a gap. Ask the phone for a key and mark it reset."""
        self._want_key = True
        if self._key_event is not None:
            self._key_event.set()

    def _enqueue(self, packet: EncodedPacket) -> None:
        # A full queue means the browser fell behind. This phone may not emit
        # another key for seconds, so a dropped delta must request one. The
        # next key is framed as a decoder reset.
        if self._queue.full():
            if not packet.keyframe:
                self._arm_resync()
                return
            with suppress(Empty):
                self._queue.get_nowait()
            packet = _mark_reset(packet)
        try:
            self._queue.put_nowait(packet)
        except Full:
            self._arm_resync()

    @staticmethod
    async def _send_pli(transport, dest, local_ssrc: int, remote_ssrc: int) -> None:
        if not dest or not local_ssrc or not remote_ssrc:
            return
        with suppress(Exception):
            await transport.sendto(build_rtcp_pli(local_ssrc, remote_ssrc), *dest)


def _mark_reset(packet: EncodedPacket) -> EncodedPacket:
    if not packet.keyframe or packet.reset or len(packet.data) < 5:
        return packet
    data = bytearray(packet.data)
    data[4] = 2
    packet.data = bytes(data)
    packet.reset = True
    return packet
