<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/thermocontrol_logo_dark.png">
    <img src="assets/thermocontrol_logo.png" alt="ThermoControl" width="560">
  </picture>
  <h3>基于小米米家温湿度计 2 与 ESP32 的蓝牙温湿度监控体系</h3>
  <p><code>LYWSD03MMC (pvvx / BTHome v2)</code> → <code>ESP32 网关</code> → <code>MQTT</code> → <code>Python 实时看板</code></p>
</div>

## 简介

**ThermoControl** 是一套低成本的室内温湿度监控方案：

- 小米米家温湿度计 2（**LYWSD03MMC**）刷入 pvvx 固件，通过 BLE 广播 BTHome v2 数据；
- **ESP32-D0WD-V3** 网关被动扫描蓝牙广播，解析温湿度、电量、信号强度并发布到 MQTT；
- 任意 MQTT Broker 均可接入（当前复用现成 RabbitMQ 集群，启用 `rabbitmq_mqtt` 插件）；
- Python 看板实时展示多设备数据、历史曲线、温差统计和队列消息，数据存入 SQLite。

## 系统架构

![ThermoControl 系统架构](assets/architecture.svg)

## 界面预览

![ThermoControl 实时看板](assets/dashboard.png)

## 硬件与选型

| 角色 | 型号 / 说明 |
|---|---|
| 温湿度计 | 小米米家温湿度计 2 · **LYWSD03MMC**（CR2032 3 V 纽扣电池供电；硬件 B1.5，原厂固件 2.1.1_0159 → pvvx `ATC_v59.bin`） |
| 网关 | **ESP32-D0WD-V3** 开发板（CH340 串口，PlatformIO `board = esp32dev`），5 V / 2 A 供电 |
| 网络 | 2.4 GHz WiFi（ESP32 不支持 5 GHz），需与 MQTT Broker 网络互通 |
| MQTT Broker | 任意 MQTT 3.1.1 Broker；当前为 RabbitMQ 3 节点集群（端口 1883，管理后台 15672） |
| 看板 | Python 3 + paho-mqtt + SQLite + ECharts，默认监听 `0.0.0.0:8080` |

当前接入两台设备：`thermometer-1`（`thermometer/1/state`）和 `thermometer-2`（`thermometer/2/state`）。

> 整套物料成本约 **70~80 元**：小米米家温湿度计 2 × 2、ESP32 开发板 × 1、5 V / 2 A 电源插头、数据线。

## 2.4 GHz 网络准备

ESP32 只支持 2.4 GHz WiFi，配网前先确认：

1. **手机测 2.4 GHz**：安卓手机安装 [WiFiAnalyzer](https://github.com/VREMSoftwareDevelopment/WiFiAnalyzer)，查看周围 WiFi 的频段/信道，确认目标网络有 2.4 GHz 信号（信道 1~13）。
2. **路由器可修改**：在路由器开启 2.4 GHz；双频路由器用「2.4G/5G 混合（同一 SSID）」或「分开两个 SSID」都可以，ESP32 会连到同名 SSID 的 2.4 GHz 信号；分开命名（如 `xxx-2.4G`）更稳妥，避免设备尝试 5 GHz。
3. **路由器只有 5 GHz 且无法修改**：用一台常开的 Windows 11 电脑开移动热点——设置 → 网络和 Internet → 移动热点 → 编辑 → 频段选 **2.4 GHz**，ESP32 的 `WIFI_SSID`/`WIFI_PASS` 填这个热点。
   - **注意：关闭热点自动关闭**（移动热点页的“无设备连接时自动关闭”及电源/节能相关选项），电脑不要睡眠或合盖，否则 ESP32 会断网、看板显示网关离线。

**部署距离**：2.4 GHz WiFi 约 20 m 穿墙可用；但蓝牙（温湿度计 ↔ ESP32）不能穿墙，无遮挡 6 m 左右时 RSSI 约 -70~-80 dBm。网关需与温湿度计放在同一空间并尽量靠近，隔墙或超过 6 m 容易漏包、掉线。

## 目录结构

```text
ThermoControl/
├─ README.md / LICENSE
├─ .env.example                     # 看板配置模板（复制为 .env，.env 不入库）
├─ AGENTS.md                        # AI 助手项目规则（Trae / Cursor 等自动读取）
├─ assets/                          # logo、架构图、看板截图
├─ esp32_mqtt_gateway/              # ESP32 固件（PlatformIO）
│  ├─ platformio.ini
│  └─ src/{config.h, main.cpp}      # config.h 为示例占位配置
├─ dashboard/                       # Python 看板
│  ├─ server.py / index.html
│  ├─ echarts.min.js / queue.html
│  ├─ requirements.txt / start.bat
├─ skills/thermocontrol-setup/SKILL.md  # AI 配置助手 Skill
└─ scripts/scan_ble.py              # 电脑端 BLE 扫描工具（需 pip install bleak）
```

> 仓库不包含真实密码、Token/BindKey、设备 MAC、历史数据库（`history.db` 运行时生成）和编译产物。

## 快速开始

1. [刷小米温湿度计](#1-小米温湿度计刷机pvvx-固件)
2. [烧录 ESP32 网关](#2-esp32-网关烧录)
3. [配置 MQTT Broker](#3-mqtt-broker-配置以-rabbitmq-为例)
4. [启动看板](#4-启动看板)

---

## 1. 小米温湿度计刷机（pvvx 固件）

准备：电量 > 40%（建议换新 CR2032）；手机米家 App 已绑定且读数正常；关闭手机蓝牙并退出米家 App；使用 Chrome / Edge。

1. **获取米家信息**
   - 米家 App 登录并绑定温湿度计，确认设备通过蓝牙连接、读数正常，记下目标设备 MAC；
   - 电脑运行 [Xiaomi-cloud-tokens-extractor](https://github.com/PiotrMachowski/Xiaomi-cloud-tokens-extractor)（Windows 用 release 中的 `token_extractor.exe`），输入米家账号并选择区域（如 `cn`）；
   - 在输出的 `NAME / ID / MAC / TOKEN / BLE KEY` 列表中按 MAC 找到目标设备，记下 `ID`、`TOKEN`、`BLE KEY`。**提取后不要再重置设备或删除重绑**，否则 key 会失效。
2. **登录刷机页**：打开 <https://pvvx.github.io/ATC_MiThermometer/TelinkMiFlasher.html> → `Connect` 选择 `LYWSD03MMC` → 填入 `Device known id`（ID）、`Mi Token`（TOKEN）、`Mi Bind Key`（BLE KEY）→ `Login`，看到 `Login successful` 即成功。
3. **刷过渡包（B1.5 必做）**：选择 `Original_OTA_Xiaomi_LYWSD03MMC_v2.1.1_0159c.bin` → `Start Flashing`，约 1 分钟。刷完屏幕可能不亮，蓝牙仍在。
4. **刷 pvvx 固件**：刷新页面 → 重新 `Connect`（需要时再 `Login`）→ 选择 `Custom Firmware: ATC_v59.bin` → `Start Flashing`。成功后广播名变为 `ATC_xxxxxx`。
5. **写入配置**：重新 `Connect` 选择 `ATC_xxxxxx` → `Configuration` 保持默认 `BTHome v2`、2500 ms 广播、4× 测量；按需勾选电量/时钟/笑脸 → `Send Config` → `Set Time`。

注意事项：

- 刷完后米家 App 不可用属正常现象；换 CR2032 电池**无需重新刷机**，装回等 1~2 分钟自动恢复；
- 不要长按机背按键约 7 秒（会把配置恢复默认，固件不丢，需重新 `Send Config`）；短按是正常唤醒；
- 电量由 CR2032 电压估算：`(mV − 2200) / 800 × 100`，≥3000 mV 显示 100%，≤2200 mV 显示 0%；**电量读数受温度影响，温度高时偏高、温度低时偏低**，属正常现象。

## 2. ESP32 网关烧录

修改 `esp32_mqtt_gateway/src/config.h`：

```cpp
#define WIFI_SSID "YOUR_WIFI_SSID"
#define WIFI_PASS "YOUR_WIFI_PASSWORD"
static const char* const MQTT_HOSTS[] = {"<MQTT_HOST_1>", "<MQTT_HOST_2>", "<MQTT_HOST_3>"};
#define MQTT_PORT 1883
#define MQTT_USER "YOUR_MQTT_USER"
#define MQTT_PASS "YOUR_MQTT_PASSWORD"
static const DeviceDef DEVICES[] = {
  {"thermometer-1", "AA:BB:CC:DD:EE:01", "thermometer/1/state"},
  {"thermometer-2", "AA:BB:CC:DD:EE:02", "thermometer/2/state"},
};
#define OTA_KEY "CHANGE_ME_OTA_KEY"
```

编译与 USB 烧录（需 PlatformIO 和 CH340 驱动）：

```bash
cd esp32_mqtt_gateway
pio run
pio run -t upload --upload-port COM4
pio device monitor -b 115200
```

- 日志出现 `[wifi] connected`、`[mqtt] connected` 和 `[ble] thermometer-1 ...` 即正常；
- 中文路径编译卡住时，复制到纯英文路径再编译；
- 后续无线 OTA（端口 8081）：

```bash
curl -X POST --data-binary "@.pio/build/esp32dev/firmware.bin" \
  "http://<ESP32_IP>:8081/update?k=<OTA_KEY>"
```

## 3. MQTT Broker 配置（以 RabbitMQ 为例）

任意 MQTT 3.1.1 Broker（Mosquitto、EMQX、RabbitMQ 等）均可。下面以现有 RabbitMQ 3 节点集群为例；用其他 Broker 时配置好地址/端口/账号即可，**可跳过插件和记录队列部分**。

```bash
# 三个节点都启用 MQTT 插件（默认端口 1883）
docker exec rabbitmq rabbitmq-plugins enable rabbitmq_mqtt

# 创建专用账号（或使用现有账号）
rabbitmqctl add_user thermo '你的强密码'
rabbitmqctl set_permissions -p "/" thermo ".*" ".*" ".*"
```

**可选：记录队列（仅用于在页面/后台查看历史消息）**

- 管理后台创建 classic、durable 队列 `thermo_state_log`（`x-max-length=1000`、`x-overflow=drop-head`）；
- 绑定到 `amq.topic` 交换机，routing key 填 `thermometer.1.state`、`thermometer.2.state`（MQTT 的 `/` 会转成 `.`）；
- 管理后台 `Queues → thermo_state_log → Get messages`，`Ack Mode` 选 `Nack message requeue true` 查看，不会消费消息；
- 业务消费直接用 MQTT 订阅主题即可，不需要经过队列。

验证：

```bash
mosquitto_sub -h <MQTT_HOST> -p 1883 -u <MQTT_USER> -P '<MQTT_PASS>' -t 'thermometer/#' -v
```

## 4. 启动看板

先配置：复制项目根目录的 `.env.example` 为 `.env` 并填写（`.env` 已加入 `.gitignore`，不会提交；系统环境变量优先级高于 `.env`）：

| 变量 | 说明 | 示例 / 默认 |
|---|---|---|
| `MQTT_HOSTS` / `MQTT_PORT` | Broker 地址（多个用逗号分隔）/ 端口 | `127.0.0.1` / `1883` |
| `MQTT_USER` / `MQTT_PASS` | MQTT 账号（匿名则留空） | 空 |
| `DEVICE1_MAC` / `DEVICE2_MAC` | 两台设备 MAC（界面展示用） | `AA:BB:CC:DD:EE:01` / `...02` |
| `RMQ_MGMT` / `RMQ_QUEUE` | RabbitMQ 管理接口与记录队列（仅队列记录用） | `http://127.0.0.1:15672` / `thermo_state_log` |
| `DASH_HOST` / `DASH_PORT` | 看板监听地址 / 端口 | `0.0.0.0` / `8080` |

```bash
cd dashboard
python -m pip install -r requirements.txt
python server.py
```

Windows 也可双击 `dashboard\start.bat`。启动后访问 `http://localhost:8080`；部署到内网服务器时放行入方向 `8080`，并确保能访问 MQTT `1883`（RabbitMQ 队列记录另需 `15672`）。看板每 10 秒发布 `thermometer/time` 给网关对时，建议常驻运行；同一端口只允许一个实例。

## AI 辅助配置（可选）

仓库内置了配置助手提示词，可交给 WorkBuddy、Trae、Cursor、Claude Code 等工具，让 AI 按步骤协助完成刷机、烧录、MQTT 和看板配置：

- `skills/thermocontrol-setup/SKILL.md`：完整配置流程、约束和验证清单；
- `AGENTS.md`：仓库根目录的项目规则，Trae / Cursor / Claude Code 等会自动读取。

使用方式：

- **WorkBuddy**：把 `skills/thermocontrol-setup` 复制到 `~/.workbuddy/skills/`（或项目 `.workbuddy/skills/`），对话中说“用 thermocontrol-setup 帮我配置”；也可以直接把 `SKILL.md` 内容贴给 AI。
- **Trae / Cursor / Claude Code**：打开仓库后直接说“按 AGENTS.md 和 SKILL.md 帮我配置”，或把 `SKILL.md` 加入项目规则（如 Trae 的 `.trae/rules/`）。
- AI 会询问你的 2.4 GHz WiFi、MQTT 地址/账号、设备 MAC 等信息，只写入本地配置；小米刷机时的浏览器授权和物理按键操作仍需你手动完成。

## 数据协议

| 主题 | 说明 |
|---|---|
| `thermometer/1/state`、`thermometer/2/state` | 各设备温湿度 JSON |
| `thermometer/gateway/availability` | 网关在线状态（LWT，retained：`online` / `offline`） |
| `thermometer/time` | 看板发布的 Unix 时间戳，网关订阅后对时 |

```json
{
  "device": "thermometer-1",
  "mac": "<设备MAC>",
  "ts": 1798426284,
  "temperature": 29.10,
  "humidity": 18.14,
  "battery": 100,
  "rssi": -71
}
```

- 数值变化即发布，另有 30 秒心跳重发；
- `battery` 为 pvvx 固件按电压估算的百分比，新 CR2032 在 ≥3000 mV 时会显示 100%；
- 看板接口：`/api/state`、`/api/history?device=&from=&to=`、`/api/queue/messages?count=`。

## 常见问题

- **米家连不上温湿度计？** 刷自定义固件后不支持米家，属正常现象。
- **看板显示网关离线？** 多为电脑热点关闭或休眠导致 ESP32 断网；恢复后每 5 秒自动重连。
- **电量一直 100% 或偏低？** CR2032 电量按电压估算：新电池 ≥3000 mV 封顶 100%，≤2200 mV 为 0%；温度高时读数偏高、温度低时偏低，属正常现象。
- **时间列显示 `—`？** 旧消息没有 `ts` 字段；看板运行并完成对时后的新消息会带时间戳。
- **ESP32 找不到串口？** 确认 CH340 驱动和 COM 口；中文路径编译卡住时换纯英文路径。

## 安全说明

- 本仓库不含真实密码、Token/BindKey、设备 MAC、历史数据或编译产物，部署时请填写自己的凭据，勿提交到公开仓库；
- 生产环境请修改 MQTT Broker 默认密码并使用独立账号；
- MQTT 1883 为明文协议，建议部署在内网/隔离网段并限制访问来源；
- 看板默认无登录鉴权且监听 `0.0.0.0:8080`，不要直接暴露到公网；ESP32 的 OTA 口令（`OTA_KEY`）也不要使用默认占位值。

## 致谢

感谢以下开源项目与工具（按使用步骤）：

- **小米温湿度计刷机**：[pvvx/ATC_MiThermometer](https://github.com/pvvx/ATC_MiThermometer)（`ATC_v59.bin` 固件与网页刷机工具 TelinkMiFlasher）、[PiotrMachowski/Xiaomi-cloud-tokens-extractor](https://github.com/PiotrMachowski/Xiaomi-cloud-tokens-extractor)（从米家获取 ID / MAC / TOKEN / BLE KEY）
- **ESP32 固件**：[PlatformIO](https://github.com/platformio/platformio-core)（`espressif32` 平台）、[Arduino-ESP32](https://github.com/espressif/arduino-esp32)、[PubSubClient](https://github.com/knolleary/pubsubclient)
- **MQTT / 消息服务**：[Eclipse Paho MQTT Python](https://github.com/eclipse-paho/paho.mqtt.python)、[RabbitMQ](https://github.com/rabbitmq/rabbitmq-server)（`rabbitmq_mqtt` 插件）
- **看板与工具**：[Apache ECharts](https://github.com/apache/echarts)、[bleak](https://github.com/hbldh/bleak)（BLE 扫描脚本）、[WiFiAnalyzer](https://github.com/VREMSoftwareDevelopment/WiFiAnalyzer)（手机查看 2.4 GHz 信道）

## License

[MIT](LICENSE) © 2026 yun
