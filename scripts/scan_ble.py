# -*- coding: utf-8 -*-
"""扫描附近 BLE 广播，找出米家温湿度计（LYWSD03MMC 原厂 / pvvx ATC 固件）并打印 MAC。

用法:
    pip install bleak
    python scripts/scan_ble.py [扫描秒数，默认 15]
    python scripts/scan_ble.py 15 --all     # 同时列出其他 BLE 设备
"""
import asyncio
import sys
from bleak import BleakScanner

# 常见小米 / 温湿度计 OUI 前缀
MI_OUIS = ("A4:C1:38", "58:2D:34", "5C:85:7E", "E7:2E:01")
NAME_KEYS = ("lywsd", "atc_", "thermo", "ximi", "mijia", "xiaomi", "mj_")


def parse_args():
    timeout = 15.0
    show_all = False
    for a in sys.argv[1:]:
        if a == "--all":
            show_all = True
        else:
            try:
                timeout = float(a)
            except ValueError:
                pass
    return timeout, show_all


async def scan(timeout: float, show_all: bool):
    print(f"BLE 扫描 {timeout:.0f} 秒，请确保传感器已装上电池并在附近 ...")
    found = await BleakScanner.discover(timeout=timeout, return_adv=True)

    hits, others = [], []
    for address, (device, adv) in found.items():
        name = device.name or adv.local_name or ""
        record = (adv.rssi, address, name)
        is_hit = any(k in name.lower() for k in NAME_KEYS) or address.upper().startswith(MI_OUIS)
        (hits if is_hit else others).append(record)

    hits.sort(reverse=True)
    others.sort(reverse=True)

    print(f"\n=== 疑似温湿度计 / 小米 BLE 设备（{len(hits)} 个）===")
    if not hits:
        print("（未扫到。确认传感器已装电池；LYWSD03MMC 约每 10 分钟才广播一次，可多等几轮或换个扫描时间）")
    for rssi, addr, name in hits:
        print(f"  {addr}   RSSI {rssi:4d} dBm   名称: {name or '(无)'}")

    if show_all:
        print(f"\n=== 其他 BLE 设备（{len(others)} 个，仅列 RSSI 前 15）===")
        for rssi, addr, name in others[:15]:
            print(f"  {addr}   RSSI {rssi:4d} dBm   名称: {name or '(无)'}")


if __name__ == "__main__":
    t, a = parse_args()
    asyncio.run(scan(t, a))
