---
name: thermocontrol-setup
description: 协助配置和部署 ThermoControl（小米米家温湿度计 2 LYWSD03MMC + ESP32 网关 + MQTT + Python 看板）。当用户需要刷写温湿度计、烧录 ESP32、配置 MQTT/RabbitMQ、启动看板或排查数据链路时使用。
---

# ThermoControl 配置助手

帮用户把 ThermoControl 跑起来：`温湿度计（pvvx / BTHome v2） → ESP32 网关 → MQTT Broker → Python 看板`。

## 原则

- 先读项目 `README.md`、`esp32_mqtt_gateway/src/config.h` 和 `dashboard/server.py`，不要凭空猜配置。
- 需要用户提供：2.4 GHz WiFi 名称/密码、MQTT 地址/端口/账号/密码、设备 MAC、OTA 口令；只写入本地配置或环境变量，不写进仓库文件，不在回复中回显完整密码。
- 小米温湿度计刷机必须由用户在 Chrome / Edge 里手动完成 Web Bluetooth 授权和设备操作；AI 提供步骤、检查结果和排错，不要声称能自动点击浏览器弹窗。
- MQTT 是标准协议，RabbitMQ 只是当前示例；用户已有 MQTT Broker 就直接用，不要强迫安装 RabbitMQ。
- 每一步完成后做验证（编译/烧录日志、MQTT 订阅、看板接口），再进入下一步。

## 步骤

1. **检查环境**：操作系统、Python 3、PlatformIO、CH340 驱动与 COM 口、2.4 GHz WiFi 是否可用（安卓可用 WiFiAnalyzer 确认信道；若路由器只有 5 GHz 且无法改，用 Windows 11 移动热点并选择 2.4 GHz，同时关闭热点自动关闭、电脑不睡眠）。部署距离：2.4 GHz WiFi 约 20 m 穿墙可用；蓝牙不能穿墙，无遮挡约 6 m 时 RSSI 约 -70~-80 dBm，ESP32 网关应与温湿度计放在同一空间并尽量靠近。
2. **小米温湿度计刷机**
   - 米家 App 登录并绑定设备，确认蓝牙连接和读数正常，记下目标设备 MAC；
   - 运行 `Xiaomi-cloud-tokens-extractor`（Windows 为 `token_extractor.exe`），取该 MAC 对应的 `ID`、`TOKEN`、`BLE KEY`；
   - 打开 <https://pvvx.github.io/ATC_MiThermometer/TelinkMiFlasher.html>，`Connect` → 填三项 → `Login` 成功；
   - B1.5 / 2.1.1_0159 先刷 `Original_OTA_Xiaomi_LYWSD03MMC_v2.1.1_0159c.bin`，再刷 `Custom Firmware: ATC_v59.bin`，成功后名称变为 `ATC_xxxxxx`；
   - `Configuration` 保持 `BTHome v2`、2500 ms、4×，按需勾选电量/时钟/笑脸 → `Send Config` → `Set Time`。
3. **ESP32 网关**
   - 修改 `esp32_mqtt_gateway/src/config.h`：WiFi、`MQTT_HOSTS`、账号密码、`DEVICES` 的 MAC 与主题、`OTA_KEY`；
   - `pio run` → `pio run -t upload --upload-port COMx` → `pio device monitor -b 115200`，确认出现 `[wifi] connected`、`[mqtt] connected`、`[ble] ...`；
   - 后续 OTA：`curl -X POST --data-binary "@.pio/build/esp32dev/firmware.bin" "http://<ESP32_IP>:8081/update?k=<OTA_KEY>"`。
4. **MQTT Broker**
   - 任意 MQTT 3.1.1 Broker 可用；RabbitMQ 需各节点执行 `docker exec rabbitmq rabbitmq-plugins enable rabbitmq_mqtt`，并创建用户/权限；
   - 可选记录队列：`thermo_state_log`（classic、durable、最多 1000 条）绑定 `amq.topic`，routing key 为 `thermometer.1.state`、`thermometer.2.state`；
   - 用 `mosquitto_sub -h <host> -p 1883 -u <user> -P '<pass>' -t 'thermometer/#' -v` 验证。
5. **看板**
   - 复制项目根目录 `.env.example` 为 `.env`（已 gitignore），填写 `MQTT_HOSTS`、`MQTT_PORT`、`MQTT_USER`、`MQTT_PASS`、`DEVICE1_MAC`、`DEVICE2_MAC`、`RMQ_MGMT` 等（系统环境变量可覆盖）；
   - `cd dashboard && python -m pip install -r requirements.txt && python server.py`；
   - 打开 `http://localhost:8080`，检查 `/api/state` 的 `mqtt_connected` 和两台设备 `latest`。
6. **排错**：参考 README 的常见问题；重点检查热点/休眠、串口占用、米家 key 失效、电量与 BLE 距离。电量由 CR2032 电压估算，温度高时读数偏高、温度低时偏低，属正常现象。
