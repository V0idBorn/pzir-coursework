#include "command_journal.h"

#include <EEPROM.h>

namespace {
constexpr uint32_t JOURNAL_MARKER = 0x314E524A;  // "JRN1"
}  // namespace

void CommandJournal::begin() {
  EEPROM.begin(sizeof(Contents));
  EEPROM.get(0, contents_);
  if (contents_.marker != JOURNAL_MARKER || contents_.next >= CAPACITY) {
    contents_ = {};
    contents_.marker = JOURNAL_MARKER;
  }
}

bool CommandJournal::find(const char* commandId, JournalEntry& entry) const {
  for (const JournalEntry& stored : contents_.entries) {
    if (stored.commandId[0] != '\0' && strcmp(stored.commandId, commandId) == 0) {
      entry = stored;
      return true;
    }
  }
  return false;
}

void CommandJournal::remember(const JournalEntry& entry) {
  contents_.entries[contents_.next] = entry;
  contents_.next = (contents_.next + 1) % CAPACITY;
  // Each commit rewrites one 4 KB flash sector; commands come minutes apart, so wear is negligible.
  EEPROM.put(0, contents_);
  EEPROM.commit();
}
