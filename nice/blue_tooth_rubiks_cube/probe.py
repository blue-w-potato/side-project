"""probe.py：實機診斷工具

用途：連得上、但方塊沒有回應時，一次收集足夠的資訊（把整段輸出貼給我）。
它會依序做：
  1. 列出所有服務與特徵值
  2. 讀取所有「可讀」的特徵值
  3. 訂閱「所有」能通知的特徵值（不只 cstimer 用的那一個）
  4. 被動監聽 10 秒                    ← 這段請不停轉動方塊
  5. 用加密指令（161、163、164），分別以「有回應寫入」「無回應寫入」各送一次
  6. 再送一次不加密的指令（排除「不需要加密」的可能）
  7. 結束前再被動監聽 6 秒              ← 這段也請轉動方塊

執行前：關掉手機 App、轉一下方塊喚醒它。
執行：python probe.py            （可加 --mac AA:BB:CC:DD:EE:FF 手動指定金鑰用的 MAC）
"""
from __future__ import annotations

import asyncio
import sys
import time
from collections import Counter

from bleak import BleakClient, BleakScanner

from connect import NAME_PREFIX, candidate_macs, _describe_adv
from processer import MoyuCodec, NOTIFY_UUID, OP_INFO, OP_POWER, OP_STATUS, WRITE_UUID

T0 = time.perf_counter()
counts: Counter = Counter()


def log(msg: str) -> None:
    print(f"[{time.perf_counter() - T0:6.2f}s] {msg}", flush=True)


def ascii_of(data: bytes) -> str:
    return "".join(chr(b) if 32 <= b < 127 else "." for b in data)


def make_handler(uuid: str, codec: MoyuCodec):
    short = uuid[-4:]

    def handler(_char, data: bytearray) -> None:
        raw = bytes(data)
        counts[short] += 1
        dec = ""
        if len(raw) >= 16:
            try:
                p = codec.decode(raw)
                dec = f"  → 用金鑰解密: {p.hex(' ')}（第一個位元組 {p[0]}）"
            except Exception as e:
                dec = f"  → 解密失敗 {e}"
        log(f"★ 通知 [{short}] 長度 {len(raw)}: {raw.hex(' ')}{dec}")

    return handler


async def listen(seconds: float, label: str) -> None:
    log(f"—— {label}（{seconds:.0f} 秒）——")
    await asyncio.sleep(seconds)


async def main() -> None:
    mac_arg = None
    if "--mac" in sys.argv:
        mac_arg = sys.argv[sys.argv.index("--mac") + 1].upper()

    log("掃描中…（請轉動方塊喚醒它）")
    found = {}

    def match(d, ad) -> bool:
        if (d.name or "").startswith(NAME_PREFIX):
            found["adv"] = ad
            return True
        return False

    dev = await BleakScanner.find_device_by_filter(match, timeout=15)
    if dev is None:
        log("找不到方塊")
        return
    adv = found.get("adv")
    log(f"找到 {dev.name}，位址 {dev.address}")
    log(f"廣播資料：{_describe_adv(adv)}")
    if adv is not None:
        log(f"本地名稱 {getattr(adv, 'local_name', None)}，服務 {getattr(adv, 'service_uuids', None)}，"
            f"訊號 {getattr(adv, 'rssi', None)} dBm")

    cands = candidate_macs(dev, adv)
    mac = mac_arg or (cands[0] if cands else None)
    if mac is None:
        log("拿不到 MAC，請用 --mac 指定")
        return
    log(f"金鑰使用的 MAC：{mac}")
    codec = MoyuCodec(mac)

    async with BleakClient(dev) as client:
        log(f"已連線，MTU = {getattr(client, 'mtu_size', '?')}")

        # 1. 服務與特徵值
        chars = []
        for s in client.services:
            log(f"服務 {s.uuid}")
            for ch in s.characteristics:
                chars.append(ch)
                log(f"    特徵值 {ch.uuid}  handle={ch.handle}  {ch.properties}")
                for d in getattr(ch, "descriptors", []):
                    log(f"        描述子 {d.uuid}")

        # 2. 讀取可讀的特徵值
        for ch in chars:
            if "read" in ch.properties:
                try:
                    v = bytes(await client.read_gatt_char(ch))
                    log(f"讀取 [{ch.uuid[-4:]}] {len(v)} 位元組: {v.hex(' ')}  ASCII: {ascii_of(v)}")
                except Exception as e:
                    log(f"讀取 [{ch.uuid[-4:]}] 失敗：{type(e).__name__}: {e}")

        # 3. 訂閱所有能通知的特徵值
        for ch in chars:
            if "notify" in ch.properties or "indicate" in ch.properties:
                try:
                    await client.start_notify(ch, make_handler(ch.uuid, codec))
                    log(f"已訂閱 [{ch.uuid[-4:]}]")
                except Exception as e:
                    log(f"訂閱 [{ch.uuid[-4:]}] 失敗：{type(e).__name__}: {e}")

        # 4. 被動監聽
        log(">>> 請現在不停轉動方塊 <<<")
        await listen(10, "被動監聽")

        # 5. 加密指令
        for response in (True, False):
            for name, op in (("硬體資訊", OP_INFO), ("狀態", OP_STATUS), ("電量", OP_POWER)):
                data = codec.encode(bytes([op]) + bytes(19))
                try:
                    await client.write_gatt_char(WRITE_UUID, data, response=response)
                    log(f"送出 加密 {name}({op}) response={response} 成功")
                except Exception as e:
                    log(f"送出 加密 {name}({op}) response={response} 失敗：{type(e).__name__}: {e}")
                await asyncio.sleep(1.5)

        # 6. 不加密指令
        for name, op in (("硬體資訊", OP_INFO), ("狀態", OP_STATUS)):
            try:
                await client.write_gatt_char(WRITE_UUID, bytes([op]) + bytes(19), response=True)
                log(f"送出 明文 {name}({op}) 成功")
            except Exception as e:
                log(f"送出 明文 {name}({op}) 失敗：{type(e).__name__}: {e}")
            await asyncio.sleep(1.5)

        # 7. 再被動監聽
        log(">>> 請再轉動方塊 <<<")
        await listen(6, "結尾監聽")

    log("—— 摘要 ——")
    if counts:
        for k, v in counts.items():
            log(f"特徵值 [{k}] 共收到 {v} 個通知")
    else:
        log("整段過程沒有收到任何通知")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass