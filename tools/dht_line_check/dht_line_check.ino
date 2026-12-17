// Electrical check of the DHT data line on GPIO4, then a reading with the Adafruit DHT library.
//
// A DHT module holds DATA high through its own pull-up resistor when it is powered. With the
// ESP32's weak internal pull-down enabled, GPIO4 therefore reads HIGH only if the DATA wire is in
// place and the module has power; LOW means a missing DATA contact or an unpowered module.

#include <DHT.h>

const uint8_t DATA_PIN = 4;
const uint32_t POLL_PERIOD_MS = 3000;

DHT dht11(DATA_PIN, DHT11);
DHT dht22(DATA_PIN, DHT22);

int levelWith(uint8_t mode) {
  pinMode(DATA_PIN, mode);
  delay(5);
  return digitalRead(DATA_PIN);
}

void printReading(const char* model, DHT& sensor) {
  float humidity = sensor.readHumidity(true);
  float temperature = sensor.readTemperature(false, true);
  if (isnan(humidity) || isnan(temperature)) {
    Serial.printf("  %s library read: no valid answer\n", model);
  } else {
    Serial.printf("  %s library read: humidity %.1f %%RH, temperature %.1f C\n", model, humidity, temperature);
  }
}

void setup() {
  Serial.begin(115200);
  delay(2000);
  dht11.begin();
  dht22.begin();
  Serial.println("\nDHT data line check on GPIO4");
}

void loop() {
  int pulledDown = levelWith(INPUT_PULLDOWN);
  int pulledUp = levelWith(INPUT_PULLUP);
  Serial.printf("[%lu s] GPIO4 with pull-down: %s, with pull-up: %s -> %s\n", millis() / 1000,
                pulledDown ? "HIGH" : "LOW", pulledUp ? "HIGH" : "LOW",
                pulledDown ? "module pull-up present (DATA wired, module powered)"
                           : (pulledUp ? "nothing drives the line (DATA not connected or module unpowered)"
                                       : "line held LOW (short to GND or sensor stuck)"));
  printReading("DHT11", dht11);
  delay(POLL_PERIOD_MS);
  printReading("DHT22", dht22);
  delay(POLL_PERIOD_MS);
}
