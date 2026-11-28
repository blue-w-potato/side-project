"""test_processer.py：訊號處理器的測試（不需要方塊）

做法：自己照協定格式「造」假封包 → 用同一把金鑰加密 → 餵給處理器 → 檢查輸出。
執行：python test_processer.py        （也相容 pytest）

注意：這些測試能證明處理器內部一致，但不能證明跟真方塊一致。
與真方塊的對照請看 connect.py 的實機驗證，以及 cstimer 原始碼的交叉比對。
"""
import os

from processer import (
    MoyuCodec, SignalProcessor, mac_from_name,
    OP_MOVE, OP_POWER, OP_STATUS,
)

MAC = "CF:30:16:00:A6:84"
FACES = "FBUDLR"


def close(a, b, tol=1e-9):
    return abs(a - b) < tol


def code(move: str) -> int:
    return FACES.index(move[0]) * 2 + (1 if move.endswith("'") else 0)


def bits_to_bytes(bits: str) -> bytes:
    bits = bits.ljust(160, "0")
    return bytes(int(bits[i:i + 8], 2) for i in range(0, 160, 8))


def move_packet(codec, newest_first, offsets_ms, cnt):
    """造一個 165 轉動封包。newest_first：最近 5 步，index 0 最新。"""
    assert len(newest_first) == 5 and len(offsets_ms) == 5
    bits = f"{OP_MOVE:08b}"
    bits += "".join(f"{o:016b}" for o in offsets_ms)
    bits += f"{cnt:08b}"
    bits += "".join(f"{code(m):05b}" for m in newest_first)
    return codec.encode(bits_to_bytes(bits))


def status_packet(codec, cnt):
    bits = f"{OP_STATUS:08b}" + "0" * 144 + f"{cnt:08b}"
    return codec.encode(bits_to_bytes(bits))


def power_packet(codec, level):
    return codec.encode(bits_to_bytes(f"{OP_POWER:08b}{level:08b}"))


def make():
    out = []
    p = SignalProcessor(MAC, on_move=lambda m, t: out.append((m, t)))
    return p, p.codec, out


def started(cnt=0):
    p, c, out = make()
    p.feed(status_packet(c, cnt), 0.0)
    return p, c, out


FILL = ["U", "U", "U", "U"]          # 沒用到的舊紀錄欄位


# ───────────── 加解密 ─────────────

def test_codec_roundtrip():
    for mac in [MAC, "00:00:00:00:00:00", "FF:FF:FF:FF:FF:FF", "CF:30:16:00:12:34"]:
        c = MoyuCodec(mac)
        for _ in range(20):
            data = os.urandom(20)
            assert c.decode(c.encode(data)) == data
            assert c.encode(c.decode(data)) == data
    c = MoyuCodec(MAC)
    d16 = os.urandom(16)
    assert c.decode(c.encode(d16)) == d16


def test_different_mac_different_ciphertext():
    data = bytes(range(20))
    assert MoyuCodec(MAC).encode(data) != MoyuCodec("CF:30:16:00:A6:85").encode(data)


def test_bad_mac_rejected():
    for bad in ["", "CF:30:16", "CF:30:16:00:A6:84:00"]:
        try:
            MoyuCodec(bad)
        except ValueError:
            continue
        raise AssertionError(bad)


def test_mac_from_name():
    assert mac_from_name("WCU_MY32_A684") == "CF:30:16:00:A6:84"
    assert mac_from_name(" WCU_MY32_a684 ") == "CF:30:16:00:A6:84"
    assert mac_from_name("WCU_MY32") is None
    assert mac_from_name("GAN123") is None


# ───────────── 轉動解析 ─────────────

def test_single_move():
    p, c, out = started(0)
    p.feed(move_packet(c, ["R"] + FILL, [120, 0, 0, 0, 0], 1), 100.0)
    assert out == [("R", 100.0)]


def test_all_moves_and_primes():
    p, c, out = started(0)
    cnt = 0
    for face in "FBUDLR":
        for suffix in ["", "'"]:
            cnt += 1
            p.feed(move_packet(c, [face + suffix] + FILL, [100] * 5, cnt), 10.0 * cnt)
    assert [m for m, _ in out] == [f + s for f in "FBUDLR" for s in ["", "'"]]


def test_gaps_come_from_cube_clock_not_arrival_time():
    p, c, out = started(0)
    # 一包帶 3 步：最舊 → 最新，間隔 300ms、150ms、1200ms（最舊那步的間隔是它與更前一步的）
    p.feed(move_packet(c, ["F'", "U", "R", "L", "L"], [1200, 150, 300, 0, 0], 3), 50.0)
    assert [m for m, _ in out] == ["R", "U", "F'"]
    t = [x for _, x in out]
    assert close(t[1] - t[0], 0.150) and close(t[2] - t[1], 1.200)
    assert close(t[2], 50.0)             # 第一包以到達時間為錨點


def test_gap_across_packets():
    p, c, out = started(0)
    p.feed(move_packet(c, ["R"] + FILL, [0, 0, 0, 0, 0], 1), 10.0)
    p.feed(move_packet(c, ["U", "R"] + FILL[:3], [1500, 0, 0, 0, 0], 2), 11.52)   # 到達時間有 20ms 抖動
    assert close(out[1][1] - out[0][1], 1.5)     # 用方塊回報的 1500ms，不是電腦的 1.52


def test_lost_packet_recovered():
    p, c, out = started(0)
    p.feed(move_packet(c, ["R"] + FILL, [100] * 5, 1), 1.0)
    # 計數器 1 → 4，中間兩包掉了；這包記著最近 5 步
    p.feed(move_packet(c, ["B'", "D", "L", "R", "U"], [100, 200, 300, 100, 100], 4), 2.0)
    assert [m for m, _ in out] == ["R", "L", "D", "B'"]


def test_duplicate_packet_ignored():
    p, c, out = started(0)
    pkt = move_packet(c, ["R"] + FILL, [100] * 5, 1)
    p.feed(pkt, 1.0)
    p.feed(pkt, 1.05)
    assert len(out) == 1


def test_counter_wraps_around():
    p, c, out = started(254)
    p.feed(move_packet(c, ["R"] + FILL, [100] * 5, 255), 1.0)
    p.feed(move_packet(c, ["U", "R"] + FILL[:3], [100] * 5, 0), 1.1)
    p.feed(move_packet(c, ["F", "U", "R"] + FILL[:2], [100] * 5, 1), 1.2)
    assert [m for m, _ in out] == ["R", "U", "F"]


def test_too_many_lost_clamped():
    p, c, out = started(0)
    p.feed(move_packet(c, ["R", "U", "F", "D", "L"], [100] * 5, 20), 1.0)
    assert len(out) == 5 and p.lost_moves == 15


def test_moves_ignored_before_initialized():
    p, c, out = make()
    assert not p.initialized
    p.feed(move_packet(c, ["R"] + FILL, [100] * 5, 7), 1.0)
    assert out == []
    p.feed(status_packet(c, 7), 1.1)
    assert p.initialized
    p.feed(move_packet(c, ["R"] + FILL, [100] * 5, 7), 1.2)      # 仍是同一個計數
    assert out == []
    p.feed(move_packet(c, ["U", "R"] + FILL[:3], [100] * 5, 8), 1.3)
    assert [m for m, _ in out] == ["U"]


def test_second_status_does_not_reset():
    p, c, out = started(0)
    p.feed(move_packet(c, ["R"] + FILL, [100] * 5, 1), 1.0)
    p.feed(status_packet(c, 0), 1.1)                             # 不該把計數器倒回去
    p.feed(move_packet(c, ["R"] + FILL, [100] * 5, 1), 1.2)
    assert len(out) == 1


def test_invalid_move_code_drops_packet():
    p, c, out = started(0)
    bits = f"{OP_MOVE:08b}" + "".join(f"{100:016b}" for _ in range(5)) + f"{1:08b}"
    bits += f"{13:05b}" + "00000" * 4                            # 13 >= 12，無效
    p.feed(c.encode(bits_to_bytes(bits)), 1.0)
    assert out == [] and p.dropped_packets == 1


def test_resync_after_clock_drift():
    p, c, out = started(0)
    p.feed(move_packet(c, ["R"] + FILL, [0] * 5, 1), 10.0)
    # 方塊閒置很久（時鐘飽和），下一步的間隔只回報 100ms，但電腦已過了 60 秒
    p.feed(move_packet(c, ["U", "R"] + FILL[:3], [100, 0, 0, 0, 0], 2), 70.0)
    assert close(out[1][1], 70.0)                                # 重新對齊電腦時間
    p.feed(move_packet(c, ["F", "U", "R"] + FILL[:2], [400, 0, 0, 0, 0], 3), 70.4)
    assert close(out[2][1] - out[1][1], 0.4)                     # 之後的間隔仍準確


def test_short_packet_dropped():
    p, c, out = started(0)
    p.feed(b"\x00" * 5, 1.0)
    assert p.dropped_packets == 1


# ───────────── 電量與指令 ─────────────

def test_battery():
    levels = []
    p = SignalProcessor(MAC, on_move=lambda m, t: None, on_battery=levels.append)
    p.feed(power_packet(p.codec, 87), 0.0)
    assert p.battery == 87 and levels == [87]


def test_build_request():
    p, c, _ = make()
    for op in (161, 163, 164):
        raw = p.build_request(op)
        assert len(raw) == 20
        plain = c.decode(raw)
        assert plain[0] == op and set(plain[1:]) == {0}


# ───────────── 與核心串起來 ─────────────

def test_end_to_end_with_core():
    """假封包 → 處理器 → 核心：驗證停頓與步數端到端算對。"""
    from core import Core
    core = Core()
    p = SignalProcessor(MAC, on_move=core.on_move)
    p.feed(status_packet(p.codec, 0), 0.0)

    cnt = 0
    def send(move, off_ms, t_local):
        nonlocal cnt
        cnt += 1
        p.feed(move_packet(p.codec, [move] + FILL, [off_ms, 0, 0, 0, 0], cnt), t_local)

    for i, m in enumerate(["R", "U", "F"]):            # 待機：打亂
        send(m, 300, 5.0 + i)
    core.press()
    send("F'", 3000, 20.0)                              # 第一步（與前一步相隔 3 秒，不算停頓）
    send("U'", 1500, 21.5)                              # 停頓 1.5 秒
    send("R'", 200, 21.7)
    r = core.snapshot().result
    assert r.moves == 3 and r.pause_count == 1 and close(r.pauses[0], 1.5)
    assert close(r.seconds, 1.7)


# ───────────── 簡易執行器 ─────────────

if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"  通過  {name}")
        except Exception as e:
            failed += 1
            print(f"  失敗  {name}: {type(e).__name__}: {e}")
    print(f"\n{len(tests) - failed}/{len(tests)} 通過")
    raise SystemExit(1 if failed else 0)
