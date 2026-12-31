// Copyright (C) 2024, Mark Qvist
// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

// The loop owns both the serial decoder and the TX queue. No ISR writes
// here. A pending reservation follows the committed bytes in the byte ring.
// A drain advances the head without releasing that reservation.
class TxPacketQueue {
  static_assert(CONFIG_QUEUE_SIZE >= MTU && CONFIG_QUEUE_SIZE <= 32767,
                "Queue must fit an MTU and two offsets must fit uint16_t");
  static_assert(CONFIG_QUEUE_MAX_LENGTH > 0 && CONFIG_QUEUE_MAX_LENGTH <= 255,
                "Descriptor count must fit uint8_t");
  uint8_t data[CONFIG_QUEUE_SIZE];
  uint16_t lengths[CONFIG_QUEUE_MAX_LENGTH];
  uint16_t head = 0, committed = 0, pending = 0;
  uint8_t first = 0, count = 0, failure = 0;
  bool escape = false;

  uint16_t offset(uint16_t n) const {
    const uint16_t pos = head + n;
    return pos >= CONFIG_QUEUE_SIZE ? pos - CONFIG_QUEUE_SIZE : pos;
  }

public:
  uint32_t dropped = 0;
  bool ready() const { return count != 0; }
  uint16_t used() const { return committed + pending; }
  bool full() const {
    return count >= CONFIG_QUEUE_MAX_LENGTH || used() >= CONFIG_QUEUE_SIZE;
  }

  void reset() {
    dropped += count + (pending || failure || escape ? 1 : 0);
    head = committed = pending = 0;
    first = count = failure = 0;
    escape = false;
  }

  void append(uint8_t byte, bool raw) {
    if (failure) return; // Reject the entire message, even if space opens later.
    if (escape) {
      escape = false;
      if (byte == TFEND) byte = FEND;
      else if (byte == TFESC) byte = FESC;
      else { failure = ERROR_TXFAILED; return; }
    } else if (byte == FESC) {
      escape = true;
      return;
    }
    if (pending >= (raw ? SINGLE_MTU : MTU)) failure = ERROR_TXFAILED;
    else if (full()) failure = ERROR_QUEUE_FULL;
    else {
      data[offset(used())] = byte;
      ++pending;
    }
  }

  uint8_t finish() {
    uint8_t error = failure;
    if (!error && (escape || pending < MIN_L)) error = ERROR_TXFAILED;
    if (error) {
      ++dropped;
    } else {
      lengths[(first + count) % CONFIG_QUEUE_MAX_LENGTH] = pending;
      committed += pending;
      ++count;
    }
    pending = failure = 0;
    escape = false;
    return error;
  }

  uint16_t pop(uint8_t *out) {
    if (!count) return 0;
    const uint16_t length = lengths[first];
    first = (first + 1) % CONFIG_QUEUE_MAX_LENGTH;
    --count;
    for (uint16_t i = 0; i < length; ++i) out[i] = data[offset(i)];
    head = offset(length);
    committed -= length;
    return length;
  }
};

static TxPacketQueue tx_packets;

// The modem ISR is the sole producer. It owns the next slot throughout
// reassembly. The loop is the sole consumer and retains ownership while
// serializing, even if another interrupt arrives between serial bytes.
#if MCU_VARIANT == MCU_ESP32 || MCU_VARIANT == MCU_NRF52
  #define RNODE_QUEUED_RX 1
#else
  #define RNODE_QUEUED_RX 0
#endif

struct ReceivedPacket {
  uint16_t length;
  #if RNODE_QUEUED_RX
    uint32_t epoch;
    int16_t rssi;
    uint8_t snr;
  #endif
  uint8_t data[MTU];
};

inline void kiss_write_packet(const ReceivedPacket &packet) {
  #if defined(BOARD_HELTEC32_V4) && BOARD_MODEL == BOARD_HELTEC32_V4
    packetOutput.begin();
  #endif
  kiss_indicate_stat_rssi();
  kiss_indicate_stat_snr();
  serial_write(FEND);
  serial_write(CMD_DATA);
  for (uint16_t i = 0; i < packet.length; ++i)
    escaped_serial_write(packet.data[i]);
  serial_write(FEND);
  #if MCU_VARIANT == MCU_ESP32 && HAS_BLE
    bt_flush();
  #endif
  #if defined(BOARD_HELTEC32_V4) && BOARD_MODEL == BOARD_HELTEC32_V4
    packetOutput.end();
  #endif
  // Count host payload bytes offered, never KISS/LoRa framing or fragments.
  stat_rx += packet.length;
}

class RxPacketQueue {
  #if RNODE_QUEUED_RX
    static const uint32_t slots = 9; // 8 queued plus the ISR's partial frame
    ReceivedPacket packets[slots];
    uint32_t reader = 0, writer = 0, epoch = 0;
    uint32_t assemblingEpoch = 0;
    uint32_t reportedDrops = 0;
    uint32_t fullDrops = 0;
    static inline __attribute__((always_inline)) uint32_t advance(uint32_t n) { return n+1 == slots ? 0 : n+1; }
  #else
    ReceivedPacket packet;
  #endif
  uint32_t started = 0;
  uint8_t seq = SEQ_UNSET;
  // The longest bounded modem timeout in this tree is 20 seconds.
  // Legacy SX127x supports very slow profiles with no driver timeout.
  #if defined(LORA_MODEM_TIMEOUT_MS)
    static const uint32_t maxGap = uint32_t(LORA_MODEM_TIMEOUT_MS) + 1000UL;
  #else
    static const uint32_t maxGap = 300000UL;
  #endif

public:
  // Single writer (the modem interrupt). Only read after quiescing the ISR.
  uint32_t rejected = 0;

  void invalidate(bool raw) {
    #if RNODE_QUEUED_RX
      // Free stale slots before changing format. A callback publishing
      // between the purge and the generation change will still carry the
      // old generation and deliver() will skip it.
      const uint32_t published = __atomic_load_n(&writer, __ATOMIC_ACQUIRE);
      __atomic_store_n(&reader, published, __ATOMIC_RELEASE);
      const uint32_t next = (__atomic_load_n(&epoch, __ATOMIC_RELAXED) + 2U) & ~1U;
      __atomic_store_n(&epoch, next | uint32_t(raw), __ATOMIC_RELEASE);
    #else
      ATOMIC_BLOCK(ATOMIC_RESTORESTATE) {
        promisc = raw;
        seq = SEQ_UNSET;
      }
    #endif
  }

  void receive(int size);

  #if RNODE_QUEUED_RX
    // A relay can stop inside deliver() while it owns the current slot.
    // Only the loop writes epoch. Preserve the format bit and let deliver()
    // release stale slots in order, including any late ISR publication.
    void retireEpoch() {
      const uint32_t next = __atomic_load_n(&epoch, __ATOMIC_RELAXED) + 2U;
      __atomic_store_n(&epoch, next, __ATOMIC_RELEASE);
    }

    uint32_t dropped() const { return __atomic_load_n(&fullDrops, __ATOMIC_RELAXED); }
    void deliver() {
      const uint32_t drops = dropped();
      if (drops != reportedDrops) {
        reportedDrops = drops;
        kiss_indicate_error(ERROR_QUEUE_FULL);
      }
      // Skip obsolete entries after a stop or mode change. Limit the work
      // per loop even during sustained traffic.
      for (uint32_t i = 0; i < slots-1; ++i) {
        const uint32_t current = __atomic_load_n(&reader, __ATOMIC_RELAXED);
        if (current == __atomic_load_n(&writer, __ATOMIC_ACQUIRE)) return;
        const ReceivedPacket &packet = packets[current];
        const bool valid = packet.epoch == __atomic_load_n(&epoch, __ATOMIC_ACQUIRE);
        if (valid) {
          #if MCU_VARIANT == MCU_ESP32
            last_rssi = packet.rssi;
            last_snr_raw = packet.snr;
          #else
            portENTER_CRITICAL();
            last_rssi = LoRa->packetRssi();
            last_snr_raw = LoRa->packetSnrRaw();
            portEXIT_CRITICAL();
          #endif
          #ifdef STUDIO_RELAY
            if (!studioBeacon.relayReceive(packet.data,packet.length))
          #endif
          kiss_write_packet(packet);
        }
        __atomic_store_n(&reader, advance(current), __ATOMIC_RELEASE);
        if (valid) return;
      }
    }
  #endif
};

// Keep the ISR out of the class definition. An inline COMDAT function
// with IRAM_ATTR separates Xtensa literals from their code on ESP32-S3.
void ISR_VECT RxPacketQueue::receive(int size) {
  #if RNODE_QUEUED_RX
    const uint32_t generation = __atomic_load_n(&epoch, __ATOMIC_ACQUIRE);
    const bool raw = generation & 1U;
    const uint32_t current = __atomic_load_n(&writer, __ATOMIC_RELAXED);
    ReceivedPacket &packet = packets[current];
    if (generation != assemblingEpoch) {
      assemblingEpoch = generation;
      seq = SEQ_UNSET;
    }
  #else
    const bool raw = promisc;
  #endif
  if (size < (raw ? 1 : HEADER_L + 1) || size > SINGLE_MTU) {
    seq = SEQ_UNSET;
    ++rejected;
    return;
  }

  const int header = raw ? 0 : LoRa->read();
  if (header < 0) { seq = SEQ_UNSET; ++rejected; return; }
  const bool split = isSplitPacket(header);
  const uint8_t sequence = packetSequence(header);
  if (!raw) size -= HEADER_L;
  const uint32_t now = millis();
  const bool tail = split && seq == sequence && uint32_t(now-started) < maxGap;
  if (seq != SEQ_UNSET && !tail) ++rejected;
  seq = SEQ_UNSET;
  if (!tail) packet.length = 0;
  // The stock sender always fills the first half. Ignore orphan short
  // tails, header-only fragments and invalid lengths without publishing.
  if ((split && !tail && size != SINGLE_MTU - HEADER_L) || packet.length + size > MTU) {
    ++rejected;
    return;
  }
  for (int i = 0; i < size; ++i) {
    const int byte = LoRa->read();
    if (byte < 0) { ++rejected; return; }
    packet.data[packet.length++] = uint8_t(byte);
  }
  #if !RNODE_QUEUED_RX
    const int rssi = LoRa->packetRssi();
    const uint8_t snr = LoRa->packetSnrRaw();
    last_rssi = tail ? (last_rssi + rssi) / 2 : rssi;
    last_snr_raw = tail ? (last_snr_raw + snr) / 2 : snr;
  #endif
  if (split && !tail) {
    seq = sequence;
    started = now;
    return;
  }

  #if RNODE_QUEUED_RX
    const uint32_t next = advance(current);
    if (next == __atomic_load_n(&reader, __ATOMIC_ACQUIRE)) {
      const uint32_t old = __atomic_load_n(&fullDrops, __ATOMIC_RELAXED);
      __atomic_store_n(&fullDrops, old+1, __ATOMIC_RELAXED);
      return;
    }
    packet.epoch = generation;
    #if MCU_VARIANT == MCU_ESP32
      packet.snr = LoRa->packetSnrRaw();
      packet.rssi = LoRa->packetRssi(packet.snr);
    #endif
    __atomic_store_n(&writer, next, __ATOMIC_RELEASE);
  #else
    kiss_write_packet(packet);
  #endif
}

static RxPacketQueue rx_packets;

void ISR_VECT receive_callback(int packet_size) {
  rx_packets.receive(packet_size);
}

void reset_packet_queues(bool raw) {
  tx_packets.reset();
  rx_packets.invalidate(raw);
  #if RNODE_QUEUED_RX
    promisc = raw;
  #endif
}

void add_airtime(uint16_t written);

void transmit(uint16_t size) {
  if (!radio_online || !size || size > (promisc ? SINGLE_MTU : MTU)) {
    kiss_indicate_error(ERROR_TXFAILED);
    led_indicate_error(5);
    return;
  }
  const bool split = !promisc && size > SINGLE_MTU - HEADER_L;
  // Keep the 1.86 wire format, but never reuse a split ID immediately.
  // A peer may still be waiting for the second half after a loss.
  static uint8_t lastSplit = SEQ_UNSET;
  uint8_t header = promisc ? 0 : (random(256) & NIBBLE_SEQ);
  if (split) {
    if (header == lastSplit) header = uint8_t(header + 0x10);
    lastSplit = header;
    header |= FLAG_SPLIT;
  }
  const uint16_t limit = promisc ? SINGLE_MTU : SINGLE_MTU - HEADER_L;
  uint16_t pos = 0;
  while (pos < size) {
    uint16_t written = 0;
    const uint16_t chunk = size - pos > limit ? limit : size - pos;
    bool ok = LoRa->beginPacket(promisc && implicit ? size : 0);
    if (ok && !promisc) {
      ok = LoRa->write(header) == 1;
      ++written;
    }
    for (uint16_t i = 0; ok && i < chunk; ++i) {
      ok = LoRa->write(tbuf[pos++]) == 1;
      ++written;
    }
    const bool timeout = ok && !LoRa->endPacket();
    if (!ok || timeout) {
      if (timeout) kiss_indicate_error(ERROR_MODEM_TIMEOUT);
      kiss_indicate_error(ERROR_TXFAILED);
      led_indicate_error(5);
      if (timeout) hard_reset();
      return;
    }
    add_airtime(written);
  }
  stat_tx += size;
}
