"""test_connect.py：連接器的測試（不需要藍牙、不需要方塊）

做法：把 connect 模組裡的 BleakScanner / BleakClient 換成假的。
假方塊只有在「用正確金鑰加密的指令」送來時才會回封包（跟真方塊一樣，聽不懂就不理你）。
執行：python test_connect.py        （也相容 pytest）

注意：這只驗證連接器的流程邏輯，真正的藍牙行為要靠 python connect.py 實機驗證。
"""
import asyncio
import time

import connect
from connect import CubeConnector, candidate_macs, mac_from_adv
from processer import MoyuCodec, NOTIFY_UUID, WRITE_UUID
from test_processer import FILL, MAC, move_packet, power_packet, status_packet


class FakeDevice:
    def __init__(self, name="WCU_MY32_A684", address=MAC):
        self.name, self.address = name, address


class FakeAdv:
    def __init__(self, manufacturer_data=None):
        self.manufacturer_data = manufacturer_data or {}


def mfr_for(mac: str, company=0x0000, extra=b"\x01\x02"):
    """造製造商資料：最後 6 位元組是 MAC 的反向。"""
    return {company: extra + bytes(int(p, 16) for p in reversed(mac.split(":")))}


class FakeScanner:
    device = FakeDevice()
    adv = None
    misses = 0                       # 前幾次掃描要回傳「找不到」

    @classmethod
    async def find_device_by_filter(cls, flt, timeout=None):
        await asyncio.sleep(0.01)
        if cls.misses > 0:
            cls.misses -= 1
            return None
        return cls.device if flt(cls.device, cls.adv) else None


class FakeClient:
    instances: list = []
    initial_status_cnt = 0
    true_mac = MAC                   # 假方塊真正的金鑰所屬 MAC

    def __init__(self, device, disconnected_callback=None, **kwargs):
        self.device = device
        self._on_disc = disconnected_callback
        self.codec = MoyuCodec(FakeClient.true_mac)
        self.notify_cb = None
        self.requests = []
        self.connected = False

    async def __aenter__(self):
        FakeClient.instances.append(self)
        self.connected = True
        return self

    async def __aexit__(self, *exc):
        self.connected = False

    async def start_notify(self, uuid, cb):
        assert uuid == NOTIFY_UUID
        self.notify_cb = cb

    async def write_gatt_char(self, uuid, data, response=None):
        assert uuid == WRITE_UUID
        plain = self.codec.decode(bytes(data))
        if set(plain[1:]) != {0} or plain[0] not in (163, 164):
            return                                   # 解出亂碼：聽不懂，不理它
        self.requests.append(plain[0])
        if plain[0] == 163:
            self.emit(status_packet(self.codec, FakeClient.initial_status_cnt))
        else:
            self.emit(power_packet(self.codec, 88))

    # 測試用
    def emit(self, packet):
        self.notify_cb(None, bytearray(packet))

    def drop(self):
        self.connected = False
        self._on_disc(self)


def setup(misses=0, status_cnt=0, device=None, adv=None):
    connect.BleakScanner = FakeScanner
    connect.BleakClient = FakeClient
    FakeScanner.misses = misses
    FakeScanner.device = device or FakeDevice()
    FakeScanner.adv = adv
    FakeClient.instances = []
    FakeClient.initial_status_cnt = status_cnt
    FakeClient.true_mac = MAC
    moves, logs, battery = [], [], []
    conn = CubeConnector(
        on_move=lambda m, t: moves.append((m, t)),
        on_battery=battery.append,
        log=logs.append,
        retry_delay=0.05,
        scan_timeout=1.0,
        init_attempts=2,
        init_wait=0.2,
    )
    return conn, moves, logs, battery


def wait_for(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


# ───────────── 候選 MAC ─────────────

def test_mac_from_adv():
    assert mac_from_adv(FakeAdv(mfr_for(MAC))) == [MAC]
    assert mac_from_adv(FakeAdv({1: b"\x01\x02"})) == []        # 太短
    assert mac_from_adv(None) == []


def test_candidate_macs_order_and_dedupe():
    dev = FakeDevice(name="WCU_MY32_A684", address="cf:30:16:00:a6:84")
    # 廣播資料的 MAC 與位址不同 → 兩個都要列，廣播資料優先；名稱推導與位址相同 → 去重
    adv = FakeAdv(mfr_for("11:22:33:44:55:66"))
    assert candidate_macs(dev, adv) == ["11:22:33:44:55:66", "CF:30:16:00:A6:84"]
    # macOS：位址是 UUID，只剩名稱推導
    mac_os = FakeDevice(address="6F1B2C3D-0000-1111-2222-333344445555")
    assert candidate_macs(mac_os, None) == ["CF:30:16:00:A6:84"]
    assert candidate_macs(FakeDevice(name="Other", address="6F1B2C3D-0000"), None) == []


# ───────────── 連線流程 ─────────────

def test_connects_and_forwards_moves():
    conn, moves, logs, battery = setup()
    conn.start()
    assert wait_for(lambda: conn.status == "connected"), logs
    client = FakeClient.instances[0]
    assert 163 in client.requests and 164 in client.requests
    assert conn.processor.initialized and battery == [88]

    c = client.codec
    client.emit(move_packet(c, ["R"] + FILL, [100] * 5, 1))
    client.emit(move_packet(c, ["U'", "R"] + FILL[:3], [250] * 5, 2))
    assert wait_for(lambda: len(moves) == 2)
    assert [m for m, _ in moves] == ["R", "U'"]
    assert abs((moves[1][1] - moves[0][1]) - 0.25) < 1e-9
    conn.stop()
    assert conn.status == "idle"


def test_retries_when_cube_not_found():
    conn, moves, logs, _ = setup(misses=2)
    conn.start()
    assert wait_for(lambda: conn.status == "connected"), logs
    assert sum("找不到方塊" in l for l in logs) == 2
    conn.stop()


def test_reconnects_and_recovers_moves_during_gap():
    conn, moves, logs, _ = setup()
    conn.start()
    assert wait_for(lambda: conn.status == "connected")
    first = FakeClient.instances[0]
    first.emit(move_packet(first.codec, ["R"] + FILL, [100] * 5, 1))
    assert wait_for(lambda: len(moves) == 1)

    first.drop()
    assert wait_for(lambda: len(FakeClient.instances) == 2 and conn.status == "connected"), logs
    second = FakeClient.instances[1]
    assert any("連線中斷" in l for l in logs)

    # 斷線期間方塊又轉了 2 步（計數器 1 → 3）；重連後第一包帶最近 5 步，處理器要補回來
    second.emit(move_packet(second.codec, ["F", "L", "R"] + FILL[:2], [100] * 5, 3))
    assert wait_for(lambda: len(moves) == 3)
    assert [m for m, _ in moves] == ["R", "L", "F"]
    conn.stop()


# ───────────── MAC 不對的情況（這次實機遇到的） ─────────────

def test_uses_mac_from_advertisement_when_address_is_wrong():
    dev = FakeDevice(name="WCU_MY32_0001", address="AA:BB:CC:DD:EE:FF")
    conn, moves, logs, _ = setup(device=dev, adv=FakeAdv(mfr_for(MAC)))
    conn.start()
    assert wait_for(lambda: conn.status == "connected"), logs
    assert conn._mac == MAC
    conn.stop()


def test_tries_next_candidate_after_a_failed_one():
    dev = FakeDevice(name="WCU_MY32_A684", address=MAC)
    adv = FakeAdv(mfr_for("11:22:33:44:55:66"))          # 第一個候選是錯的，第二個（位址）才對
    conn, moves, logs, _ = setup(device=dev, adv=adv)
    conn.start()
    assert wait_for(lambda: conn.status == "connected"), logs
    assert conn._mac == MAC
    assert any("11:22:33:44:55:66：沒有收到任何封包" in l for l in logs)
    conn.stop()


def test_all_candidates_wrong_gives_diagnostics_and_keeps_trying():
    dev = FakeDevice(name="WCU_MY32_0001", address="CF:30:16:00:00:01")
    conn, moves, logs, _ = setup(device=dev)
    try:
        conn.start()
        assert wait_for(lambda: any("沒有回應初始化" in l for l in logs), timeout=5), logs
        assert any("候選 MAC" in l for l in logs)
        assert any("沒有收到任何封包" in l for l in logs)
        assert conn.status != "connected"
        n = len(FakeClient.instances)
        assert wait_for(lambda: len(FakeClient.instances) > n, timeout=5)   # 不放棄，會再試
    finally:
        conn.stop()


def test_stop_while_waiting():
    conn, *_ = setup(misses=10_000)       # 一直找不到方塊也要能乾淨停止
    conn.start()
    time.sleep(0.2)
    t = time.time()
    conn.stop()
    assert time.time() - t < 2 and conn.status == "idle"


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
