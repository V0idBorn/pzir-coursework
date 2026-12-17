// Minimal board check for the Wemos D1 mini (ESP8266) without any coursework code: prints why the
// chip last reset, blinks the on-board LED with the radio off, scans for networks and joins the
// Wi-Fi network from wifi_secrets.h. Ends with "board OK" when the radio works from this supply.
#include <ESP8266WiFi.h>

#include "wifi_secrets.h"  // from firmware/archive_node, added with -I at build time

constexpr int BLINKS = 5;
constexpr uint32_t BLINK_MS = 200;
constexpr uint32_t JOIN_TIMEOUT_MS = 20000;

void blink() {
  pinMode(LED_BUILTIN, OUTPUT);
  for (int i = 0; i < BLINKS; i++) {
    digitalWrite(LED_BUILTIN, LOW);  // the D1 mini LED is active-low
    delay(BLINK_MS);
    digitalWrite(LED_BUILTIN, HIGH);
    delay(BLINK_MS);
  }
}

bool joinNetwork() {
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  uint32_t started = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - started < JOIN_TIMEOUT_MS) {
    delay(250);
  }
  return WiFi.status() == WL_CONNECTED;
}

void setup() {
  Serial.begin(115200);
  delay(500);
  Serial.printf("\n=== minimal check, last reset: %s ===\n", ESP.getResetReason().c_str());

  blink();
  Serial.println("1. CPU and LED work with the radio off");

  Serial.println("2. turning the radio on...");
  WiFi.mode(WIFI_STA);
  Serial.println("3. radio is on, scanning...");
  int found = WiFi.scanNetworks();
  Serial.printf("4. scan done: %d networks\n", found);

  Serial.println("5. joining the network...");
  if (!joinNetwork()) {
    Serial.printf("=== join failed, status %d ===\n", WiFi.status());
    return;
  }
  Serial.printf("6. connected, RSSI %d dBm\n", WiFi.RSSI());
  Serial.println("=== board OK: radio works from this supply ===");
}

void loop() {
  delay(5000);
  Serial.printf("still alive, %lu s, wifi %s, RSSI %d dBm\n", millis() / 1000,
                WiFi.status() == WL_CONNECTED ? "connected" : "disconnected", WiFi.RSSI());
}
