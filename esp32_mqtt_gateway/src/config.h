#pragma once

// ===== 用户配置（使用前请替换为你的实际参数） =====
#define WIFI_SSID "YOUR_WIFI_SSID"
#define WIFI_PASS "YOUR_WIFI_PASSWORD"

// MQTT Broker 节点（可填 1~N 个，连接失败自动切换下一台；当前示例按 RabbitMQ 集群写）
static const char* const MQTT_HOSTS[] = {"<MQTT_HOST_1>", "<MQTT_HOST_2>", "<MQTT_HOST_3>"};
#define MQTT_HOST_COUNT (sizeof(MQTT_HOSTS) / sizeof(MQTT_HOSTS[0]))
#define MQTT_PORT 1883
#define MQTT_USER "YOUR_MQTT_USER"
#define MQTT_PASS "YOUR_MQTT_PASSWORD"
// 多个 ESP32 网关时改成不同的 client id，避免互相顶号
#define MQTT_CLIENT_ID "esp32-thermo-gw"

// 设备列表：名称、MAC、上报主题（可继续往下加）
struct DeviceDef {
  const char* name;
  const char* mac;
  const char* stateTopic;
};
static const DeviceDef DEVICES[] = {
  {"thermometer-1", "AA:BB:CC:DD:EE:01", "thermometer/1/state"},
  {"thermometer-2", "AA:BB:CC:DD:EE:02", "thermometer/2/state"},
};
#define DEVICE_COUNT 2

// 网关级在线状态（LWT 遗嘱消息）
#define AVAIL_TOPIC "thermometer/gateway/availability"
// 看板服务定时发时间戳，设备订阅后用于对时
#define TIME_TOPIC "thermometer/time"
// 保活重发间隔（毫秒）
#define MQTT_HEARTBEAT_MS 30000

// 串口打印每条解析到的广播（调试用，稳定后可注释掉）
#define DEBUG_ADV 1

// HTTP OTA 升级口令（POST http://<设备IP>:8081/update?k=<口令>，body 为 firmware.bin）
#define OTA_KEY "CHANGE_ME_OTA_KEY"
