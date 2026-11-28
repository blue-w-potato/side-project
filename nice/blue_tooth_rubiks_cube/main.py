"""main.py：入口，負責把各模組接起來

  python main.py          正式使用：連接真方塊，存到 solves.jsonl
  python main.py --demo   示範：用程式假裝方塊在轉，存到 demo_solves.jsonl（不污染正式紀錄）

示範流程：程式先把打亂步驟「轉」好 → 你按「打亂好了」→ 程式照解法轉（中間停 1.5 秒）→ 還原 → 自動回待機，循環。
"""
import sys
import threading
import time
from datetime import datetime

from core import Core
from show import Display

SAVE_PATH = "solves.jsonl"
DEMO_SAVE_PATH = "demo_solves.jsonl"

DEMO_SCRAMBLE = ["R", "U", "R'", "U'", "L", "F", "D'"]


def invert(seq):
    return [m[:-1] if m.endswith("'") else m + "'" for m in reversed(seq)]


def demo_feeder(core: Core) -> None:
    """假的藍牙：扮演「連接器＋訊號處理器」，把轉動事件交給核心。"""
    solution = invert(DEMO_SCRAMBLE)
    while True:
        for m in DEMO_SCRAMBLE:                      # 待機時打亂（瞬間完成）
            core.on_move(m, time.perf_counter())
        while core.snapshot().state != "ready":      # 等你按「打亂好了」
            time.sleep(0.05)
        time.sleep(1.0)                              # 觀察時間，不算停頓
        for i, m in enumerate(solution):
            core.on_move(m, time.perf_counter())
            time.sleep(1.5 if i == 2 else 0.25)      # 第 3 步後停 1.5 秒
        time.sleep(1.0)


def main() -> None:
    demo = "--demo" in sys.argv
    core = Core(save_path=DEMO_SAVE_PATH if demo else SAVE_PATH)

    conn = None
    if demo:
        threading.Thread(target=demo_feeder, args=(core,), daemon=True).start()
    else:
        from connect import CubeConnector          # 示範模式不需要安裝 bleak
        conn = CubeConnector(on_move=core.on_move)  # 連接器 → 訊號處理器 → 核心
        conn.start()

    try:
        Display(
            get_snapshot=core.snapshot,
            on_press=lambda: core.press(datetime.now()),   # 絕對時間由外面帶進核心
        ).run()
    finally:
        if conn:
            conn.stop()


if __name__ == "__main__":
    main()