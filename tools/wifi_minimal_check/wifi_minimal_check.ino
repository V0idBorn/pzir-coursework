// Minimal board check without any coursework code: prints why the chip last reset, blinks the
// on-board LED with the radio off, then turns the radio on and scans for networks.
// If the reset reason after a reboot is "brownout", the supply sags when the radio starts.
#include <WiFi.h>
#include <esp_system.h>

constexpr uint8_t LED_PIN = 2;
constexpr int BLINKS = 5;
constexpr uint32_t BLINK_MS = 200;

const char* resetReasonName(esp_reset_reason_t reason) {
  switch (reason) {
    case ESP_RST_POWERON: return "power-on";
    case ESP_RST_SW: return "software restart";
    case ESP_RST_PANIC: return "crash (panic)";
    case ESP_RST_INT_WDT:
    case ESP_RST_TASK_WDT:
    case ESP_RST_WDT: return "watchdog";
    case ESP_RST_BROWNOUT: return "brownout (supply voltage too low)";
    case ESP_RST_EXT: return "reset pin (EN)";
    default: return "other";
  }
}

void setup() {
  Serial.begin(115200);
  delay(500);
  Serial.printf("\n=== minimal check, last reset: %s ===\n", resetReasonName(esp_reset_reason()));

  pinMode(LED_PIN, OUTPUT);
  for (int i = 0; i < BLINKS; i++) {
    digitalWrite(LED_PIN, HIGH);
    delay(BLINK_MS);
    digitalWrite(LED_PIN, LOW);
    delay(BLINK_MS);
  }
  Serial.println("1. CPU and LED work with the radio off");

  Serial.println("2. turning the radio on...");
  Serial.flush();
  WiFi.mode(WIFI_STA);
  Serial.println("3. radio is on, scanning...");
  int found = WiFi.scanNetworks();
  Serial.printf("4. scan done: %d networks\n", found);
  for (int i = 0; i < found; i++) {
    Serial.printf("   %2d dBm  channel %2d\n", WiFi.RSSI(i), WiFi.channel(i));
  }
  Serial.println("=== board OK: radio works from this supply ===");
}

void loop() {}
