#!/usr/bin/env python3
"""温湿度看板服务：订阅 MQTT Broker 上 ESP32 网关发布的温湿度数据（支持多台设备），
并通过 http://localhost:8080 提供网页展示。

配置方式：优先读取项目根目录或 dashboard 目录的 .env 文件（可复制 .env.example 修改），
系统环境变量优先于 .env；也可直接修改本文件顶部常量。"""
import base64
import json
import os
import socket
import sqlite3
import sys
import threading
import time
import urllib.request
from collections import deque
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import paho.mqtt.client as mqtt

ROOT = Path(__file__).resolve().parent


def load_dotenv():
    """读取项目根目录或 dashboard 目录下的 .env（已存在的环境变量优先）。"""
    for candidate in (ROOT.parent / ".env", ROOT / ".env"):
        if not candidate.is_file():
            continue
        try:
            for line in candidate.read_text(encoding="utf-8-sig").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key, val = key.strip(), val.strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                    val = val[1:-1]
                if key:
                    os.environ.setdefault(key, val)
        except Exception as exc:
            print(f"[env] failed to load {candidate}: {exc}", flush=True)
        break


load_dotenv()

BROKER_HOSTS = [h.strip() for h in os.environ.get("MQTT_HOSTS", "127.0.0.1").split(",") if h.strip()]
BROKER_PORT = int(os.environ.get("MQTT_PORT", "1883"))
MQTT_USER = os.environ.get("MQTT_USER", "")
MQTT_PASS = os.environ.get("MQTT_PASS", "")
AVAIL_TOPIC = "thermometer/gateway/availability"  # 网关级在线状态（LWT 遗嘱）
TIME_TOPIC = "thermometer/time"                   # 定时给网关发时间，用于对时
HTTP_PORT = int(os.environ.get("DASH_PORT", "8080"))
HTTP_HOST = os.environ.get("DASH_HOST", "0.0.0.0")  # 默认允许局域网访问；只想本机用可设 DASH_HOST=127.0.0.1
# MQTT client_id 必须每个实例唯一：固定 ID 会被 RabbitMQ 按规范“顶号”，两个实例互踢、每 2 秒重连一次
CLIENT_ID = f"local-thermo-dashboard-{socket.gethostname().split('.')[0]}-{os.getpid()}"
MAX_HISTORY = 3000
DB_PATH = ROOT / "history.db"

# 设备清单（网关 payload 里也带 device / mac，这里用于初始展示和兜底）
DEVICES = [
    {"name": "thermometer-1", "mac": os.environ.get("DEVICE1_MAC", "AA:BB:CC:DD:EE:01"), "state_topic": "thermometer/1/state"},
    {"name": "thermometer-2", "mac": os.environ.get("DEVICE2_MAC", "AA:BB:CC:DD:EE:02"), "state_topic": "thermometer/2/state"},
]
STATE_TOPICS = {d["state_topic"]: d["name"] for d in DEVICES}
DEVICE_MACS = {d["name"]: d["mac"] for d in DEVICES}

# RabbitMQ 管理接口（用于查看队列里保存的消息记录）
RMQ_MGMT = os.environ.get("RMQ_MGMT", "http://127.0.0.1:15672")
RMQ_QUEUE = os.environ.get("RMQ_QUEUE", "thermo_state_log")
RMQ_AUTH = base64.b64encode(f"{MQTT_USER}:{MQTT_PASS}".encode()).decode()

lock = threading.Lock()
state = {
    "mqtt_connected": False,
    "broker": None,
    "gateway_availability": None,
    "gateway_last_seen": 0.0,
    "messages": 0,
    "started_at": time.time(),
    "devices": {
        d["name"]: {
            "name": d["name"],
            "mac": d["mac"],
            "latest": None,
            "last_seen": 0.0,
            "messages": 0,
            "history": deque(maxlen=MAX_HISTORY),
        }
        for d in DEVICES
    },
}


def init_db():
    conn = sqlite3.connect(DB_PATH, timeout=5)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(readings)").fetchall()]
    if cols and "device" not in cols:
        # 旧库（单设备）迁移：旧数据默认归到 thermometer-2
        conn.execute("ALTER TABLE readings RENAME TO readings_old")
        conn.execute(
            "CREATE TABLE readings (device TEXT NOT NULL, ts REAL NOT NULL, temperature REAL, humidity REAL, "
            "battery INTEGER, voltage REAL, rssi INTEGER, PRIMARY KEY (device, ts))"
        )
        conn.execute(
            "INSERT OR REPLACE INTO readings (device, ts, temperature, humidity, battery, voltage, rssi) "
            "SELECT 'thermometer-2', ts, temperature, humidity, battery, voltage, rssi FROM readings_old"
        )
        conn.execute("DROP TABLE readings_old")
    else:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS readings (device TEXT NOT NULL, ts REAL NOT NULL, temperature REAL, "
            "humidity REAL, battery INTEGER, voltage REAL, rssi INTEGER, PRIMARY KEY (device, ts))"
        )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_readings_dev_ts ON readings(device, ts)")
    conn.commit()
    conn.close()


def db_insert(device, p):
    try:
        conn = sqlite3.connect(DB_PATH, timeout=5)
        conn.execute(
            "INSERT OR REPLACE INTO readings (device, ts, temperature, humidity, battery, voltage, rssi) VALUES (?,?,?,?,?,?,?)",
            (device, p.get("ts"), p.get("temperature"), p.get("humidity"), p.get("battery"), p.get("voltage"), p.get("rssi")),
        )
        conn.commit()
        conn.close()
    except Exception as exc:
        print(f"[db] insert failed: {exc}", flush=True)


def history_query(device, t_from, t_to):
    conn = sqlite3.connect(DB_PATH, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            "SELECT MIN(ts) AS f, MAX(ts) AS l, COUNT(*) AS n FROM readings WHERE device = ?", (device,)
        ).fetchone()
        first, last, total = row["f"], row["l"], row["n"]
        span = max(1.0, t_to - t_from)
        bucket = 0.0
        if span > 86400:
            # 超过 1 天的范围做聚合，点数控制在 ~1200 以内
            bucket = span / 1200.0
            bucket = max(60.0, round(bucket / 60.0) * 60.0)
        pts = []
        if bucket <= 0:
            rows = conn.execute(
                "SELECT ts, temperature, humidity, battery, voltage, rssi FROM readings "
                "WHERE device = ? AND ts >= ? AND ts <= ? ORDER BY ts",
                (device, t_from, t_to),
            ).fetchall()
            for r in rows:
                pts.append({
                    "ts": r["ts"], "temperature": r["temperature"], "humidity": r["humidity"],
                    "battery": r["battery"], "voltage": r["voltage"], "rssi": r["rssi"],
                })
        else:
            rows = conn.execute(
                "SELECT (CAST(ts / ? AS INTEGER) * ?) AS b, AVG(temperature) AS t, AVG(humidity) AS h, "
                "AVG(battery) AS bat, AVG(rssi) AS rssi FROM readings "
                "WHERE device = ? AND ts >= ? AND ts <= ? GROUP BY b ORDER BY b",
                (bucket, bucket, device, t_from, t_to),
            ).fetchall()
            for r in rows:
                pts.append({
                    "ts": r["b"],
                    "temperature": round(r["t"], 2) if r["t"] is not None else None,
                    "humidity": round(r["h"], 2) if r["h"] is not None else None,
                    "battery": round(r["bat"]) if r["bat"] is not None else None,
                    "rssi": round(r["rssi"]) if r["rssi"] is not None else None,
                })
    finally:
        conn.close()
    return {
        "device": device, "from": t_from, "to": t_to, "bucket": bucket, "count": len(pts),
        "coverage": {"first": first, "last": last, "total": total},
        "points": pts,
    }


def on_connect(client, userdata, flags, reason_code, properties=None):
    ok = str(reason_code) == "Success"
    with lock:
        state["mqtt_connected"] = ok
        broker = state["broker"]
    if ok:
        client.subscribe(AVAIL_TOPIC, qos=0)
        for d in DEVICES:
            client.subscribe(d["state_topic"], qos=0)
        print(f"[mqtt] connected to {broker}", flush=True)
    else:
        print(f"[mqtt] connect refused: {reason_code}", flush=True)


def on_disconnect(client, userdata, *args):
    with lock:
        state["mqtt_connected"] = False
    print("[mqtt] disconnected", flush=True)


def on_message(client, userdata, msg):
    topic = msg.topic
    payload = msg.payload.decode("utf-8", "replace")
    now = time.time()
    point = None
    dev_name = None
    with lock:
        if topic == AVAIL_TOPIC:
            state["gateway_availability"] = payload
            state["gateway_last_seen"] = now
            return
        dev_name = STATE_TOPICS.get(topic)
        if dev_name is None:
            return
        try:
            data = json.loads(payload)
        except Exception:
            return
        if not isinstance(data, dict):
            return
        dev_ts = data.get("ts")
        if not isinstance(dev_ts, (int, float)) or dev_ts < 1700000000:
            dev_ts = now
        data["ts"] = dev_ts
        data.setdefault("device", dev_name)
        data.setdefault("mac", DEVICE_MACS.get(dev_name, ""))
        dev = state["devices"][dev_name]
        dev["latest"] = data
        dev["last_seen"] = now
        dev["messages"] += 1
        state["messages"] += 1

        hist = dev["history"]
        keys = ("temperature", "humidity", "battery", "voltage")
        if not hist or any(hist[-1].get(k) != data.get(k) for k in keys):
            point = {
                "ts": dev_ts,
                "temperature": data.get("temperature"),
                "humidity": data.get("humidity"),
                "battery": data.get("battery"),
                "voltage": data.get("voltage"),
                "rssi": data.get("rssi"),
            }
            hist.append(point)
    if point is not None and dev_name is not None:
        db_insert(dev_name, point)


def publish_time_loop(client):
    while True:
        try:
            if client.is_connected():
                client.publish(TIME_TOPIC, str(int(time.time())), qos=0, retain=True)
        except Exception:
            pass
        time.sleep(10)


def mqtt_loop():
    idx = 0
    while True:
        host = BROKER_HOSTS[idx % len(BROKER_HOSTS)]
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=CLIENT_ID)
        if MQTT_USER:
            client.username_pw_set(MQTT_USER, MQTT_PASS)
        client.on_connect = on_connect
        client.on_disconnect = on_disconnect
        client.on_message = on_message
        with lock:
            state["broker"] = host
        try:
            client.connect(host, BROKER_PORT, keepalive=30)
            threading.Thread(target=publish_time_loop, args=(client,), daemon=True).start()
            client.loop_forever(retry_first_connection=True)
        except Exception as exc:
            print(f"[mqtt] {host} connect failed: {exc}", flush=True)
        with lock:
            state["mqtt_connected"] = False
        idx += 1
        time.sleep(2)


def snapshot():
    now = time.time()
    with lock:
        devs = []
        for d in DEVICES:
            ds = state["devices"][d["name"]]
            latest = dict(ds["latest"]) if ds["latest"] else None
            last_seen = ds["last_seen"]
            devs.append({
                "name": ds["name"],
                "mac": ds["mac"],
                "last_seen": last_seen,
                "age": (now - last_seen) if last_seen else None,
                "messages": ds["messages"],
                "latest": latest,
            })
        return {
            "mqtt_connected": state["mqtt_connected"],
            "broker": state["broker"],
            "gateway_availability": state["gateway_availability"],
            "gateway_last_seen": state["gateway_last_seen"],
            "messages": state["messages"],
            "devices": devs,
            "server_time": now,
        }


def rmq_request(method, path, body=None, timeout=6):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(RMQ_MGMT + path, data=data, method=method)
    req.add_header("Authorization", "Basic " + RMQ_AUTH)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def queue_messages(count):
    qpath = "/api/queues/%2F/" + RMQ_QUEUE
    info = rmq_request("GET", qpath)
    total = info.get("messages", 0)
    # 管理接口的 get 是按队列顺序（最旧的先）取的，想拿到最新的需要多取一些再排序
    fetch_n = max(count, min(total, 1000))
    body = {"count": fetch_n, "ackmode": "ack_requeue_true", "encoding": "auto", "truncate": 50000}
    msgs = rmq_request("POST", qpath + "/get", body)
    items = []
    for m in msgs:
        payload = m.get("payload", "")
        obj = None
        if isinstance(payload, str):
            try:
                parsed = json.loads(payload)
                if isinstance(parsed, dict):
                    obj = parsed
            except Exception:
                pass
        items.append({
            "routing_key": m.get("routing_key"),
            "payload": obj,
            "raw": payload if isinstance(payload, str) else "",
        })

    # 有 ts 的按时间倒序排在最前（最新在前），没有 ts 的旧消息排在后面
    def ts_key(it):
        v = (it["payload"] or {}).get("ts", 0)
        return v if isinstance(v, (int, float)) else 0

    items.sort(key=ts_key, reverse=True)
    items = items[:count]
    return {
        "queue": RMQ_QUEUE,
        "exchange": "amq.topic",
        "routing_key": "thermometer.{1,2}.state",
        "total": total,
        "fetched_at": time.time(),
        "items": items,
    }


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def _send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path, _, query = self.path.split("?")[0], "", self.path.partition("?")[2]
        qs = {}
        for part in query.split("&"):
            if "=" in part:
                k, v = part.split("=", 1)
                qs[k] = v

        if path == "/api/state":
            self._send_json(snapshot())
            return
        if path == "/api/history":
            device = qs.get("device", DEVICES[0]["name"])
            if device not in DEVICE_MACS:
                device = DEVICES[0]["name"]
            try:
                t_from = float(qs.get("from", time.time() - 1800))
                t_to = float(qs.get("to", time.time()))
            except ValueError:
                t_from, t_to = time.time() - 1800, time.time()
            if t_to < t_from:
                t_from, t_to = t_to, t_from
            t_to = min(t_to, t_from + 366 * 86400)
            try:
                self._send_json(history_query(device, t_from, t_to))
            except Exception as exc:
                self._send_json({"error": str(exc)}, 200)
            return
        if path == "/api/queue/messages":
            count = 100
            try:
                if "count" in qs:
                    count = max(1, min(1000, int(qs["count"])))
            except ValueError:
                pass
            try:
                self._send_json(queue_messages(count))
            except Exception as exc:
                self._send_json({"error": str(exc), "fetched_at": time.time()}, 200)
            return
        super().do_GET()

    def log_message(self, fmt, *args):
        pass


class DashboardServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # 浏览器刷新/关页面会主动掐断连接（WinError 10053 等），属于正常现象，不打堆栈
        if isinstance(sys.exc_info()[1], (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


def port_in_use(host, port):
    probe_host = "127.0.0.1" if host in ("0.0.0.0", "", "::") else host
    try:
        with socket.create_connection((probe_host, port), timeout=0.5):
            return True
    except OSError:
        return False


def main():
    # Windows 的 SO_REUSEADDR 允许两个进程同时绑定同一端口，必须自己检查，挡住重复双击 start.bat
    if port_in_use(HTTP_HOST, HTTP_PORT):
        print(f"[http] 端口 {HTTP_PORT} 已被占用，看板应该已经在运行了，无需重复启动", flush=True)
        sys.exit(1)
    init_db()
    thread = threading.Thread(target=mqtt_loop, daemon=True)
    thread.start()
    httpd = DashboardServer((HTTP_HOST, HTTP_PORT), Handler)
    print(f"[http] dashboard listening on {HTTP_HOST}:{HTTP_PORT} -> http://localhost:{HTTP_PORT}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[http] 收到 Ctrl+C，看板已停止", flush=True)
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
