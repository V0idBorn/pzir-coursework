// Finds the GPIO the DHT module's DATA wire actually reaches.
//
// A powered DHT module pulls DATA high through its own resistor, which beats the ESP32's weak
// internal pull-down. So with the pull-down enabled on every free GPIO, the pin that reads HIGH is
// the one wired to DATA. No pin reading HIGH means the module has no power or DATA is not wired.

// Free GPIOs with an internal pull-down. Excluded: 0 (BOOT button pull-up), 1/3 (USB serial),
// 6-11 (flash) and 34-39 (no internal pull resistors).
const uint8_t CANDIDATE_PINS[] = {2, 4, 5, 12, 13, 14, 15, 16, 17, 18, 19, 21, 22, 23, 25, 26, 27, 32, 33};
const uint32_t SCAN_PERIOD_MS = 2000;

void setup() {
  Serial.begin(115200);
  delay(1000);
  Serial.println("\nDHT DATA pin finder");
}

void loop() {
  for (uint8_t pin : CANDIDATE_PINS) pinMode(pin, INPUT_PULLDOWN);
  delay(10);
  Serial.printf("[%lu s] pins pulled HIGH:", millis() / 1000);
  int found = 0;
  for (uint8_t pin : CANDIDATE_PINS) {
    if (digitalRead(pin) == HIGH) {
      Serial.printf(" GPIO%u", pin);
      found++;
    }
  }
  Serial.println(found ? "" : " none (module unpowered or DATA not wired to any free pin)");
  delay(SCAN_PERIOD_MS);
}
