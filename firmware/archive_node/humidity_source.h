// Sources of relative-humidity readings: the DHT11 on GPIO4 or the reproducible test scenario.
#pragma once

#include <Arduino.h>
#include <DHT.h>

struct Reading {
  bool ok;              // false: the sensor did not answer or the checksum failed
  float humidity;       // %RH; the DHT11 resolves 1 %RH
  float temperature;    // °C, measured but not used by the rule
};

class HumiditySource {
 public:
  virtual ~HumiditySource() = default;
  virtual void begin() = 0;
  virtual Reading read() = 0;
  // "sensor" or "simulated": goes into the source field of every telemetry message.
  virtual const char* sourceName() const = 0;
  // True if the reading just taken must also be published a second time with the same
  // event_id (the scenario's duplicate-delivery check). The real sensor never asks for it.
  virtual bool repeatLastEvent() const { return false; }
};

// Replays the variant 12 test scenario in the DHT11 format (whole %RH): normal level, a short
// humid burst, a sustained humid period with three failed readings, drying, the 55 %RH boundary
// and recovery. A fixed seed makes the noise identical on every run; after the last sample the
// scenario starts again.
class ScenarioSource : public HumiditySource {
 public:
  void begin() override;
  Reading read() override;
  const char* sourceName() const override { return "simulated"; }
  bool repeatLastEvent() const override;
  size_t sampleIndex() const { return lastSample_; }

 private:
  float noise(float amplitude);
  uint32_t random_ = 0;
  size_t nextSample_ = 0;
  size_t lastSample_ = 0;
};

// Reads the real DHT11 with the Adafruit DHT library.
class Dht11Sensor : public HumiditySource {
 public:
  explicit Dht11Sensor(uint8_t pin);
  void begin() override;
  Reading read() override;
  const char* sourceName() const override { return "sensor"; }

 private:
  DHT dht_;
};
