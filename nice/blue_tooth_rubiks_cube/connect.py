"""connect.py：連接器

做的事：掃描 → 連線 → 訂閱通知 → 送初始化指令 → 收到封包「立刻打時間戳記」交給訊號處理器。
斷線會自動重連。藍牙跑在自己的背景執行緒，不會卡住介面。

解密金鑰要用方塊的 MAC，來源有三個（依序嘗試，哪個讓方塊回應就用哪個）：
  1. 廣播資料裡的製造商資料（cstimer 的主要做法）
  2. 系統回報的位址（Windows / Linux 是 MAC，macOS 是 UUID 不可用）
  3. 由名稱 WCU_MY32_XXXX 推回

用法一（單獨驗證，不需要核心與畫面）：
    python connect.py           即時印出你轉的每一步
    python connect.py --raw     另外印出解密後的原始位元組（對不上時用來除錯）

用法二（給 main.py 用）：
    conn = CubeConnector(on_move=core.on_move)
    conn.start()
    ...
    conn.stop()

需要套件：pip install bleak pycryptodome
"""
from __future__ import annotations

import asyncio
import re
import sys
import threading
import time
from typing import Callable, Optional

from bleak import BleakClient, BleakScanner

from processer import (
    NOTIFY_UUID, OP_INFO, OP_POWER, OP_STATUS, WRITE_UUID,
    SignalProcessor, mac_from_name,
)

NAME_PREFIX = "WCU_MY32"
_MAC_RE = re.compile(r"[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}")


def mac_from_adv(adv) -> list[str]:
    """製造商資料的最後 6 個位元組，反過來就是 MAC（與 cstimer 相同）。"""
    out = []
    for data in (getattr(adv, "manufacturer_data", None) or {}).values():
        data = bytes(data)
        if len(data) >= 6:
            out.append(":".join(f"{b:02X}" for b in reversed(data[-6:])))
    return out


def candidate_macs(device, adv=None) -> list[str]:
    """回傳所有可能的 MAC（去重、保持優先順序）。"""
    cands = mac_from_adv(adv)
    if _MAC_RE.fullmatch(device.address or ""):
        cands.append(device.address.upper())
    by_name = mac_from_name(device.name or "")
    if by_name:
        cands.append(by_name)
    seen, out = set(), []
    for m in cands:
        if m not in seen:
            seen.add(m)
            out.append(m)
    return out


def _describe_adv(adv) -> str:
    mfr = getattr(adv, "manufacturer_data", None) or {}
    if not mfr:
        return "（沒有製造商資料）"
    return "、".join(f"公司碼 0x{cid:04x} 資料 {bytes(d).hex(' ')}" for cid, d in mfr.items())


class CubeConnector:
    def __init__(
        self,
        on_move: Callable[[str, float], None],
        on_battery: Optional[Callable[[int], None]] = None,
        log: Callable[[str], None] = print,
        name_prefix: str = NAME_PREFIX,
        scan_timeout: float = 10.0,
        retry_delay: float = 2.0,
        init_attempts: int = 2,
        init_wait: float = 1.5,
        debug_raw: bool = False,
    ):
        self._on_move = on_move
        self._on_battery = on_battery
        self._log = log
        self._name_prefix = name_prefix
        self._scan_timeout = scan_timeout
        self._retry_delay = retry_delay
        self._init_attempts = init_attempts
        self._init_wait = init_wait
        self._debug_raw = debug_raw

        self.status = "idle"   # idle / scanning / connecting / connected / disconnected
        self.processor: Optional[SignalProcessor] = None
        self._mac: Optional[str] = None
        self._rx_count = 0
        self._rx_samples: list[bytes] = []
        self._thread: Optional[threading.Thread] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._stop_event: Optional[asyncio.Event] = None

    # ───────── 對外 ─────────

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._thread_main, daemon=True, name="cube-ble")
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        if self._loop and self._stop_event:
            self._loop.call_soon_threadsafe(self._stop_event.set)
        if self._thread:
            self._thread.join(timeout)

    # ───────── 背景執行緒 ─────────

    def _set_status(self, status: str) -> None:
        if status != self.status:
            self.status = status
            self._log(f"[連線] {status}")

    def _thread_main(self) -> None:
        asyncio.run(self._run())

    async def _run(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._stop_event = asyncio.Event()
        while not self._stop_event.is_set():
            try:
                await self._session()
            except Exception as e:                      # 任何錯誤都不讓執行緒死掉，稍後重試
                self._log(f"[連線] 錯誤：{type(e).__name__}: {e}")
            if self._stop_event.is_set():
                break
            self._set_status("disconnected")
            try:
                await asyncio.wait_for(self._stop_event.wait(), self._retry_delay)
            except asyncio.TimeoutError:
                pass
        self._set_status("idle")

    async def _scan(self):
        found = {}

        def match(device, adv) -> bool:
            if (device.name or "").startswith(self._name_prefix):
                found["adv"] = adv
                return True
            return False

        device = await BleakScanner.find_device_by_filter(match, timeout=self._scan_timeout)
        return device, found.get("adv")

    async def _session(self) -> None:
        self._set_status("scanning")
        device, adv = await self._scan()
        if device is None:
            self._log("[連線] 找不到方塊：請轉動方塊喚醒它，並確認手機 App 沒有連著")
            return

        cands = candidate_macs(device, adv)
        self._log(f"[連線] 找到 {device.name}，系統位址 {device.address}")
        self._log(f"[診斷] 廣播資料：{_describe_adv(adv)}")
        if not cands:
            raise RuntimeError("拿不到任何可用的 MAC（macOS 不提供 MAC，且名稱格式不符）")
        self._log(f"[診斷] 候選 MAC（依序嘗試）：{cands}")
        if self._mac in cands:                          # 重連時，上次成功的排第一
            cands.remove(self._mac)
            cands.insert(0, self._mac)

        loop = asyncio.get_running_loop()
        disconnected = asyncio.Event()

        def on_disconnect(_client) -> None:
            loop.call_soon_threadsafe(disconnected.set)

        self._set_status("connecting")
        async with BleakClient(device, disconnected_callback=on_disconnect) as client:
            await client.start_notify(NOTIFY_UUID, self._handle_notify)

            for mac in cands:
                self._use_mac(mac)
                if await self._init_cube(client):
                    self._log(f"[連線] 使用 MAC {mac}")
                    break
                self._log_rx_diagnostic(mac)
            else:
                raise RuntimeError(f"方塊沒有回應初始化指令（已試過 {cands}）；"
                                   "可能是 MAC 不對、方塊被其他裝置連著，或協定不同")
            self._set_status("connected")

            waiters = [
                asyncio.ensure_future(disconnected.wait()),
                asyncio.ensure_future(self._stop_event.wait()),
            ]
            _, pending = await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
            for w in pending:
                w.cancel()
        if not self._stop_event.is_set():
            self._log("[連線] 連線中斷，準備重連")

    def _use_mac(self, mac: str) -> None:
        """換用某個候選 MAC。同一顆重連時沿用處理器，才能補回斷線期間的步。"""
        if self.processor is None or self._mac != mac:
            self._mac = mac
            self.processor = SignalProcessor(mac, self._on_move, self._on_battery)
            if self._debug_raw:
                self.processor.on_plain = lambda b: self._log(f"[原始] {b.hex(' ')}")
        self._rx_count = 0
        self._rx_samples = []

    def _handle_notify(self, _characteristic, data: bytearray) -> None:
        t = time.perf_counter()          # 第一件事：打時間戳記，之後的處理延遲不會影響它
        raw = bytes(data)
        self._rx_count += 1
        if len(self._rx_samples) < 3:
            self._rx_samples.append(raw)
        try:
            self.processor.feed(raw, t)
        except Exception as e:
            self._log(f"[處理器] 封包處理失敗：{type(e).__name__}: {e}")

    async def _write(self, client, opcode: int) -> None:
        data = self.processor.build_request(opcode)
        try:
            await client.write_gatt_char(WRITE_UUID, data, response=True)
        except Exception:
            await client.write_gatt_char(WRITE_UUID, data, response=False)

    async def _init_cube(self, client) -> bool:
        """照 cstimer 的順序送「硬體資訊」「狀態」「電量」。
        狀態封包回來，處理器就知道轉動計數器的起點。"""
        for op in (OP_INFO, OP_STATUS, OP_POWER):
            await self._write(client, op)
        for attempt in range(self._init_attempts):
            end = time.monotonic() + self._init_wait
            while time.monotonic() < end:
                if self.processor.initialized:
                    return True
                await asyncio.sleep(0.05)
            if attempt < self._init_attempts - 1:
                await self._write(client, OP_STATUS)     # 再要一次
        return self.processor.initialized

    def _log_rx_diagnostic(self, mac: str) -> None:
        if self._rx_count == 0:
            self._log(f"[診斷] MAC {mac}：沒有收到任何封包（方塊多半沒聽懂指令，通常是金鑰/MAC 不對）")
            return
        first = self._rx_samples[0]
        try:
            plain = self.processor.codec.decode(first).hex(" ")
        except Exception:
            plain = "（解不出來）"
        self._log(f"[診斷] MAC {mac}：收到 {self._rx_count} 個封包，但不是預期的狀態封包")
        self._log(f"[診斷]   第一個封包 密文 {first.hex(' ')}")
        self._log(f"[診斷]   用此 MAC 解密後 {plain}")


# ───────────────────── 單獨驗證用 ─────────────────────

def _demo() -> None:
    last = {"t": None}

    def on_move(move: str, t: float) -> None:
        gap = None if last["t"] is None else t - last["t"]
        last["t"] = t
        tag = "" if gap is None else f"  間隔 {gap:6.3f}s" + ("  ← 停頓" if gap >= 1.0 else "")
        print(f"  {move:<3} t={t:10.3f}{tag}")

    conn = CubeConnector(
        on_move=on_move,
        on_battery=lambda b: print(f"  電量 {b}%"),
        debug_raw="--raw" in sys.argv,
    )
    print("轉動方塊看看（Ctrl+C 結束）")
    conn.start()
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        conn.stop()


if __name__ == "__main__":
    _demo()