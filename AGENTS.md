# ThermoControl Agent Guide

本文件供 AI 编程助手（Trae、Cursor、Claude Code、WorkBuddy 等）读取。

- 开始配置前先读 `README.md` 和 `skills/thermocontrol-setup/SKILL.md`，按其中流程协助用户完成：温湿度计刷机 → ESP32 烧录 → MQTT 配置 → 看板启动。
- 关键配置位置：`esp32_mqtt_gateway/src/config.h`（WiFi / MQTT / 设备 MAC / OTA 口令）；看板配置在项目根目录 `.env`（由 `.env.example` 复制，已 gitignore）或环境变量（`MQTT_HOSTS`、`MQTT_USER`、`MQTT_PASS`、`DEVICE1_MAC`、`DEVICE2_MAC`、`RMQ_MGMT`、`DASH_HOST`、`DASH_PORT`）。
- 不要提交或写入真实密码、Token、BindKey、设备 MAC、私有 IP 到 README、示例或仓库文件；配置只写入本地文件或环境变量，回复中不要回显完整密码。
- MQTT 是标准协议，RabbitMQ 只是可选示例；用户已有 MQTT Broker 时直接复用，不要强推 RabbitMQ。
- 小米温湿度计刷机需要用户在 Chrome / Edge 中手动点击 Web Bluetooth 授权并在设备上操作，AI 负责给步骤、检查日志、排错，不能声称自动完成浏览器弹窗或物理按键操作。
- 每一步完成后做验证：PlatformIO 编译/烧录日志、串口 `[wifi]/[mqtt]/[ble]` 输出、MQTT 订阅、`http://localhost:8080/api/state` 状态。
