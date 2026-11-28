"""processer.py：訊號處理器

輸入：連接器交來的「原始封包 bytes」＋「收到當下的電腦時間（秒）」
輸出：呼叫 on_move(步法, 時間秒)，例如 on_move("R'", 1234.567)

做的事：
  1. 解密（AES-128，金鑰與 IV 由方塊的 MAC 位址推導）
  2. 解析封包（轉動 / 狀態 / 電量）
  3. 補回遺失的轉動（藍牙封包可能掉，方塊每包附帶最近 5 步與計數器）
  4. 時間：用方塊自己回報的「步與步之間的毫秒數」累加，比電腦收到的時間準

協定與金鑰常數取自開源專案 cstimer（moyu32cube.js，GPLv3）。
需要套件：pip install pycryptodome
"""
from __future__ import annotations

import re
from typing import Callable, Optional

from Crypto.Cipher import AES

# ───────────── 協定常數 ─────────────

SERVICE_UUID = "0783b03e-7735-b5a0-1760-a305d2795cb0"
NOTIFY_UUID = "0783b03e-7735-b5a0-1760-a305d2795cb1"   # 方塊 → 電腦
WRITE_UUID = "0783b03e-7735-b5a0-1760-a305d2795cb2"    # 電腦 → 方塊

OP_INFO, OP_STATUS, OP_POWER, OP_MOVE = 161, 163, 164, 165

_BASE_KEY = [21, 119, 58, 92, 103, 14, 45, 31, 23, 103, 42, 19, 155, 103, 82, 87]
_BASE_IV = [17, 35, 38, 37, 134, 42, 44, 59, 85, 6, 127, 49, 126, 103, 33, 87]

_FACES = "FBUDLR"          # 轉動碼 m：面 = _FACES[m >> 1]，m & 1 為 1 代表逆時針
_RESYNC_SECONDS = 2.0      # 方塊時鐘與電腦時鐘差超過這麼多就重新對齊


def mac_from_name(name: str) -> Optional[str]:
    """WCU_MY32_A684 → CF:30:16:00:A6:84（拿不到真正 MAC 時的備案）。"""
    m = re.fullmatch(r"WCU_MY32_([0-9A-Fa-f]{2})([0-9A-Fa-f]{2})", name.strip())
    return f"CF:30:16:00:{m.group(1).upper()}:{m.group(2).upper()}" if m else None


# ───────────── 加解密 ─────────────

class MoyuCodec:
    def __init__(self, mac: str):
        parts = mac.strip().split(":")
        if len(parts) != 6:
            raise ValueError(f"MAC 格式不對：{mac!r}（應為 AA:BB:CC:DD:EE:FF）")
        value = [int(p, 16) for p in parts]
        key, iv = list(_BASE_KEY), list(_BASE_IV)
        for i in range(6):                       # 只有前 6 個位元組混入 MAC（反向），且是 mod 255
            key[i] = (key[i] + value[5 - i]) % 255
            iv[i] = (iv[i] + value[5 - i]) % 255
        self._iv = bytes(iv)
        self._aes = AES.new(bytes(key), AES.MODE_ECB)

    def _xor_iv(self, block: bytes) -> bytes:
        return bytes(b ^ v for b, v in zip(block, self._iv))

    def decode(self, data: bytes) -> bytes:
        """先解最後 16 位元組，再解最前 16 位元組（20 位元組的封包兩段會重疊）。"""
        ret = bytearray(data)
        if len(ret) < 16:
            raise ValueError("封包太短")
        if len(ret) > 16:
            off = len(ret) - 16
            ret[off:] = self._xor_iv(self._aes.decrypt(bytes(ret[off:])))
        ret[:16] = self._xor_iv(self._aes.decrypt(bytes(ret[:16])))
        return bytes(ret)

    def encode(self, data: bytes) -> bytes:
        """decode 的反向（用來送指令給方塊，也用於測試）。"""
        ret = bytearray(data)
        if len(ret) < 16:
            raise ValueError("封包太短")
        ret[:16] = self._aes.encrypt(self._xor_iv(bytes(ret[:16])))
        if len(ret) > 16:
            off = len(ret) - 16
            ret[off:] = self._aes.encrypt(self._xor_iv(bytes(ret[off:])))
        return bytes(ret)


# ───────────── 訊號處理器 ─────────────

class SignalProcessor:
    def __init__(
        self,
        mac: str,
        on_move: Callable[[str, float], None],
        on_battery: Optional[Callable[[int], None]] = None,
    ):
        self.codec = MoyuCodec(mac)
        self._on_move = on_move
        self._on_battery = on_battery
        self.battery: Optional[int] = None

        self._prev_cnt: Optional[int] = None   # None = 還沒收到狀態封包，尚未初始化
        self._dev_t: Optional[float] = None    # 最後一步在「電腦時間軸」上的時間
        self._lag = 0.0                        # 封包到達電腦通常比動作晚多久
        self.dropped_packets = 0               # 解析不了而丟掉的封包數（除錯用）
        self.lost_moves = 0                    # 掉包超過 5 步、補不回來的步數
        self.on_plain: Optional[Callable[[bytes], None]] = None   # 除錯用：收到解密後的原始位元組

    # ───── 給連接器用 ─────

    @property
    def initialized(self) -> bool:
        """收到狀態封包、知道轉動計數器的起點後，才開始處理轉動。"""
        return self._prev_cnt is not None

    def build_request(self, opcode: int) -> bytes:
        """產生要寫進 WRITE_UUID 的指令（已加密）。連線後請送 OP_STATUS 與 OP_POWER。"""
        req = bytearray(20)
        req[0] = opcode
        return self.codec.encode(bytes(req))

    def feed(self, data: bytes, local_time: float) -> None:
        """連接器收到通知時呼叫。local_time 請在收到的當下立刻取得（time.perf_counter()）。"""
        if len(data) < 16:
            self.dropped_packets += 1
            return
        plain = self.codec.decode(bytes(data))
        if self.on_plain:
            self.on_plain(plain)
        bits = "".join(f"{b:08b}" for b in plain)
        op = plain[0]
        if op == OP_STATUS:
            self._handle_status(bits)
        elif op == OP_POWER:
            self.battery = int(bits[8:16], 2)
            if self._on_battery:
                self._on_battery(self.battery)
        elif op == OP_MOVE:
            self._handle_move(bits, local_time)
        # 其他封包（硬體資訊、陀螺儀）用不到

    # ───── 內部 ─────

    def _handle_status(self, bits: str) -> None:
        if self._prev_cnt is None:
            self._prev_cnt = int(bits[152:160], 2)

    def _handle_move(self, bits: str, local_time: float) -> None:
        cnt = int(bits[88:96], 2)
        if self._prev_cnt is None or cnt == self._prev_cnt:
            return                                   # 尚未初始化，或重複的封包

        moves, offsets = [], []                      # index 0 = 最新一步
        for i in range(5):
            m = int(bits[96 + i * 5: 101 + i * 5], 2)
            if m >= 12:
                self.dropped_packets += 1
                return                               # 無效的轉動碼，整包丟掉
            moves.append(_FACES[m >> 1] + ("'" if m & 1 else ""))
            offsets.append(int(bits[8 + i * 16: 24 + i * 16], 2) / 1000.0)

        diff = (cnt - self._prev_cnt) & 0xFF
        self._prev_cnt = cnt
        if diff > 5:
            self.lost_moves += diff - 5
            diff = 5
        order = range(diff - 1, -1, -1)              # 由舊到新
        total = sum(offsets[i] for i in order)

        # 把方塊的毫秒間隔接到電腦時間軸上
        if self._dev_t is None:
            self._dev_t = local_time - total
            self._lag = 0.0
        else:
            predicted = self._dev_t + self._lag + total
            if abs(local_time - predicted) > _RESYNC_SECONDS:
                self._dev_t += local_time - predicted

        for i in order:
            self._dev_t += offsets[i]
            self._on_move(moves[i], self._dev_t)
        self._lag = local_time - self._dev_t
