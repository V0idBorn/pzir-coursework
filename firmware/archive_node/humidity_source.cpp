#include "humidity_source.h"

#include <math.h>

namespace {

// One part of the scenario: `samples` readings going linearly from `from` to `to` %RH with
// uniform noise of ±`noise`, rounded to whole %RH like the DHT11 output. Segments with zero
// noise give exact boundary values.
struct Segment {
  uint16_t samples;
  float from;
  float to;
  float noise;
};

// 117 readings, 10 s apart: about 19.5 minutes. Comments give the expected rule reaction.
constexpr Segment SCENARIO[] = {
    {12, 50.0f, 51.0f, 0.3f},   // normal level; sample 5 is delivered twice (duplicate check)
    {6, 52.0f, 67.0f, 0.2f},    // humidity rises, the last reading is above 65 %RH
    {9, 66.5f, 67.0f, 0.3f},    // short burst: about 90 s above 65 %RH, too short for the rule
    {2, 65.0f, 65.0f, 0.0f},    // exactly 65.0 %RH: not "above", the 5-minute run restarts
    {2, 63.0f, 62.0f, 0.2f},
    {3, 64.0f, 66.0f, 0.0f},    // rises above 65 %RH again
    {45, 66.5f, 69.5f, 0.3f},   // sustained: samples 3–5 of it fail (gap), then 5 min → ON
    {20, 64.0f, 55.5f, 0.2f},   // the dehumidifier dries the room
    {2, 55.0f, 55.0f, 0.0f},    // exactly 55.0 %RH: not "below", the dehumidifier stays on
    {1, 54.0f, 54.0f, 0.0f},    // below 55 %RH → OFF
    {15, 53.0f, 50.0f, 0.3f},   // recovery to the normal level
};
constexpr size_t SEGMENT_COUNT = sizeof(SCENARIO) / sizeof(SCENARIO[0]);
constexpr size_t SUSTAINED_SEGMENT = 6;
constexpr size_t FAILED_OFFSETS[] = {3, 4, 5};    // three missed readings = a 40 s gap
constexpr size_t DUPLICATE_SAMPLE = 5;
constexpr uint32_t SCENARIO_SEED = 12;            // the variant number
constexpr float TEMPERATURE_C = 19.5f;
constexpr float TEMPERATURE_NOISE = 0.2f;

size_t scenarioLength() {
  size_t total = 0;
  for (const Segment& segment : SCENARIO) total += segment.samples;
  return total;
}

size_t segmentStart(size_t segmentIndex) {
  size_t start = 0;
  for (size_t i = 0; i < segmentIndex; i++) start += SCENARIO[i].samples;
  return start;
}

float roundToWhole(float value) { return roundf(value); }

}  // namespace

void ScenarioSource::begin() {
  random_ = SCENARIO_SEED;
  nextSample_ = 0;
}

// Linear congruential generator (Numerical Recipes constants): the same seed gives the same
// noise on every run, unlike esp_random().
float ScenarioSource::noise(float amplitude) {
  random_ = random_ * 1664525u + 1013904223u;
  return ((random_ >> 8) / float(1u << 24) * 2.0f - 1.0f) * amplitude;
}

Reading ScenarioSource::read() {
  lastSample_ = nextSample_;
  nextSample_ = (nextSample_ + 1) % scenarioLength();
  if (nextSample_ == 0) random_ = SCENARIO_SEED;

  size_t segmentIndex = 0;
  while (lastSample_ >= segmentStart(segmentIndex + 1)) segmentIndex++;
  const Segment& segment = SCENARIO[segmentIndex];
  size_t offset = lastSample_ - segmentStart(segmentIndex);

  float humidityNoise = noise(segment.noise);
  float temperatureNoise = noise(TEMPERATURE_NOISE);
  if (segmentIndex == SUSTAINED_SEGMENT) {
    for (size_t failed : FAILED_OFFSETS) {
      if (offset == failed) return {false, NAN, NAN};
    }
  }
  float position = segment.samples > 1 ? float(offset) / (segment.samples - 1) : 0.0f;
  float humidity = segment.from + (segment.to - segment.from) * position + humidityNoise;
  return {true, roundToWhole(humidity), roundf((TEMPERATURE_C + temperatureNoise) * 10.0f) / 10.0f};
}

bool ScenarioSource::repeatLastEvent() const { return lastSample_ == DUPLICATE_SAMPLE; }

Dht11Sensor::Dht11Sensor(uint8_t pin) : dht_(pin, DHT11) {}

void Dht11Sensor::begin() { dht_.begin(); }

Reading Dht11Sensor::read() {
  float humidity = dht_.readHumidity();
  float temperature = dht_.readTemperature();
  // The library returns NaN when the sensor does not answer or the checksum is wrong; a value
  // outside 0..100 %RH is a sensor fault as well.
  bool ok = !isnan(humidity) && !isnan(temperature) && humidity >= 0.0f && humidity <= 100.0f;
  return {ok, humidity, temperature};
}
