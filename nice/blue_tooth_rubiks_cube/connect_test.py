import asyncio
from bleak import BleakScanner, BleakClient

async def main():
    # 1. 掃描，威龍 AI 的裝置名稱通常以 "WCU_MY32" 開頭
    devices = await BleakScanner.discover(timeout=8)
    cube = next((d for d in devices if d.name and d.name.startswith("WCU_MY32")), None)
    if not cube:
        print("找不到方塊，請確認已轉動喚醒、且沒被手機連著")
        return
    print("找到：", cube.name, cube.address)

    # 2. 連線並列出所有服務與特徵值
    async with BleakClient(cube.address) as client:
        for service in client.services:
            print("服務:", service.uuid)
            for ch in service.characteristics:
                print("   特徵值:", ch.uuid, ch.properties)

asyncio.run(main())