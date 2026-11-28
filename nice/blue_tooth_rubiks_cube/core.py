"""core.py：核心模組

核心只收兩種東西：
  - on_move(步法, 時間)：連線＋訊號處理器告訴它的轉動事件
  - press(絕對時間)    ：介面的「打亂好了」
核心不掃藍牙、不解密、不畫畫面、不讀時鐘。唯一對外的動作是：
每次解完，往 save_path 追加一行 JSON（JSON Lines）。

流程：待機 → 就緒 → 計時中 → （還原）→ 自動回待機，結果保留在 snapshot 裡。

步法記號：U D L R F B（面）、u d l r f b 或 Rw 等（雙層）、
M E S（中層）、x y z（整顆轉動），後面可加 ' 或 2。
每個事件算 1 步（即使帶 2，也算 1 步）。
"""
from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional, Union

PAUSE_THRESHOLD = 0.8   # 相鄰兩步間隔 >= 這個秒數，算一次停頓
_EPS = 1e-9             # 浮點數誤差容許，避免 0.9999999999 被誤判


# ═════════════════════════ 資料約定（核心 → 介面）═════════════════════════

@dataclass
class Result:
    """一次解完的結果。停頓次數與總時長由串列算出，不另存。"""
    seconds: float                                     # 第一步 → 還原，原始精度
    moves: int                                         # 步數（含第一步與還原那一步）
    pauses: list[float] = field(default_factory=list)  # 每次停頓的長度（秒）

    @property
    def pause_count(self) -> int:
        return len(self.pauses)

    @property
    def pause_total(self) -> float:
        return sum(self.pauses)


@dataclass
class Snapshot:
    """核心在某一刻的狀態，介面每次刷新時讀一份。"""
    state: str                       # "standby" | "ready" | "timing"（還原後自動回 standby）
    can_press: bool                  # 「打亂好了」按鈕能不能按
    result: Optional[Result] = None  # 最近一次完成的結果，下次完成前一直保留
    message: str = ""                # 提示，例如「方塊已是還原狀態」「存檔失敗」


# ═══════════════════════════ 虛擬方塊 ═══════════════════════════
# 做法：54 張貼紙，每張記錄 位置(x,y,z)、朝向(法向量)、顏色(出廠時的朝向)。
# 轉動 = 把某幾層的貼紙的位置與朝向一起轉 90 度。
# 座標：x 向右(R)、y 向上(U)、z 向前(F)。

_FACE_LETTER = {
    (0, 1, 0): "U", (1, 0, 0): "R", (0, 0, 1): "F",
    (0, -1, 0): "D", (-1, 0, 0): "L", (0, 0, -1): "B",
}

# 步法 → (旋轉軸, 轉哪幾層, 方向 k)。k=+1 是繞「+軸」右手定則轉 90 度。
_ALL = (-1, 0, 1)
_MOVES = {
    "R": (0, (1,), -1),  "L": (0, (-1,), 1),
    "U": (1, (1,), -1),  "D": (1, (-1,), 1),
    "F": (2, (1,), -1),  "B": (2, (-1,), 1),
    "M": (0, (0,), 1),   "E": (1, (0,), 1),   "S": (2, (0,), -1),   # M 跟 L、E 跟 D、S 跟 F
    "r": (0, (0, 1), -1), "l": (0, (-1, 0), 1),
    "u": (1, (0, 1), -1), "d": (1, (-1, 0), 1),
    "f": (2, (0, 1), -1), "b": (2, (-1, 0), 1),
    "x": (0, _ALL, -1),  "y": (1, _ALL, -1),  "z": (2, _ALL, -1),   # x 跟 R、y 跟 U、z 跟 F
}


def parse_move(move: str) -> tuple[int, tuple[int, ...], int]:
    """把步法字串拆成 (軸, 層, 方向)。看不懂就丟 ValueError。"""
    s = move.strip().replace("’", "'")
    if not s:
        raise ValueError("空的步法")
    base, rest = s[0], s[1:]
    if base in "UDLRFB" and rest.startswith("w"):   # Rw → r
        base, rest = base.lower(), rest[1:]
    if base not in _MOVES or rest not in ("", "'", "2", "2'"):
        raise ValueError(f"看不懂的步法：{move!r}")
    axis, layers, k = _MOVES[base]
    if rest == "'":
        k = -k
    elif rest in ("2", "2'"):
        k = 2
    return axis, layers, k


def _rot(v: tuple[int, int, int], axis: int, k: int) -> tuple[int, int, int]:
    x, y, z = v
    for _ in range(k % 4):
        if axis == 0:
            x, y, z = x, -z, y
        elif axis == 1:
            x, y, z = z, y, -x
        else:
            x, y, z = -y, x, z
    return (x, y, z)


def _facelet_order() -> list[tuple[tuple[int, int, int], tuple[int, int, int]]]:
    """標準 54 字串順序 U R F D L B，每面由左上讀到右下。回傳 [(朝向, 位置), ...]。"""
    out = []
    out += [((0, 1, 0), (x, 1, z)) for z in (-1, 0, 1) for x in (-1, 0, 1)]
    out += [((1, 0, 0), (1, y, z)) for y in (1, 0, -1) for z in (1, 0, -1)]
    out += [((0, 0, 1), (x, y, 1)) for y in (1, 0, -1) for x in (-1, 0, 1)]
    out += [((0, -1, 0), (x, -1, z)) for z in (1, 0, -1) for x in (-1, 0, 1)]
    out += [((-1, 0, 0), (-1, y, z)) for y in (1, 0, -1) for z in (-1, 0, 1)]
    out += [((0, 0, -1), (x, y, -1)) for y in (1, 0, -1) for x in (1, 0, -1)]
    return out


_FACELET_ORDER = _facelet_order()
SOLVED_FACELETS = "".join(c * 9 for c in "URFDLB")


class Cube:
    def __init__(self):
        # [位置, 朝向, 顏色]
        self._stickers = [
            [(x, y, z), n, n]
            for x in _ALL for y in _ALL for z in _ALL
            for n in _FACE_LETTER
            if x * n[0] + y * n[1] + z * n[2] == 1
        ]

    def apply(self, move: str) -> None:
        axis, layers, k = parse_move(move)   # 先解析：看不懂時方塊不會被動到
        for s in self._stickers:
            if s[0][axis] in layers:
                s[0] = _rot(s[0], axis, k)
                s[1] = _rot(s[1], axis, k)

    def is_solved(self) -> bool:
        """每一面的 9 張貼紙同色就算還原（整顆轉動 x y z、中層轉動後仍算還原）。"""
        seen: dict = {}
        for _, normal, color in self._stickers:
            if seen.setdefault(normal, color) != color:
                return False
        return True

    def facelets(self) -> str:
        """54 字元狀態字串（順序 U R F D L B，與 kociemba 相同）。"""
        at = {(pos, n): color for pos, n, color in self._stickers}
        return "".join(_FACE_LETTER[at[(pos, n)]] for n, pos in _FACELET_ORDER)


# ═════════════════════════════ 核心 ═════════════════════════════

class Core:
    def __init__(self, save_path: Optional[str] = None):
        self._lock = threading.RLock()   # 藍牙執行緒與介面執行緒會同時呼叫
        self._save_path = save_path
        self._cube = Cube()
        self._state = "standby"
        self._notice = ""                # 暫時性提示（例如拒絕「打亂好了」）
        self._save_error = ""            # 存檔失敗訊息
        self._last_result: Optional[Result] = None
        self._reset_run()

    def _reset_run(self) -> None:
        self._wall_time: Optional[str] = None
        self._scramble = ""
        self._t0: Optional[float] = None
        self._prev_t: Optional[float] = None
        self._log: list[tuple[str, float]] = []
        self._pauses: list[float] = []

    # ───────── 輸入 1：介面按下「打亂好了」 ─────────
    def press(self, wall_time: Union[datetime, str, None] = None) -> None:
        with self._lock:
            if self._state != "standby":
                return
            if self._cube.is_solved():
                self._notice = "方塊已是還原狀態，請先打亂再按"
                return
            self._reset_run()
            self._scramble = self._cube.facelets()
            if isinstance(wall_time, datetime):
                wall_time = wall_time.isoformat(timespec="seconds")
            self._wall_time = wall_time
            self._notice = ""
            self._save_error = ""
            self._state = "ready"

    # ───────── 輸入 2：轉動事件（連線＋訊號處理器提供） ─────────
    def on_move(self, move: str, t: float) -> None:
        """move：步法字串；t：這一步發生的時間（秒，只用來算差，起點隨意）。
        步法看不懂會丟 ValueError（方塊不會被改動）。"""
        with self._lock:
            self._cube.apply(move)

            if self._state == "standby":
                self._notice = ""
                return

            if self._state == "ready":          # 第一步：開始計時
                self._state = "timing"
                self._t0 = t
            else:                               # 計時中：檢查與上一步的間隔
                gap = t - self._prev_t
                if gap >= PAUSE_THRESHOLD - _EPS:
                    self._pauses.append(gap)

            self._prev_t = t
            self._log.append((move.strip(), t - self._t0))

            if self._cube.is_solved():
                self._finish(t)

    def _finish(self, t: float) -> None:
        result = Result(
            seconds=t - self._t0,
            moves=len(self._log),
            pauses=list(self._pauses),
        )
        self._last_result = result
        self._state = "standby"                 # 自動回待機，虛擬方塊保持現狀
        self._save(result)

    def _save(self, result: Result) -> None:
        if self._save_path is None:
            return
        record = {
            "version": 1,
            "wall_time": self._wall_time,
            "seconds": result.seconds,
            "moves": result.moves,
            "pauses": result.pauses,
            "move_log": [[m, dt] for m, dt in self._log],   # 時間相對於第一步
            "scramble": self._scramble,                      # 按下「打亂好了」當下的狀態
        }
        try:
            with open(self._save_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
            self._save_error = ""
        except OSError as e:
            self._save_error = f"存檔失敗：{e}"

    # ───────── 輸出：給介面 ─────────
    def snapshot(self) -> Snapshot:
        with self._lock:
            return Snapshot(
                state=self._state,
                can_press=(self._state == "standby"),
                result=self._last_result,
                message=self._notice or self._save_error,
            )