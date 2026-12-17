// Results of the last commands, kept in flash (EEPROM emulation) so that a command delivered again
// (QoS 1 redelivery, processor resend, or after a reboot) is answered but never executed twice.
#pragma once

#include <Arduino.h>

#include "config.h"

struct JournalEntry {
  char commandId[MAX_ID_LENGTH + 1];
  bool applied;          // false: the command was rejected
  bool dehumidifierOn;   // state after the command
  char reason[16];       // rejection reason, empty if applied
};

class CommandJournal {
 public:
  void begin();
  // Copies the stored result into `entry` and returns true if the command is known.
  bool find(const char* commandId, JournalEntry& entry) const;
  void remember(const JournalEntry& entry);

 private:
  static constexpr size_t CAPACITY = 16;
  struct Contents {
    uint32_t marker;     // tells a written journal from erased or foreign flash contents
    JournalEntry entries[CAPACITY];
    uint8_t next;
  };
  Contents contents_ = {};
};
