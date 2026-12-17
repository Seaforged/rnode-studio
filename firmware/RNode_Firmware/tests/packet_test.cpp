// SPDX-License-Identifier: GPL-3.0-or-later
// Production packet paths with simulated modem, UART and preemption.
// Compile as C++11 or newer. MCU_VARIANT = 1 (ESP32), 2 (NRF52), 3 (AVR).
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <deque>
#include <vector>
#include <algorithm>
#include <random>
#include <limits>
#include <cstring>
#include "../Framing.h"

#define MCU_ESP32 1
#define MCU_NRF52 2
#ifndef MCU_VARIANT
#define MCU_VARIANT MCU_ESP32
#endif
#define ISR_VECT
#define ATOMIC_BLOCK(x) if(true)
#define portENTER_CRITICAL()
#define portEXIT_CRITICAL()
#define HAS_BLE 1
#define CONFIG_QUEUE_SIZE 6144
#define CONFIG_QUEUE_MAX_LENGTH 200
#define MTU 508
#define SINGLE_MTU 255
#define HEADER_L 1
#define MIN_L 1
#define LORA_MODEM_TIMEOUT_MS 20E3

using Bytes = std::vector<uint8_t>;
static uint32_t now = 0, stat_rx = 0, stat_tx = 0;
static int last_rssi = 0, last_snr_raw = 0;
static bool promisc = false, radio_online = true, implicit = false;
static uint8_t tbuf[MTU];
static Bytes host, errors;
static uint32_t resets = 0, airtime = 0;
static void (*interruptOutput)() = nullptr;
static uint32_t millis() { return now; }
static bool isSplitPacket(uint8_t h) { return h & FLAG_SPLIT; }
static uint8_t packetSequence(uint8_t h) { return h >> 4; }
static int random(int) { return 0x20; }
static void kiss_indicate_stat_rssi() {}
static void kiss_indicate_stat_snr() {}
static void serial_write(uint8_t b) {
  host.push_back(b);
  if (interruptOutput && host.size() == 4) {
    auto callback = interruptOutput;
    interruptOutput = nullptr;
    callback();
  }
}
static void escaped_serial_write(uint8_t b) {
  if (b == FEND) { serial_write(FESC); b = TFEND; }
  if (b == FESC) { serial_write(FESC); b = TFESC; }
  serial_write(b);
}
static void kiss_indicate_error(uint8_t x) { errors.push_back(x); }
static void led_indicate_error(uint8_t) {}
static void hard_reset() { ++resets; }
#if MCU_VARIANT == MCU_ESP32
static void bt_flush() {}
#endif
void add_airtime(uint16_t n) { airtime += n; }

struct FakeModem {
  Bytes input, output;
  std::vector<Bytes> sent;
  size_t cursor = 0;
  int shortWriteAt = -1, failEndAt = -1;
  int read() { return cursor < input.size() ? input[cursor++] : -1; }
  int beginPacket(int) { output.clear(); return 1; }
  size_t write(uint8_t b) {
    if (int(output.size()) == shortWriteAt) return 0;
    output.push_back(b);
    return 1;
  }
  int endPacket() {
    if (int(sent.size()) == failEndAt) return 0;
    assert(output.size() <= SINGLE_MTU);
    sent.push_back(output);
    return 1;
  }
  int packetRssi(int = 0) { return -81; }
  int packetSnrRaw() { return 12; }
} modem;
static FakeModem *LoRa = &modem;

#include "../PacketIO.h"

static void append(const Bytes &data) {
  for (uint8_t b : data) {
    if (b == FEND || b == FESC) {
      tx_packets.append(FESC, promisc);
      b = b == FEND ? TFEND : TFESC;
    }
    tx_packets.append(b, promisc);
  }
}
static void push(const Bytes &data) { append(data); assert(!tx_packets.finish()); }
static Bytes pop() {
  const size_t n = tx_packets.pop(tbuf);
  return Bytes(tbuf,tbuf+n);
}
static void test_queue() {
  // Exact fit, then both drain policies. Include escaped bytes.
  for (bool bulk : {false,true}) {
    for (int i=1; i<=24; ++i) push(Bytes(256,i));
    assert(tx_packets.full() && tx_packets.used()==6144);
    append(Bytes(2,2));
    assert(pop()==Bytes(256,1));
    append(Bytes(9,99)); // no acceptance of a suffix if space opens
    assert(tx_packets.finish()==ERROR_QUEUE_FULL);
    for (int i=2; i<=24; ++i) {
      assert(pop()==Bytes(256,i));
      if (!bulk && i==2) push(Bytes(32,FEND));
    }
    if (bulk) push(Bytes(32,FEND));
    assert(pop()==Bytes(32,FEND));
    assert(tx_packets.used()==0 && !tx_packets.ready());
  }
  for (int i=0;i<200;++i) push(Bytes(1,i));
  append(Bytes(1,5));
  assert(tx_packets.finish()==ERROR_QUEUE_FULL);
  for (int i=0;i<200;++i) assert(pop()==Bytes(1,i));
  assert(tx_packets.finish()==ERROR_TXFAILED);
  tx_packets.append(FESC,false);
  assert(tx_packets.finish()==ERROR_TXFAILED);
  tx_packets.append(FESC,false);
  tx_packets.append(1,false);
  assert(tx_packets.finish()==ERROR_TXFAILED);
  append(Bytes(509,8));
  assert(tx_packets.finish()==ERROR_TXFAILED);
  push(Bytes(1,8)); assert(pop()==Bytes(1,8));
  for(int i=0;i<12;++i) push(Bytes(508,i));
  append(Bytes(47,9)); assert(tx_packets.used()==6143);
  append(Bytes(2,1)); assert(tx_packets.finish()==ERROR_QUEUE_FULL);
  assert(tx_packets.used()==6096);
  append(Bytes(11,FESC)); // reserve while earlier complete frames drain
  for(int i=0;i<12;++i) assert(pop()==Bytes(508,i));
  assert(tx_packets.used()==11);
  append(Bytes(1,FEND)); assert(!tx_packets.finish());
  Bytes expected(11,FESC); expected.push_back(FEND);
  assert(pop()==expected);

  // Reference model exercises wrap, capacity, partial input and queue pressure.
  std::mt19937 rng(1337);
  std::deque<Bytes> reference;
  size_t occupied = 0;
  for (unsigned i=0;i<12000;++i) {
    if (!reference.empty() && rng()%5 < 2) {
      assert(pop()==reference.front());
      occupied -= reference.front().size();
      reference.pop_front();
    } else {
      Bytes data(1+rng()%511);
      for (uint8_t &b : data) b = uint8_t(rng());
      append(data);
      const bool fits = data.size()<=MTU && occupied+data.size()<=CONFIG_QUEUE_SIZE &&
                        reference.size()<CONFIG_QUEUE_MAX_LENGTH;
      assert((tx_packets.finish()==0)==fits);
      if (fits) { reference.push_back(data); occupied+=data.size(); }
    }
    assert(tx_packets.used()==occupied);
  }
  while (!reference.empty()) { assert(pop()==reference.front()); reference.pop_front(); }
  assert(!tx_packets.used());
}

static void receive(Bytes frame, int claimed = -1) {
  modem.input = frame;
  modem.cursor = 0;
  receive_callback(claimed < 0 ? int(frame.size()) : claimed);
}
static void fragment(uint8_t header, int size, uint8_t value) {
  Bytes frame(size+1,value); frame[0] = header; receive(frame);
}
static void consume() {
  #if RNODE_QUEUED_RX
  rx_packets.deliver();
  #endif
}
static void expect(const Bytes &data) {
  consume();
  Bytes expected{FEND,CMD_DATA};
  for (uint8_t b : data) {
    if (b==FEND || b==FESC) {
      expected.push_back(FESC);
      b = b==FEND ? TFEND : TFESC;
    }
    expected.push_back(b);
  }
  expected.push_back(FEND);
  assert(host == expected);
  assert(last_rssi == -81 && last_snr_raw==12);
  host.clear();
}
static void test_reassembly() {
  stat_rx=0;
  fragment(0x10,32,11);
  fragment(0x21,254,22);
  expect(Bytes(32,11));
  fragment(0x21,32,33);
  Bytes both(254,22); both.insert(both.end(),32,33);
  expect(both);
  assert(stat_rx==318);
  fragment(0x21,3,1); consume(); assert(host.empty()); // orphan
  fragment(0x21,254,4);
  fragment(0x21,0,5); // empty tail
  fragment(0x21,5,6);
  receive({0x20,1},5); // short modem read
  consume(); assert(host.empty());
  fragment(0x10,32,55); expect(Bytes(32,55));

  now = UINT32_MAX-50;
  fragment(0x21,254,22); now+=100;
  fragment(0x21,32,33); expect(both);
  fragment(0x21,254,4); now+=21000;
  fragment(0x21,10,5); consume(); assert(host.empty());
  fragment(0x31,254,3);
  fragment(0x21,254,22); fragment(0x21,32,33); expect(both);
  fragment(0x21,254,22); now+=35000;
  fragment(0x21,254,22); fragment(0x21,32,33); expect(both);

  #if RNODE_QUEUED_RX
  fragment(0x10,32,11);
  interruptOutput=[](){ fragment(0x21,254,22); };
  expect(Bytes(32,11)); // new RX during serial output
  fragment(0x21,32,33); expect(both);
  assert(!interruptOutput);
  for (int i=0;i<8;++i) fragment(0x10,32,i);
  fragment(0x10,32,44); // queue full
  fragment(0x21,254,22); fragment(0x21,32,33);
  assert(rx_packets.dropped()==2);
  for (int i=0;i<8;++i) expect(Bytes(32,i));
  assert(errors == Bytes{ERROR_QUEUE_FULL}); errors.clear();
  fragment(0x10,32,55); expect(Bytes(32,55));
  // Retire a relay epoch without moving the reader. A queued frame and
  // split prefix must not reach the host. The next normal frame must.
  fragment(0x10,32,44); fragment(0x21,254,22);
  rx_packets.retireEpoch();
  fragment(0x21,32,33); fragment(0x20,32,77);
  expect(Bytes(32,77));
  for (int i=0;i<8;++i) fragment(0x10,32,33); // full prior-generation ring
  #endif
  fragment(0x21,254,22);
  push(Bytes(1,7));
  reset_packet_queues(true);
  assert(!tx_packets.ready());
  receive({0x21,FEND,FESC}); expect({0x21,FEND,FESC});
  receive(Bytes(255,55)); expect(Bytes(255,55));
  append(Bytes(256,1)); assert(tx_packets.finish()==ERROR_TXFAILED);
  #if RNODE_QUEUED_RX
  receive(Bytes(33,66)); // stale raw entry
  #endif
  reset_packet_queues(false);
  fragment(0x21,32,33); consume(); assert(host.empty());
  fragment(0x20,32,77); expect(Bytes(32,77));
  stat_rx=UINT32_MAX; fragment(0x20,1,1); expect(Bytes(1,1));
  assert(stat_rx==0);
}

static void test_transmit() {
  for (int length : {1,2,254,255,500,507,508}) {
    modem.sent.clear(); stat_tx=0; airtime=0;
    for (int i=0;i<length;++i) tbuf[i] = uint8_t(i);
    transmit(length);
    assert(stat_tx==uint32_t(length));
    size_t parts = length>254 ? 2 : 1;
    assert(modem.sent.size()==parts && airtime==length+parts);
    for (const auto &item : modem.sent) { assert(item.size()>1); receive(item); }
    expect(Bytes(tbuf,tbuf+length));
  }
  // A missing second part must not be completed by the next first
  // part from this sender, even if the PRNG returns a constant.
  modem.sent.clear(); transmit(508); receive(modem.sent[0]);
  transmit(508);
  assert(modem.sent[0][0]!=modem.sent[2][0]);
  receive(modem.sent[2]); consume(); assert(host.empty());
  receive(modem.sent[3]); expect(Bytes(tbuf,tbuf+508));
  modem.sent.clear(); stat_tx=0;
  modem.failEndAt=1; transmit(508);
  assert(stat_tx==0 && modem.sent.size()==1 && resets==1);
  assert(errors==Bytes({ERROR_MODEM_TIMEOUT,ERROR_TXFAILED}));
  errors.clear(); modem.failEndAt=-1;
  modem.shortWriteAt=11; transmit(36);
  assert(stat_tx==0 && errors==Bytes{ERROR_TXFAILED});
  errors.clear(); modem.shortWriteAt=-1;
  reset_packet_queues(true);
  transmit(256);
  assert(stat_tx==0 && errors==Bytes{ERROR_TXFAILED}); errors.clear();
  stat_tx=UINT32_MAX; transmit(1);
  assert(stat_tx==0 && modem.sent.back()==Bytes{tbuf[0]});
  transmit(255); assert(modem.sent.back()==Bytes(tbuf,tbuf+255));
}

int main() {
  test_queue(); test_reassembly(); test_transmit();
  printf("MCU %d packet regressions passed, TX %zu and RX %zu bytes\n",
         MCU_VARIANT,sizeof(tx_packets),sizeof(rx_packets));
}
