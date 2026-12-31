from __future__ import annotations

import asyncio
import struct
import time
from dataclasses import dataclass
from datetime import datetime

from bleak import BleakClient


ML_READ = "6a4e2811-667b-11e3-949a-0800200c9a66"
ML_WRITE = "6a4e2821-667b-11e3-949a-0800200c9a66"
DEDICATED_READ = "6a4ecd28-667b-11e3-949a-0800200c9a66"
CLIENT_ID = 1
SERVICE_GFDI = 0x0001
SERVICE_REGISTRATION = 0x0004
SERVICE_KEEP_ALIVE = 0x0016
TYPE_RESPONSE = 5000
TYPE_UPLOAD_REQUEST = 5003
TYPE_FILE_TRANSFER_DATA = 5004
TYPE_CREATE_FILE = 5005
TYPE_DEVICE_INFORMATION = 5024
TYPE_SYSTEM_EVENT = 5030
TYPE_NOTIFICATION_SUBSCRIPTION = 5036
TYPE_CONFIGURATION = 5050
TYPE_CURRENT_TIME_REQUEST = 5052
TYPE_AUTH_NEGOTIATION = 5101
GARMIN_EPOCH_UNIX = 631065600
CHUNK_SIZE = 340
CRC_TABLE = (
    0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
    0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400,
)


@dataclass(frozen=True)
class BluetoothUploadResult:
    address: str
    bytes_written: int
    item_notification_seen: bool


def crc16(data: bytes, initial: int = 0) -> int:
    crc = initial
    for byte in data:
        crc = ((crc >> 4) & 0x0FFF) ^ CRC_TABLE[crc & 0x0F]
        crc ^= CRC_TABLE[byte & 0x0F]
        crc = ((crc >> 4) & 0x0FFF) ^ CRC_TABLE[crc & 0x0F]
        crc ^= CRC_TABLE[(byte >> 4) & 0x0F]
    return crc & 0xFFFF


def cobs_encode(data: bytes) -> bytes:
    out = bytearray(b"\x00")
    index = 0
    while index < len(data):
        start = index
        while index < len(data) and data[index] != 0:
            index += 1
        block = data[start:index]
        while len(block) >= 0xFE:
            out.append(0xFF)
            out.extend(block[:0xFE])
            block = block[0xFE:]
        out.append(len(block) + 1)
        out.extend(block)
        if index < len(data):
            index += 1
    if data and data[-1] == 0:
        out.append(1)
    out.append(0)
    return bytes(out)


def cobs_decode(data: bytes) -> bytes:
    if len(data) < 2 or data[0] != 0 or data[-1] != 0:
        return b""
    body, out, index = data[1:-1], bytearray(), 0
    while index < len(body):
        code = body[index]
        index += 1
        size = code - 1
        out.extend(body[index:index + size])
        index += size
        if code != 0xFF and index < len(body):
            out.append(0)
    return bytes(out)


def gfdi_build(message_type: int, payload: bytes = b"", seq: int | None = None) -> bytes:
    type_word = message_type if seq is None else 0x8000 | ((seq & 0x1F) << 8) | ((message_type - 5000) & 0xFF)
    frame = struct.pack("<HH", 6 + len(payload), type_word) + payload
    return frame + struct.pack("<H", crc16(frame))


def gfdi_parse(data: bytes) -> tuple[int, int | None, bytes] | None:
    if len(data) < 6 or struct.unpack_from("<H", data)[0] != len(data):
        return None
    if crc16(data[:-2]) != struct.unpack_from("<H", data, len(data) - 2)[0]:
        return None
    raw_type = struct.unpack_from("<H", data, 2)[0]
    if raw_type & 0x8000:
        return (raw_type & 0xFF) + 5000, (raw_type >> 8) & 0x1F, data[4:-2]
    return raw_type, None, data[4:-2]


def _response(original_type: int, status: int, data: bytes = b"", seq: int | None = None) -> bytes:
    return gfdi_build(TYPE_RESPONSE, struct.pack("<HB", original_type, status) + data, seq)


class _Uploader:
    def __init__(self, client: BleakClient, fit: bytes) -> None:
        self.client, self.fit = client, fit
        self.incoming: asyncio.Queue[tuple[str, bytes]] = asyncio.Queue()
        self.gfdi_handle: int | None = None
        self.registration_handle: int | None = None
        self.buffer = bytearray()
        self.ready_at: float | None = None
        self.nudge_at: float | None = None
        self.fallback_at: float | None = None
        self.nudged = self.started = self.finished = False
        self.last_rx = self.last_progress = time.monotonic()
        self.stage, self.offset, self.crc_seed = "connect", 0, 0
        self.item_notification_seen = False

    async def _packet(self, data: bytes) -> None:
        if len(data) > 20:
            raise RuntimeError("BLE packet exceeds negotiated write size")
        await self.client.write_gatt_char(ML_WRITE, data, response=False)
        await asyncio.sleep(0.035)

    async def _gfdi(self, message: bytes) -> None:
        if self.gfdi_handle is None:
            raise RuntimeError("GFDI service is unavailable")
        encoded = cobs_encode(message)
        for pos in range(0, len(encoded), 19):
            await self._packet(bytes((self.gfdi_handle,)) + encoded[pos:pos + 19])

    async def _control(self, payload: bytes) -> None:
        if len(payload) < 10 or struct.unpack_from("<Q", payload, 1)[0] != CLIENT_ID:
            return
        if payload[0] == 6:
            await asyncio.sleep(0.4)
            for service in (SERVICE_GFDI, SERVICE_REGISTRATION, SERVICE_KEEP_ALIVE):
                await self._packet(struct.pack("<BBQHB", 0, 0, CLIENT_ID, service, 0))
            return
        if payload[0] != 1 or len(payload) < 13:
            return
        service, status, raw_handle = struct.unpack_from("<HBB", payload, 9)
        reliable = payload[13] != 0 if len(payload) >= 14 else bool(raw_handle & 0x80)
        if status:
            raise RuntimeError(f"Watch rejected service 0x{service:04x}: {status}")
        if reliable:
            raise RuntimeError("This watch selected an unsupported reliable GFDI mode")
        handle = raw_handle & 0x07
        if service == SERVICE_GFDI:
            self.gfdi_handle = handle
            now = time.monotonic()
            self.nudge_at, self.fallback_at = now + 0.3, now + 12
        elif service == SERVICE_REGISTRATION:
            self.registration_handle = handle
            for query in (0, 2, 3):
                await self._packet(bytes((handle, query)))

    async def _frame(self, message_type: int, seq: int | None, payload: bytes) -> None:
        self.last_rx = time.monotonic()
        if message_type == TYPE_DEVICE_INFORMATION:
            protocol = struct.unpack_from("<H", payload)[0] if len(payload) >= 2 else 0
            body = struct.pack("<HHIHH", 0x96 if protocol >= 0x96 else 0x71, 0xFFFF, 0xFFFFFFFF, 1, 0xFFFF)
            for value in ("Gym Target Linux", "Gym Target", "Laptop"):
                raw = value.encode()
                body += bytes((len(raw),)) + raw
            await self._gfdi(_response(message_type, 0, body + b"\x01", seq))
        elif message_type == TYPE_CONFIGURATION and payload:
            await self._gfdi(gfdi_build(message_type, payload[:payload[0] + 1], seq))
        elif message_type == TYPE_AUTH_NEGOTIATION:
            await self._gfdi(_response(message_type, 0, b"\x00" * 5, seq))
        elif message_type == TYPE_CURRENT_TIME_REQUEST:
            reference = struct.unpack_from("<I", payload + b"\x00" * 4)[0]
            offset = int(datetime.now().astimezone().utcoffset().total_seconds())
            body = struct.pack("<IIiII", reference, int(time.time()) - GARMIN_EPOCH_UNIX, offset, 0, 0)
            await self._gfdi(_response(message_type, 0, body, seq))
        elif message_type == TYPE_NOTIFICATION_SUBSCRIPTION:
            enabled = payload[0] if payload else 0
            unknown = payload[1] if len(payload) > 1 else 0
            await self._gfdi(_response(message_type, 0, bytes((0, enabled, unknown)), seq))
            self.ready_at = time.monotonic() + 2
        elif message_type == TYPE_RESPONSE:
            await self._upload_response(payload)
        elif message_type in (5043, 5044, 5057) and b"FIT_TYPE_5" in payload:
            self.item_notification_seen = True

    async def _upload_response(self, payload: bytes) -> None:
        if len(payload) < 3:
            return
        original, status = struct.unpack_from("<HB", payload)
        data = payload[3:]
        if original not in (TYPE_CREATE_FILE, TYPE_UPLOAD_REQUEST, TYPE_FILE_TRANSFER_DATA):
            return
        if status:
            raise RuntimeError(f"Watch rejected GFDI request {original}: {status}")
        self.last_progress = time.monotonic()
        if original == TYPE_CREATE_FILE:
            if self.stage != "create" or len(data) < 7 or data[0]:
                raise RuntimeError("Watch refused CREATE_FILE")
            self.stage = "upload"
            file_index = struct.unpack_from("<H", data, 1)[0]
            await self._gfdi(gfdi_build(TYPE_UPLOAD_REQUEST, struct.pack("<HIIH", file_index, len(self.fit), 0, 0)))
        elif original == TYPE_UPLOAD_REQUEST:
            if self.stage != "upload" or len(data) < 11 or data[0]:
                raise RuntimeError("Watch refused UPLOAD_REQUEST")
            self.offset = struct.unpack_from("<I", data, 1)[0]
            self.crc_seed = struct.unpack_from("<H", data, 9)[0]
            self.stage = "data"
            await self._next_chunk()
        else:
            if self.stage != "data" or len(data) < 5 or data[0]:
                raise RuntimeError("Watch refused file data")
            self.offset = struct.unpack_from("<I", data, 1)[0]
            if self.offset >= len(self.fit):
                await self._gfdi(gfdi_build(TYPE_SYSTEM_EVENT, b"\x00\x00"))
                self.finished = True
            else:
                await self._next_chunk()

    async def _next_chunk(self) -> None:
        chunk = self.fit[self.offset:self.offset + CHUNK_SIZE]
        running_crc = crc16(self.fit[:self.offset], self.crc_seed)
        running_crc = crc16(chunk, running_crc)
        body = struct.pack("<BHI", 0, running_crc, self.offset) + chunk
        await self._gfdi(gfdi_build(TYPE_FILE_TRANSFER_DATA, body))

    async def _notification(self, source: str, data: bytes) -> None:
        if source == "dedicated" or not data:
            return
        handle, payload = data[0], data[1:]
        if handle == 0:
            await self._control(payload)
        elif handle == self.gfdi_handle:
            self.buffer.extend(payload)
            while self.buffer:
                try:
                    end = self.buffer.index(0, 1)
                except ValueError:
                    break
                encoded = bytes(self.buffer[:end + 1])
                del self.buffer[:end + 1]
                parsed = gfdi_parse(cobs_decode(encoded))
                if parsed:
                    await self._frame(*parsed)

    async def run(self) -> None:
        await self.client.start_notify(ML_READ, lambda _s, d: self.incoming.put_nowait(("ml", bytes(d))))
        try:
            await self.client.start_notify(DEDICATED_READ, lambda _s, d: self.incoming.put_nowait(("dedicated", bytes(d))))
        except Exception:
            pass
        await asyncio.sleep(0.2)
        await self._packet(struct.pack("<BBQH", 0, 5, CLIENT_ID, 0))
        completed_at: float | None = None
        while True:
            now = time.monotonic()
            if self.nudge_at and now >= self.nudge_at and not self.nudged:
                self.nudged = True
                await self._gfdi(gfdi_build(5026, bytes((3, 6, 1, 1, 7, 1, 1, 8, 1, 1))))
                await self._gfdi(gfdi_build(TYPE_SYSTEM_EVENT, b"\x08\x00"))
            ready = (self.ready_at and now >= self.ready_at) or (self.fallback_at and now >= self.fallback_at)
            if ready and now - self.last_rx >= 2 and not self.started:
                self.started, self.stage, self.last_progress = True, "create", now
                body = struct.pack("<IBBHBBHHQ", len(self.fit), 128, 5, 0, 0, 0, 0xFFFF, 0, time.time_ns() & 0x7FFFFFFFFFFFFFFF)
                await self._gfdi(gfdi_build(TYPE_CREATE_FILE, body))
            if self.started and not self.finished and now - self.last_progress > 20:
                raise TimeoutError(f"No watch response during {self.stage}")
            if self.finished:
                completed_at = completed_at or now
                if now - completed_at >= 3:
                    return
            try:
                await self._notification(*await asyncio.wait_for(self.incoming.get(), 0.25))
            except asyncio.TimeoutError:
                pass


async def upload_fit(address: str, payload: bytes) -> BluetoothUploadResult:
    async with BleakClient(address, timeout=25) as client:
        uploader = _Uploader(client, payload)
        await uploader.run()
        return BluetoothUploadResult(address, len(payload), uploader.item_notification_seen)


def upload_fit_sync(address: str, payload: bytes) -> BluetoothUploadResult:
    return asyncio.run(upload_fit(address, payload))
