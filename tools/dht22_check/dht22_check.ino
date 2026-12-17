// DHT22 wiring check for the coursework board (ESP32 DevKit V1).
//
// Every 3 s the sketch polls a DHT22 on every GPIO that can drive the data line and prints, per
// pin, whether a sensor answered and what it measured. The expected wiring is DATA -> GPIO4
// (D4), VCC -> 3V3, GND -> GND, so a healthy setup reports a valid reading on GPIO4 only.
// No library is needed: the one-wire DHT protocol is timed directly, which also lets the sketch
// tell "no answer" (wrong pin, no power) from "checksum error" (bad contact, no pull-up).
// A DHT11 answers the same protocol; the sketch recognises it by its data format and says so.

const uint8_t EXPECTED_PIN = 4;
// GPIO 6-11 belong to the flash, 1/3 to the USB serial port and 34-39 cannot output.
const uint8_t CANDIDATE_PINS[] = {4, 2, 5, 13, 14, 15, 16, 17, 18, 19, 21, 22, 23, 25, 26, 27, 32, 33};
const uint32_t POLL_PERIOD_MS = 3000;     // the DHT22 needs at least 2 s between readings
// Host start pulse: the DHT11 needs >= 18 ms, the DHT22 accepts 0.8-20 ms, so 19 ms wakes both.
const uint32_t START_SIGNAL_US = 19000;
const uint16_t DHT22_MAX_RAW_HUMIDITY = 1000;  // 100.0 %RH in DHT22 tenths
const uint32_t TIMEOUT_US = 200;          // longest wait for one edge of the answer
const uint32_t BIT_ONE_THRESHOLD_US = 48; // high pulse: ~27 us means 0, ~70 us means 1

enum class Answer { None, ChecksumError, Valid };

struct Reading {
  Answer answer;
  const char* model;
  float humidity;
  float temperature;
};

portMUX_TYPE timingLock = portMUX_INITIALIZER_UNLOCKED;

// Microseconds until the pin leaves `level`, or -1 after TIMEOUT_US.
int32_t waitWhile(uint8_t pin, int level) {
  uint32_t start = micros();
  while (digitalRead(pin) == level) {
    if (micros() - start > TIMEOUT_US) return -1;
  }
  return micros() - start;
}

Reading readDht22(uint8_t pin) {
  uint8_t bytes[5] = {0};
  pinMode(pin, OUTPUT);
  digitalWrite(pin, LOW);
  delayMicroseconds(START_SIGNAL_US);
  pinMode(pin, INPUT_PULLUP);

  bool answered = true;
  portENTER_CRITICAL(&timingLock);
  // The sensor answers with ~80 us low and ~80 us high, then sends 40 bits.
  if (waitWhile(pin, HIGH) < 0 || waitWhile(pin, LOW) < 0 || waitWhile(pin, HIGH) < 0) {
    answered = false;
  }
  for (int bit = 0; answered && bit < 40; bit++) {
    int32_t high;
    if (waitWhile(pin, LOW) < 0 || (high = waitWhile(pin, HIGH)) < 0) {
      answered = false;
      break;
    }
    bytes[bit / 8] = (bytes[bit / 8] << 1) | (high > BIT_ONE_THRESHOLD_US ? 1 : 0);
  }
  portEXIT_CRITICAL(&timingLock);
  pinMode(pin, INPUT);

  if (!answered) return {Answer::None, "", NAN, NAN};
  if (((bytes[0] + bytes[1] + bytes[2] + bytes[3]) & 0xFF) != bytes[4]) {
    return {Answer::ChecksumError, "", NAN, NAN};
  }
  return decode(bytes);
}

// The DHT22 sends humidity in tenths (<= 1000); the DHT11 sends whole and decimal parts in
// separate bytes, which read as tenths give far more than 100 %RH.
Reading decode(const uint8_t bytes[5]) {
  uint16_t rawHumidity = (bytes[0] << 8) | bytes[1];
  if (rawHumidity > DHT22_MAX_RAW_HUMIDITY) {
    float temperature = (bytes[2] & 0x7F) + bytes[3] / 10.0;
    return {Answer::Valid, "DHT11", bytes[0] + bytes[1] / 10.0f, (bytes[2] & 0x80) ? -temperature : temperature};
  }
  float temperature = (((bytes[2] & 0x7F) << 8) | bytes[3]) / 10.0;
  return {Answer::Valid, "DHT22", rawHumidity / 10.0f, (bytes[2] & 0x80) ? -temperature : temperature};
}

void printReading(uint8_t pin, const Reading& reading) {
  Serial.printf("  GPIO%-2u %s ", pin, pin == EXPECTED_PIN ? "(expected)" : "          ");
  switch (reading.answer) {
    case Answer::Valid:
      Serial.printf("OK (%s): humidity %.1f %%RH, temperature %.1f C\n", reading.model, reading.humidity,
                    reading.temperature);
      break;
    case Answer::ChecksumError:
      Serial.println("answer received, but the checksum is wrong (loose contact or no pull-up)");
      break;
    case Answer::None:
      break;
  }
}

void setup() {
  Serial.begin(115200);
  delay(2000);  // the DHT22 needs ~1 s after power-up before the first reading
  Serial.println("\nDHT22 wiring check: DATA must be on GPIO4 (D4), VCC on 3V3, GND on GND");
}

void loop() {
  Serial.printf("[%lu s] scan:\n", millis() / 1000);
  int responding = 0;
  for (uint8_t pin : CANDIDATE_PINS) {
    Reading reading = readDht22(pin);
    if (reading.answer == Answer::None) continue;
    responding++;
    printReading(pin, reading);
  }
  if (responding == 0) {
    Serial.println("  no DHT22 answered on any pin: check VCC/GND, the DATA wire and the module orientation");
  }
  delay(POLL_PERIOD_MS);
}
