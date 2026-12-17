// archive-01: Wemos D1 mini (ESP8266) node of the archive humidity system (ПЗІР coursework,
// variant 12).
//
// Every 10 s the node takes a relative-humidity reading (DHT11 on D2 or the test scenario), stamps
// it with a UTC time from NTP and a UUID event_id, and publishes it to the EMQX Cloud broker over
// MQTT 3.1.1 + TLS 1.2 with QoS 1. It executes dehumidifier commands from archive-processor on the
// on-board LED (GPIO2) and answers each with an application-level ACK sent only after the output
// has been switched. A retained status message and a Last Will tell the processor whether the node
// is online.
#include <ArduinoJson.h>
#include <MQTT.h>
#include <ESP8266WiFi.h>
#include <WiFiClientSecure.h>
#include <sys/time.h>
#include <time.h>

#include <deque>

#include "broker_credentials.h"
#include "command_journal.h"
#include "config.h"
#include "humidity_source.h"
#include "wifi_secrets.h"

namespace {

constexpr int SCHEMA_VERSION = 1;
constexpr time_t VALID_TIME_AFTER = 1700000000;   // any NTP time is later than November 2023
constexpr size_t COMMAND_QUEUE_LENGTH = 8;
const char* OFFLINE_STATUS = "{\"schema_version\":1,\"device_id\":\"" DEVICE_ID "\",\"state\":\"offline\"}";

BearSSL::WiFiClientSecure tlsClient;
BearSSL::X509List trustedRoots(BROKER_ROOT_CA);
MQTTClient mqtt(MQTT_BUFFER_BYTES);
#if HUMIDITY_SOURCE_SIMULATED
ScenarioSource humiditySource;
#else
Dht11Sensor humiditySource(DHT11_DATA_PIN);
#endif
CommandJournal journal;
std::deque<String> offlineQueue;       // telemetry waiting for the broker, oldest first
std::deque<String> receivedCommands;   // filled by the MQTT callback, handled in loop()

bool dehumidifierOn = false;           // safe state after power-up: off
uint32_t sequence = 0;
uint32_t lastSampleMs = 0;
uint32_t lastConnectAttemptMs = 0;
bool clockWasSynced = false;
wl_status_t lastWifiStatus = WL_IDLE_STATUS;

// ---------- logging and time ----------

void logLine(const char* format, ...) {
  char text[256];
  va_list args;
  va_start(args, format);
  vsnprintf(text, sizeof(text), format, args);
  va_end(args);
  Serial.printf("[%9.3f] %s\n", millis() / 1000.0, text);
}

bool clockSynced() { return time(nullptr) > VALID_TIME_AFTER; }

String utcNow() {
  timeval now;
  gettimeofday(&now, nullptr);
  tm utc;
  gmtime_r(&now.tv_sec, &utc);
  char text[32];
  size_t length = strftime(text, sizeof(text), "%Y-%m-%dT%H:%M:%S", &utc);
  snprintf(text + length, sizeof(text) - length, ".%03ldZ", now.tv_usec / 1000);
  return String(text);
}

// Parses "YYYY-MM-DDTHH:MM:SS[.mmm]Z"; setup() sets the time zone to UTC, so mktime() interprets
// the fields as UTC.
bool parseUtc(const char* text, time_t& result) {
  tm fields = {};
  if (!text || sscanf(text, "%4d-%2d-%2dT%2d:%2d:%2d", &fields.tm_year, &fields.tm_mon, &fields.tm_mday,
                      &fields.tm_hour, &fields.tm_min, &fields.tm_sec) != 6) {
    return false;
  }
  fields.tm_year -= 1900;
  fields.tm_mon -= 1;
  result = mktime(&fields);
  return result > 0;
}

String newEventId() {
  uint8_t bytes[16];
  ESP.random(bytes, sizeof(bytes));   // hardware random number generator
  bytes[6] = (bytes[6] & 0x0F) | 0x40;   // UUID version 4
  bytes[8] = (bytes[8] & 0x3F) | 0x80;   // RFC 4122 variant
  char text[37];
  snprintf(text, sizeof(text), "%02x%02x%02x%02x-%02x%02x-%02x%02x-%02x%02x-%02x%02x%02x%02x%02x%02x", bytes[0],
           bytes[1], bytes[2], bytes[3], bytes[4], bytes[5], bytes[6], bytes[7], bytes[8], bytes[9], bytes[10],
           bytes[11], bytes[12], bytes[13], bytes[14], bytes[15]);
  return String(text);
}

// ---------- MQTT ----------

void publishStatus() {
  JsonDocument status;
  status["schema_version"] = SCHEMA_VERSION;
  status["device_id"] = DEVICE_ID;
  status["state"] = "online";
  status["dehumidifier"] = dehumidifierOn ? "on" : "off";
  status["firmware"] = FIRMWARE_VERSION;
  String payload;
  serializeJson(status, payload);
  bool sent = mqtt.publish(TOPIC_STATUS, payload, true, MQTT_QOS);
  logLine("status online dehumidifier=%s %s", dehumidifierOn ? "on" : "off", sent ? "published" : "NOT published");
}

void connectIfNeeded() {
  wl_status_t wifiStatus = WiFi.status();
  if (wifiStatus != lastWifiStatus) {
    if (wifiStatus == WL_CONNECTED) {
      logLine("wifi connected, ip %s, rssi %d dBm", WiFi.localIP().toString().c_str(), WiFi.RSSI());
    } else {
      logLine("wifi status %d", wifiStatus);
    }
    lastWifiStatus = wifiStatus;
  }
  if (wifiStatus != WL_CONNECTED || mqtt.connected() || !clockSynced()) return;
  if (millis() - lastConnectAttemptMs < RECONNECT_PERIOD_MS && lastConnectAttemptMs != 0) return;
  lastConnectAttemptMs = millis();
  logLine("mqtt connecting to %s:%u as %s, free heap %u B", BROKER_HOST, MQTT_PORT, DEVICE_ID,
          ESP.getFreeHeap());
  if (!mqtt.connect(DEVICE_ID, DEVICE_ID, DEVICE_PASSWORD)) {
    logLine("mqtt connect failed: error %d, return code %d", mqtt.lastError(), mqtt.returnCode());
    return;
  }
  bool subscribed = mqtt.subscribe(TOPIC_COMMAND, MQTT_QOS);
  logLine("mqtt connected; subscribe %s %s", TOPIC_COMMAND, subscribed ? "ok" : "FAILED");
  publishStatus();
}

void onMessage(String& topic, String& payload) {
  // The MQTT library must not publish from its callback, so commands wait for loop().
  if (topic != TOPIC_COMMAND) return;
  if (receivedCommands.size() >= COMMAND_QUEUE_LENGTH) {
    logLine("command queue full, message dropped");
    return;
  }
  receivedCommands.push_back(payload);
}

// ---------- telemetry ----------

bool publishTelemetry(const String& payload) {
  return mqtt.connected() && mqtt.publish(TOPIC_TELEMETRY, payload, false, MQTT_QOS);
}

void enqueueOffline(const String& payload) {
  if (offlineQueue.size() >= OFFLINE_QUEUE_LENGTH) {
    offlineQueue.pop_front();
    logLine("offline queue full, oldest reading dropped");
  }
  offlineQueue.push_back(payload);
}

void sampleAndPublish() {
  Reading reading = humiditySource.read();
  if (!reading.ok) {
    logLine("sensor read failed, no telemetry this period");
    return;
  }
  JsonDocument event;
  String eventId = newEventId();
  event["schema_version"] = SCHEMA_VERSION;
  event["event_id"] = eventId;
  event["device_id"] = DEVICE_ID;
  event["seq"] = ++sequence;
  event["observed_at"] = utcNow();
  event["metric"] = "relative_humidity";
  event["value"] = serialized(String(reading.humidity, 1));
  event["unit"] = "%RH";
  event["source"] = humiditySource.sourceName();
  event["temperature_c"] = serialized(String(reading.temperature, 1));
  String payload;
  serializeJson(event, payload);

  if (!offlineQueue.empty() || !publishTelemetry(payload)) {
    enqueueOffline(payload);
    logLine("telemetry seq=%lu %.1f %%RH queued offline (%u waiting)", sequence, reading.humidity,
            offlineQueue.size());
    return;
  }
  logLine("telemetry seq=%lu %.1f %%RH event=%s published", sequence, reading.humidity, eventId.c_str());
  if (humiditySource.repeatLastEvent()) {
    bool again = publishTelemetry(payload);
    logLine("telemetry seq=%lu event=%s published AGAIN (duplicate check) %s", sequence, eventId.c_str(),
            again ? "ok" : "failed");
  }
}

void flushOfflineQueue() {
  if (offlineQueue.empty() || !mqtt.connected()) return;
  if (publishTelemetry(offlineQueue.front())) {
    offlineQueue.pop_front();
    logLine("queued reading delivered (%u left)", offlineQueue.size());
  }
}

// ---------- commands ----------

// Switches the output and reads it back, so the ACK reports the real pin state.
void setDehumidifier(bool on) {
  digitalWrite(DEHUMIDIFIER_LED_PIN, on ? LED_ON_LEVEL : !LED_ON_LEVEL);
  dehumidifierOn = digitalRead(DEHUMIDIFIER_LED_PIN) == LED_ON_LEVEL;
}

// Returns nullptr for a valid command or the reason it is rejected.
const char* rejectionReason(const JsonDocument& command) {
  if (command["schema_version"] != SCHEMA_VERSION) return "bad_schema";
  if (command["device_id"] != DEVICE_ID) return "wrong_device";
  const char* action = command["action"];
  if (!action || (strcmp(action, "dehumidifier_on") != 0 && strcmp(action, "dehumidifier_off") != 0)) {
    return "bad_action";
  }
  time_t expiresAt;
  if (!parseUtc(command["expires_at"], expiresAt)) return "bad_expires_at";
  if (!clockSynced()) return "no_clock";
  if (time(nullptr) > expiresAt) return "expired";
  return nullptr;
}

void sendAck(const JournalEntry& entry, bool duplicate) {
  JsonDocument ack;
  ack["schema_version"] = SCHEMA_VERSION;
  ack["command_id"] = entry.commandId;
  ack["device_id"] = DEVICE_ID;
  ack["status"] = entry.applied ? "applied" : "rejected";
  if (entry.applied) {
    ack["reason"] = nullptr;
  } else {
    ack["reason"] = entry.reason;
  }
  ack["duplicate"] = duplicate;
  ack["dehumidifier"] = entry.dehumidifierOn ? "on" : "off";
  ack["ack_at"] = utcNow();
  String payload;
  serializeJson(ack, payload);
  bool sent = mqtt.publish(TOPIC_ACK, payload, false, MQTT_QOS);
  logLine("ack command=%s status=%s duplicate=%s %s", entry.commandId, entry.applied ? "applied" : "rejected",
          duplicate ? "yes" : "no", sent ? "published" : "NOT published");
}

void handleCommand(const String& payload) {
  JsonDocument command;
  DeserializationError error = deserializeJson(command, payload);
  if (error) {
    logLine("command ignored: not JSON (%s)", error.c_str());
    return;
  }
  const char* commandId = command["command_id"];
  if (!commandId || strlen(commandId) == 0 || strlen(commandId) > MAX_ID_LENGTH) {
    logLine("command ignored: no valid command_id");
    return;
  }
  JournalEntry entry;
  if (journal.find(commandId, entry)) {
    logLine("command=%s already handled, not executed again", commandId);
    sendAck(entry, true);
    return;
  }
  entry = {};
  strlcpy(entry.commandId, commandId, sizeof(entry.commandId));
  const char* reason = rejectionReason(command);
  if (reason) {
    strlcpy(entry.reason, reason, sizeof(entry.reason));
    entry.applied = false;
    logLine("command=%s rejected: %s", commandId, reason);
  } else {
    bool turnOn = strcmp(command["action"], "dehumidifier_on") == 0;
    setDehumidifier(turnOn);
    entry.applied = dehumidifierOn == turnOn;
    logLine("command=%s %s -> LED (GPIO%u) %s", commandId, (const char*)command["action"], DEHUMIDIFIER_LED_PIN,
            dehumidifierOn ? "on" : "off");
  }
  entry.dehumidifierOn = dehumidifierOn;
  journal.remember(entry);
  sendAck(entry, false);
  if (entry.applied) publishStatus();
}

void handleReceivedCommands() {
  while (!receivedCommands.empty()) {
    String payload = receivedCommands.front();
    receivedCommands.pop_front();
    handleCommand(payload);
  }
}

}  // namespace

void setup() {
  Serial.begin(115200);
  Serial.println();   // ends the line of boot-loader output printed at another baud rate
  pinMode(DEHUMIDIFIER_LED_PIN, OUTPUT);
  setDehumidifier(false);
  journal.begin();
  humiditySource.begin();
  logLine("boot: %s firmware %s, humidity source %s", DEVICE_ID, FIRMWARE_VERSION, humiditySource.sourceName());

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  configTime("UTC0", "pool.ntp.org", "time.google.com");

  tlsClient.setTrustAnchors(&trustedRoots);   // the broker certificate must chain to this root
  mqtt.begin(BROKER_HOST, MQTT_PORT, tlsClient);
  mqtt.setKeepAlive(MQTT_KEEPALIVE_S);
  mqtt.setCleanSession(true);
  mqtt.setWill(TOPIC_STATUS, OFFLINE_STATUS, true, MQTT_QOS);
  mqtt.onMessage(onMessage);
}

void loop() {
  mqtt.loop();
  if (!clockWasSynced && clockSynced()) {
    clockWasSynced = true;
    logLine("ntp time %s", utcNow().c_str());
  }
  connectIfNeeded();
  handleReceivedCommands();
  if (clockSynced() && millis() - lastSampleMs >= SAMPLE_PERIOD_MS) {
    lastSampleMs = millis();
    sampleAndPublish();
  }
  flushOfflineQueue();
}
