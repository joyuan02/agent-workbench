"""Bound wire bytes before decoding or waiting for an SSE newline."""

from workbench.errors import DomainError
from workbench.policies import MAX_FRAME_BYTES, MAX_WIRE_BYTES


async def bounded_lines(response):
    buffer = bytearray()
    received = 0
    async for chunk in response.aiter_bytes():
        received += len(chunk)
        if received > MAX_WIRE_BYTES:
            raise DomainError("provider_response_limit", "模型传输超过平台 64 MiB 上限")
        buffer.extend(chunk)
        while True:
            position = buffer.find(b"\n")
            if position < 0:
                break
            if position > MAX_FRAME_BYTES:
                raise DomainError("provider_frame_limit", "单帧超过平台 16 MiB 上限")
            line = bytes(buffer[:position]).rstrip(b"\r")
            del buffer[: position + 1]
            yield line.decode("utf-8")
        if len(buffer) > MAX_FRAME_BYTES:
            raise DomainError("provider_frame_limit", "单帧超过平台 16 MiB 上限")
    if buffer:
        yield bytes(buffer).rstrip(b"\r").decode("utf-8")
