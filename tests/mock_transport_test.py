"""用假 BLE client 验证分片发送与流控（不连接真实设备）。"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import stub_import_check as stub  # noqa: E402

for name in stub.STUB_ROOTS:
    stub._module(name)

import types  # noqa: E402

package = types.ModuleType("paper_printer")
package.__path__ = [str(HERE.parent / "custom_components" / "paper_printer")]
sys.modules["paper_printer"] = package

from paper_printer import protocol as P  # noqa: E402
from paper_printer import transport as T  # noqa: E402


class FakeClient:
    is_connected = True

    def __init__(self) -> None:
        self.chunks: list[bytes] = []

    async def write_gatt_char(self, char, data, response=True):  # noqa: ARG002
        assert response is True
        self.chunks.append(bytes(data))


def make_transport(chunk: int = 20) -> T.PrinterTransport:
    transport = T.PrinterTransport.__new__(T.PrinterTransport)
    transport._client = FakeClient()
    transport._write_char = object()
    transport._write_response = True
    transport._chunk = chunk
    transport._interval_ms = 0
    transport._flow = asyncio.Event()
    transport._flow.set()
    transport._waiters = {}
    transport._parser = P.FrameParser()
    transport.address = "AA:BB:CC:DD:EE:FF"
    transport.name = "test"
    return transport


async def main() -> int:
    failed = 0

    def check(name: str, ok: bool, detail: str = "") -> None:
        nonlocal failed
        if not ok:
            failed += 1
            print(f"FAIL {name} {detail}")
        else:
            print(f"PASS {name}")

    bitmap = P.Bitmap(width=384, height=4, data=bytearray(384 * 4))
    job = P.build_job([bitmap], mode=P.MODE_IMAGE, quality=3, paper_units=48)

    transport = make_transport()
    await transport._async_write(job)
    chunks = transport._client.chunks  # type: ignore[attr-defined]
    check("分片数量", len(chunks) == (len(job) + 19) // 20, f"{len(chunks)}")
    check("分片大小 <= 20", all(len(c) <= 20 for c in chunks))
    check("字节流完整", b"".join(chunks) == job)

    # 流控：缓冲满时暂停，空后继续
    transport = make_transport()
    transport._flow.clear()
    task = asyncio.create_task(transport._async_write(b"\x01" * 45))
    await asyncio.sleep(0.05)
    check("缓冲满时暂停", not transport._client.chunks)  # type: ignore[attr-defined]
    transport._flow.set()
    await asyncio.wait_for(task, 2)
    check("缓冲空后继续", b"".join(transport._client.chunks) == b"\x01" * 45)  # type: ignore[attr-defined]

    # 大分片（MTU 180 -> 177）
    transport = make_transport(177)
    await transport._async_write(job)
    check("大分片复用的正确性", b"".join(transport._client.chunks) == job)  # type: ignore[attr-defined]

    print()
    print("分片/流控自检通过" if not failed else f"{failed} 项失败")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
