#include <Arduino.h>
#include <WiFi.h>
#include <PubSubClient.h>
#include <WebServer.h>
#include <Update.h>
#include <BLEDevice.h>
#include <BLEScan.h>
#include <BLEAdvertisedDevice.h>
#include <string.h>
#include <time.h>
#include <sys/time.h>
#include "config.h"

// ESP32 BLE gateway: listens to BTHome v2 advertisements (pvvx firmware)
// from one or more thermometers and publishes temperature / humidity / battery to MQTT.

namespace {

struct Reading {
  bool valid = false;
  bool hasTemp = false;
  bool hasHumi = false;
  bool hasBatt = false;
  bool hasVolt = false;
  bool hasPid = false;
  float temp = 0.0f;
  float humi = 0.0f;
  float volt = 0.0f;
  int batt = -1;
  uint8_t pid = 0;
  int rssi = 0;
  uint32_t stamp = 0;
};

struct DeviceState {
  Reading reading;
  Reading lastPub;
  bool newData = false;
  bool hasPublished = false;
  bool haveLastPid = false;
  uint8_t lastPid = 0;
  uint32_t lastPublish = 0;
};

DeviceState g_dev[DEVICE_COUNT];

WiFiClient g_wifiClient;
PubSubClient g_mqtt(g_wifiClient);
BLEScan* g_scan = nullptr;

unsigned long g_lastWifiTry = 0;
unsigned long g_lastMqttTry = 0;
size_t g_hostIdx = 0;
bool g_prevWifiConnected = false;

// HTTP OTA（无线升级，端口 8081）
WebServer g_http(8081);
bool g_otaMode = false;

void setupHttpOta() {
  g_http.on("/update", HTTP_POST,
    []() {
      bool ok = !Update.hasError();
      g_http.send(200, "text/plain", ok ? "OK" : "FAIL");
      if (ok) {
        Serial.println("[ota] update ok, rebooting...");
        delay(300);
        ESP.restart();
      }
      g_otaMode = false;
    },
    []() {
      HTTPUpload& up = g_http.upload();
      if (up.status == UPLOAD_FILE_START) {
        if (g_http.arg("k") != OTA_KEY) {
          Serial.println("[ota] bad key");
          return;
        }
        g_otaMode = true;
        Serial.printf("[ota] start %s\n", up.filename.c_str());
        if (!Update.begin(UPDATE_SIZE_UNKNOWN)) {
          Serial.printf("[ota] begin failed: %s\n", Update.errorString());
        }
      } else if (up.status == UPLOAD_FILE_WRITE) {
        Update.write(up.buf, up.currentSize);
      } else if (up.status == UPLOAD_FILE_END) {
        if (Update.end(true)) {
          Serial.printf("[ota] received %u bytes\n", up.totalSize);
        } else {
          g_otaMode = false;
          Serial.printf("[ota] end failed: %s\n", Update.errorString());
        }
      }
    });
  g_http.begin();
  Serial.println("[ota] http ota server on :8081");
}

// BTHome v2 object id -> payload length in bytes
int bthomeLen(uint8_t id) {
  switch (id) {
    case 0x00: return 1;  // packet id
    case 0x01: return 1;  // battery (%)
    case 0x02: return 2;  // temperature (0.01 C, signed)
    case 0x03: return 2;  // humidity (0.01 %)
    case 0x04: return 3;  // pressure (0.01 hPa)
    case 0x05: return 3;  // illuminance
    case 0x06: return 2;  // mass (kg)
    case 0x07: return 2;  // mass (lb)
    case 0x08: return 2;  // dewpoint
    case 0x09: return 1;  // count
    case 0x0A: return 3;  // energy
    case 0x0B: return 3;  // power
    case 0x0C: return 2;  // voltage (0.001 V)
    case 0x0D: return 2;  // PM2.5
    case 0x0E: return 2;  // PM10
    case 0x12: return 2;  // CO2
    case 0x13: return 2;  // TVOC
    case 0x14: return 2;  // moisture
    default: return -1;
  }
}

void parseBTHome(const uint8_t* d, int len, int rssi, int devIdx) {
  if (len < 1) return;
  uint8_t info = d[0];
  if (info & 0x20) return;  // encrypted payload, not supported here

  Reading r;
  bool got = false;
  int i = 1;
  while (i < len) {
    uint8_t id = d[i++];
    int n = bthomeLen(id);
    if (n < 0 || i + n > len) break;
    switch (id) {
      case 0x00:
        r.pid = d[i];
        r.hasPid = true;
        got = true;
        break;
      case 0x01:
        r.batt = d[i];
        r.hasBatt = true;
        got = true;
        break;
      case 0x02: {
        int16_t t = (int16_t)((uint16_t)d[i] | ((uint16_t)d[i + 1] << 8));
        r.temp = t / 100.0f;
        r.hasTemp = true;
        got = true;
        break;
      }
      case 0x03: {
        uint16_t h = (uint16_t)d[i] | ((uint16_t)d[i + 1] << 8);
        r.humi = h / 100.0f;
        r.hasHumi = true;
        got = true;
        break;
      }
      case 0x0C: {
        uint16_t v = (uint16_t)d[i] | ((uint16_t)d[i + 1] << 8);
        r.volt = v / 1000.0f;
        r.hasVolt = true;
        got = true;
        break;
      }
      default:
        break;
    }
    i += n;
  }

  if (got && r.hasTemp && r.hasHumi) {
    r.valid = true;
    r.rssi = rssi;
    r.stamp = millis();
    DeviceState& st = g_dev[devIdx];
    st.reading = r;
    st.newData = true;
#ifdef DEBUG_ADV
    Serial.printf("[ble] %s t=%.2f h=%.2f b=%d v=%.3f pid=%d rssi=%d\n",
                  DEVICES[devIdx].name, r.temp, r.humi, r.batt, r.volt, r.pid, r.rssi);
#endif
  }
}

void handleAdvertisement(const uint8_t* payload, int len, int rssi, int devIdx) {
  int i = 0;
  while (i + 1 < len) {
    uint8_t fieldLen = payload[i];
    if (fieldLen == 0) break;
    if (i + 1 + fieldLen > len) break;
    uint8_t type = payload[i + 1];
    const uint8_t* d = payload + i + 2;
    int dlen = fieldLen - 1;
    // AD type 0x16 = Service Data - 16-bit UUID
    if (type == 0x16 && dlen >= 3) {
      uint16_t uuid = (uint16_t)d[0] | ((uint16_t)d[1] << 8);
      if (uuid == 0xFCD2) {  // BTHome v2
        parseBTHome(d + 2, dlen - 2, rssi, devIdx);
      }
    }
    i += 1 + fieldLen;
  }
}

class ScanCallbacks : public BLEAdvertisedDeviceCallbacks {
  void onResult(BLEAdvertisedDevice dev) override {
    String mac = String(dev.getAddress().toString().c_str());
    mac.toUpperCase();
    int devIdx = -1;
    for (int i = 0; i < DEVICE_COUNT; i++) {
      if (mac.equalsIgnoreCase(DEVICES[i].mac)) {
        devIdx = i;
        break;
      }
    }
    if (devIdx < 0) return;
    uint8_t* payload = dev.getPayload();
    int len = (int)dev.getPayloadLength();
    if (!payload || len <= 0) return;
    handleAdvertisement(payload, len, dev.getRSSI(), devIdx);
  }
};

void ensureWifi() {
  if (WiFi.status() == WL_CONNECTED) return;
  unsigned long now = millis();
  if (g_lastWifiTry != 0 && now - g_lastWifiTry < 5000) return;
  g_lastWifiTry = now;
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  Serial.printf("[wifi] connecting to %s ...\n", WIFI_SSID);
}

// 看板服务定时往 TIME_TOPIC 发 epoch 秒数，设备订阅后 settimeofday 对时
void onMqttMessage(char* topic, uint8_t* payload, unsigned int len) {
  if (strcmp(topic, TIME_TOPIC) != 0) return;
  char buf[24];
  unsigned int n = len < sizeof(buf) - 1 ? len : (unsigned int)(sizeof(buf) - 1);
  memcpy(buf, payload, n);
  buf[n] = 0;
  unsigned long epoch = strtoul(buf, nullptr, 10);
  if (epoch > 1700000000UL) {
    struct timeval tv;
    tv.tv_sec = (time_t)epoch;
    tv.tv_usec = 0;
    settimeofday(&tv, nullptr);
    Serial.printf("[time] synced from mqtt: %lu\n", epoch);
  }
}

void ensureMqtt() {
  if (WiFi.status() != WL_CONNECTED || g_mqtt.connected()) return;
  unsigned long now = millis();
  if (g_lastMqttTry != 0 && now - g_lastMqttTry < 5000) return;
  g_lastMqttTry = now;

  const char* host = MQTT_HOSTS[g_hostIdx];
  g_mqtt.setServer(host, MQTT_PORT);
  bool ok;
  if (MQTT_USER[0] != '\0') {
    ok = g_mqtt.connect(MQTT_CLIENT_ID, MQTT_USER, MQTT_PASS, AVAIL_TOPIC, 0, true, "offline");
  } else {
    ok = g_mqtt.connect(MQTT_CLIENT_ID, nullptr, nullptr, AVAIL_TOPIC, 0, true, "offline");
  }
  if (ok) {
    g_mqtt.publish(AVAIL_TOPIC, "online", true);
    g_mqtt.subscribe(TIME_TOPIC);
    Serial.printf("[mqtt] connected to %s\n", host);
  } else {
    Serial.printf("[mqtt] %s connect failed rc=%d, trying next node\n", host, g_mqtt.state());
    g_hostIdx = (g_hostIdx + 1) % MQTT_HOST_COUNT;
  }
}

void publishReading(int devIdx) {
  if (!g_mqtt.connected()) return;
  const Reading& r = g_dev[devIdx].lastPub;
  char buf[340];
  int n = 0;
  unsigned long epoch = (unsigned long)time(nullptr);
  bool timeOk = epoch > 1700000000UL;  // 时间已同步
  n += snprintf(buf + n, sizeof(buf) - n, "{\"device\":\"%s\",\"mac\":\"%s\"", DEVICES[devIdx].name, DEVICES[devIdx].mac);
  if (timeOk) n += snprintf(buf + n, sizeof(buf) - n, ",\"ts\":%lu", epoch);
  if (r.hasTemp) n += snprintf(buf + n, sizeof(buf) - n, ",\"temperature\":%.2f", r.temp);
  if (r.hasHumi) n += snprintf(buf + n, sizeof(buf) - n, ",\"humidity\":%.2f", r.humi);
  if (r.hasBatt) n += snprintf(buf + n, sizeof(buf) - n, ",\"battery\":%d", r.batt);
  if (r.hasVolt) n += snprintf(buf + n, sizeof(buf) - n, ",\"voltage\":%.3f", r.volt);
  n += snprintf(buf + n, sizeof(buf) - n, ",\"rssi\":%d}", r.rssi);
  bool ok = g_mqtt.publish(DEVICES[devIdx].stateTopic, buf, false);
  Serial.printf("[mqtt] %s %s -> %s\n", ok ? "pub ok" : "pub FAIL", DEVICES[devIdx].stateTopic, buf);
}

bool valuesChanged(const Reading& r, const Reading& last) {
  if (r.hasTemp != last.hasTemp || r.hasHumi != last.hasHumi) return true;
  if (r.hasTemp && fabsf(r.temp - last.temp) > 0.005f) return true;
  if (r.hasHumi && fabsf(r.humi - last.humi) > 0.005f) return true;
  if (r.hasBatt != last.hasBatt) return true;
  if (r.hasBatt && r.batt != last.batt) return true;
  if (r.hasVolt != last.hasVolt) return true;
  if (r.hasVolt && fabsf(r.volt - last.volt) > 0.0005f) return true;
  return false;
}

void maybePublish() {
  uint32_t now = millis();
  for (int i = 0; i < DEVICE_COUNT; i++) {
    DeviceState& st = g_dev[i];
    if (!st.newData) continue;
    st.newData = false;
    if (!st.reading.valid) continue;

    bool pidChanged = (st.reading.hasPid && (!st.haveLastPid || st.reading.pid != st.lastPid));
    bool changed = !st.hasPublished || valuesChanged(st.reading, st.lastPub);
    bool heartbeat = st.hasPublished && (now - st.lastPublish >= MQTT_HEARTBEAT_MS);

    if (changed || pidChanged || heartbeat) {
      st.lastPub = st.reading;
      publishReading(i);
      st.hasPublished = true;
      st.lastPublish = now;
      if (st.reading.hasPid) {
        st.lastPid = st.reading.pid;
        st.haveLastPid = true;
      }
    }
  }
}

}  // namespace

void setup() {
  Serial.begin(115200);
  delay(200);
  Serial.println();
  Serial.println("[boot] ESP32 BTHome -> MQTT gateway (multi-device)");

  WiFi.mode(WIFI_STA);
  WiFi.persistent(false);
  WiFi.setAutoReconnect(true);
  configTime(0, 0, "ntp.aliyun.com", "ntp.tencent.com", "pool.ntp.org");
  ensureWifi();

  BLEDevice::init("thermo-gw");
  g_scan = BLEDevice::getScan();
  g_scan->setAdvertisedDeviceCallbacks(new ScanCallbacks(), true);
  g_scan->setActiveScan(false);  // passive scan, just listen
  g_scan->setInterval(100);
  g_scan->setWindow(100);

  g_mqtt.setServer(MQTT_HOSTS[0], MQTT_PORT);
  g_mqtt.setBufferSize(512);
  g_mqtt.setKeepAlive(30);
  g_mqtt.setCallback(onMqttMessage);

  setupHttpOta();
}

void loop() {
  // OTA 上传中：暂停蓝牙扫描，尽快喂 HTTP 数据
  if (g_otaMode) {
    g_http.handleClient();
    delay(1);
    return;
  }
  g_http.handleClient();

  ensureWifi();
  bool wifiUp = (WiFi.status() == WL_CONNECTED);
  if (wifiUp && !g_prevWifiConnected) {
    Serial.printf("[wifi] connected, ip=%s rssi=%d\n", WiFi.localIP().toString().c_str(), WiFi.RSSI());
  } else if (!wifiUp && g_prevWifiConnected) {
    Serial.println("[wifi] lost connection");
  }
  g_prevWifiConnected = wifiUp;

  ensureMqtt();
  g_mqtt.loop();

  if (g_scan != nullptr) {
    g_scan->start(1, false);  // blocking scan for 1 second, callbacks fire meanwhile
    g_scan->clearResults();
  }

  ensureMqtt();
  g_mqtt.loop();

  maybePublish();

  // 心跳：每台设备即使没有新广播/数值没变，也每 30 秒重发一次最新值
  if (g_mqtt.connected()) {
    uint32_t now = millis();
    for (int i = 0; i < DEVICE_COUNT; i++) {
      DeviceState& st = g_dev[i];
      if (st.hasPublished && (uint32_t)(now - st.lastPublish) >= MQTT_HEARTBEAT_MS) {
        publishReading(i);
        st.lastPublish = now;
      }
    }
  }
  delay(5);
}
