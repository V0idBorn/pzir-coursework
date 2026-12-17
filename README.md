# Archive humidity node: ПЗІР coursework, variant 12

An IoT system that watches the relative humidity of an archive room and controls a dehumidifier:

- **archive-01** is a Wemos D1 mini (ESP8266) with a DHT11 sensor. Its on-board LED stands in for
  the dehumidifier.
- **EMQX Cloud Serverless** is the MQTT broker.
- **archive-processor** runs on a PC. It validates and stores the events, applies the rule and
  issues commands.
- A local **API and dashboard** show the current state, the history and where each value came
  from.

**Variant 12 rule.** Above 65 %RH for 5 minutes, turn the dehumidifier on. Below 55 %RH, turn it
off.

```
DHT11 ─► archive-01 ──MQTT/TLS 8883, QoS 1──► EMQX Cloud ──► archive-processor ─► SQLite ─► API / dashboard
          ▲   LED (dehumidifier)                                │ rule
          └───────────── command ◄──────────── EMQX Cloud ◄─────┘
          └───────────── ACK ─────────────────► EMQX Cloud ─────► archive-processor
```

## Deviations from the assignment

The assignment names an ESP32 DevKit V1, a DHT22 and AWS IoT Core. Three substitutions were made,
and the teacher has to approve them.

| Assignment | Used | Reason |
| --- | --- | --- |
| ESP32 DevKit V1 | Wemos D1 mini (ESP8266) | The ESP32 board browns out every time its radio starts, even with a minimal sketch (`tools/wifi_minimal_check`), on three USB ports and two cables. |
| DHT22 | DHT11 | Only a DHT11 was available. It uses the same single-wire protocol; its accuracy is ±5 %RH at 25 °C and it reports whole %RH. |
| AWS IoT Core, X.509 per client | EMQX Cloud Serverless, password per client and topic ACL | AWS did not accept the student's Ukrainian bank card. EMQX Serverless is free without a card. |

## Repository layout

| Path | Content |
| --- | --- |
| `firmware/archive_node/` | Firmware: sampling, UUID event_id, NTP time, MQTT over TLS, offline queue, commands with ACK, command journal in flash |
| `processor/` | `contract.py` (message validation), `policy.py` (the rule), `store.py` (SQLite), `handler.py` (event handling), `processor.py` (MQTT), `api.py` + `dashboard.html` |
| `processor/tests/` | 26 unit tests: the T1–T10 matrix, the rule, the API |
| `broker/` | `setup_credentials.py` (passwords, root CA, settings files), `check_access.py` (checks the ACL against the broker) |
| `tools/` | `inject_faults.py` (faulty messages for T5, T6, T9), board and sensor checks |
| `runs/` | Scripts of the recorded end-to-end runs; output goes to `runs/out/` |

## Versions

| Component | Version |
| --- | --- |
| arduino-cli | 1.6.0 |
| ESP8266 Arduino core | esp8266:esp8266 3.1.2, board `d1_mini` |
| Arduino libraries | MQTT (256dpi) 2.6.0, ArduinoJson 7.4.3, DHT sensor library 1.4.7, Adafruit Unified Sensor 1.1.15 |
| Python | 3.12, with the packages in `requirements.txt` (paho-mqtt 2.2.0, pyserial 3.5) |
| Broker | EMQX Cloud Serverless, eu-central-1, MQTT 3.1.1 over TLS on port 8883 |

## Wiring

| DHT11 | D1 mini |
| --- | --- |
| DATA | D2 (GPIO4) |
| VCC | 3V3 |
| GND | G |

The dehumidifier is the on-board LED on GPIO2 (D4). It is active-low.

## Reproducing

### 1. Tools

```
arduino-cli config add board_manager.additional_urls https://arduino.esp8266.com/stable/package_esp8266com_index.json
arduino-cli core update-index
arduino-cli core install esp8266:esp8266@3.1.2
arduino-cli lib install "MQTT@2.6.0" "ArduinoJson@7.4.3" "DHT sensor library@1.4.7" "Adafruit Unified Sensor@1.1.15"
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

### 2. Wi-Fi and broker

1. Copy `firmware/archive_node/wifi_secrets.example.h` to `wifi_secrets.h` and enter a 2.4 GHz
   network.
2. Create a Serverless deployment in EMQX Cloud and run:
   `python broker/setup_credentials.py <deployment address>`
3. In the EMQX console, enter the users and the access rules that the script prints. The
   passwords are in `broker/credentials.env`.
4. Check the rules against the broker: `python broker/check_access.py`. All 16 checks must pass.

Neither the generated files (`broker/credentials.env`, `broker/ca.pem`,
`firmware/archive_node/broker_credentials.h`, `processor/settings.env`) nor `wifi_secrets.h` are
committed.

### 3. Firmware

```
arduino-cli compile --fqbn esp8266:esp8266:d1_mini -u -p COM6 firmware/archive_node
```

This build reads the real DHT11 and sends `source: "sensor"`. To replay the reproducible test
scenario instead (117 readings, `source: "simulated"`), add:
`--build-property "compiler.cpp.extra_flags=-DHUMIDITY_SOURCE_SIMULATED=1"`.

The Serial log runs at 115200 baud.

### 4. Processor and dashboard

```
cd processor
python processor.py      # connects to the broker; keeps the database in archive.db
python api.py            # http://127.0.0.1:8080/  (dashboard) and /api/...
```

API routes:
- `/api/devices/archive-01/latest`
- `/api/devices/archive-01/events?limit=N`
- `/api/devices/archive-01/commands`
- `/api/devices/archive-01/state`
- `/api/rejections`

### 5. Tests

```
cd processor
python -m unittest discover -s tests
```

The recorded end-to-end runs work with the real board, broker and processor:
- `python runs/run1_scenario.py` needs the scenario build and an empty database.
- `python runs/run2_no_ack.py` needs the sensor build.

Each script describes its steps and expected results in its docstring.

## Message contract

**Topics.** All topics are `pzir/course/<device>/{telemetry,command,ack,status}`, with QoS 1.

**Telemetry.** Each reading has these fields:
- `schema_version`
- `event_id` (UUID v4)
- `device_id`
- `seq`
- `observed_at` (UTC, RFC 3339, ms)
- `metric` (`relative_humidity`)
- `value`
- `unit` (`%RH`)
- `source` (`sensor` | `simulated`)
- `temperature_c`

**Processor checks.** The processor rejects a message, with a recorded reason, when:
- a field is missing or has the wrong type;
- the unit is wrong;
- the device_id differs from the topic;
- the reading is more than 30 s in the future.

A reading older than 120 s is stored as `late` and does not drive the rule. A repeated event_id is
stored once.

**Commands.** Each command carries `command_id`, `action` and `expires_at`. The device answers
with an ACK only after the output is switched and read back. Without an ACK within 10 s, the
command becomes `unknown`, never `applied`. The device keeps the last 16 command results in
flash, so a repeated command_id is answered again but never executed twice.

## Limitations

- Telemetry is not stored on the device across power loss. The offline queue (30 readings) lives
  in RAM.
- The DHT11 resolution is 1 %RH, so the thresholds 55 and 65 %RH are compared with whole
  numbers.
- The processor uses a clean MQTT session. Telemetry published while it is stopped is not
  replayed.
- EMQX Serverless authenticates by username. A client ID is not bound to a username, so the IDs
  follow the usernames only by convention.
