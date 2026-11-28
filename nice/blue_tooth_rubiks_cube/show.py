"""show.py：介面模組（tkinter）

介面只做兩件事：
  1. 定時向核心要一份 Snapshot，照著顯示
  2. 按鈕被按下時，呼叫 on_press（交給核心處理）
介面自己不判斷任何邏輯（按鈕能不能按、狀態是什麼，全由 Snapshot 決定）。

依賴方向：show → core（核心不認識介面）。
"""
from __future__ import annotations

import tkinter as tk
from typing import Callable

from core import Snapshot

STATE_TEXT = {
    "standby": "待機：請打亂方塊，完成後按「打亂好了」",
    "ready":   "就緒：開始轉動就會自動計時",
    "timing":  "計時中……",
    "done":    "完成！",
}

ROW_NAMES = ["秒數", "步數", "停頓次數", "總停頓時長"]


class Display:
    def __init__(
        self,
        get_snapshot: Callable[[], Snapshot],
        on_press: Callable[[], None],
        refresh_ms: int = 100,
    ):
        self._get_snapshot = get_snapshot
        self._on_press = on_press
        self._refresh_ms = refresh_ms

        self.root = tk.Tk()
        self.root.title("魔術方塊解題紀錄")
        self.root.geometry("460x340")

        font_big = ("Microsoft JhengHei", 20)
        font_mid = ("Microsoft JhengHei", 14)

        self.state_label = tk.Label(self.root, font=font_mid, wraplength=420)
        self.state_label.pack(pady=(18, 4))

        self.message_label = tk.Label(self.root, font=("Microsoft JhengHei", 11), fg="#c0392b")
        self.message_label.pack()

        self.button = tk.Button(
            self.root, text="打亂好了", font=font_mid, width=14, command=self._on_press
        )
        self.button.pack(pady=12)

        # 結果區：左欄名稱、右欄數字
        grid = tk.Frame(self.root)
        grid.pack(pady=8)
        self.value_labels: dict[str, tk.Label] = {}
        for row, name in enumerate(ROW_NAMES):
            tk.Label(grid, text=name, font=font_big, width=10, anchor="e").grid(row=row, column=0)
            val = tk.Label(grid, text="—", font=font_big, width=10, anchor="w")
            val.grid(row=row, column=1)
            self.value_labels[name] = val

    def _refresh(self) -> None:
        snap = self._get_snapshot()

        self.state_label.config(text=STATE_TEXT.get(snap.state, snap.state))
        self.message_label.config(text=snap.message)
        self.button.config(state=tk.NORMAL if snap.can_press else tk.DISABLED)

        r = snap.result
        if r is None:
            texts = ["—"] * len(ROW_NAMES)
        else:
            texts = [
                f"{r.seconds:.2f} s",
                f"{r.moves} 步",
                f"{r.pause_count} 次",
                f"{r.pause_total:.2f} s",
            ]
        for name, text in zip(ROW_NAMES, texts):
            self.value_labels[name].config(text=text)

        self.root.after(self._refresh_ms, self._refresh)

    def run(self) -> None:
        self._refresh()
        self.root.mainloop()