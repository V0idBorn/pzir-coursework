// Build-time configuration of the archive-01 node (variant 12, «Вологість архіву»).
#pragma once

#include <Arduino.h>

#define FIRMWARE_VERSION "1.0.0"

// Device identity: MQTT client ID, broker username and the device_id in every payload.
#define DEVICE_ID "archive-01"
#define TOPIC_TELEMETRY "pzir/course/" DEVICE_ID "/telemetry"
#define TOPIC_COMMAND "pzir/course/" DEVICE_ID "/command"
#define TOPIC_ACK "pzir/course/" DEVICE_ID "/ack"
#define TOPIC_STATUS "pzir/course/" DEVICE_ID "/status"

// Humidity source. By default the node reads the DHT11 on D2 (source="sensor"). A build with
// -DHUMIDITY_SOURCE_SIMULATED=1 replays the built-in test scenario instead (source="simulated").
#ifndef HUMIDITY_SOURCE_SIMULATED
#define HUMIDITY_SOURCE_SIMULATED 0
#endif

// Wemos D1 mini (ESP8266) pins.
constexpr uint8_t DHT11_DATA_PIN = D2;           // GPIO4
constexpr uint8_t DEHUMIDIFIER_LED_PIN = LED_BUILTIN;  // GPIO2, blue LED standing in for the dehumidifier
constexpr uint8_t LED_ON_LEVEL = LOW;            // the D1 mini LED is wired to 3V3 and lights on LOW

constexpr uint32_t SAMPLE_PERIOD_MS = 10000;     // the DHT11 needs > 2 s between readings, > 5 s advised
constexpr uint16_t MQTT_PORT = 8883;             // MQTT over TLS
constexpr int MQTT_QOS = 1;
constexpr int MQTT_KEEPALIVE_S = 30;
constexpr int MQTT_BUFFER_BYTES = 1024;          // also the processor's payload limit
constexpr uint32_t RECONNECT_PERIOD_MS = 5000;
constexpr size_t OFFLINE_QUEUE_LENGTH = 30;      // readings kept while the broker is unreachable
constexpr size_t MAX_ID_LENGTH = 40;             // command_id limit of the contract
