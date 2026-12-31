// Copyright (C) 2024, Mark Qvist

// This program is free software: you can redistribute it and/or modify
// it under the terms of the GNU General Public License as published by
// the Free Software Foundation, either version 3 of the License, or
// (at your option) any later version.

// This program is distributed in the hope that it will be useful,
// but WITHOUT ANY WARRANTY; without even the implied warranty of
// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
// GNU General Public License for more details.

// You should have received a copy of the GNU General Public License
// along with this program.  If not, see <https://www.gnu.org/licenses/>.

#include "Boards.h"

#if PLATFORM != PLATFORM_NRF52
#if HAS_BLE

#include <Arduino.h>

#include <BLEDevice.h>
#include <BLEUtils.h>
#include <BLEServer.h>
#include <BLE2902.h>
#include <atomic>

// Single producer (BLE stack task: push, purge) and single consumer (loop task:
// pop, get, getLength). Only the producer stores head, only the consumer stores
// tail, so neither side can corrupt the other's index.
template <size_t n>
class BLEFIFO {
private:
	uint8_t buffer[n];
	std::atomic<size_t> head{0}, tail{0};
	std::atomic<size_t> cut{0}; // head at the last purge, plus one. Zero is none.

	// Consumer side. Apply a pending purge, then return the readable end.
	// Head is loaded first: if it covers bytes pushed after a purge, that
	// purge is already visible to the exchange, so tail never moves back.
	size_t sync() {
		size_t h = head.load(std::memory_order_acquire);
		const size_t c = cut.exchange(0, std::memory_order_acq_rel);
		if (c) {
			tail.store(c - 1, std::memory_order_release);
			h = head.load(std::memory_order_acquire);
		}
		return h;
	}

public:
	// All or nothing. A write that does not fit is dropped whole rather than
	// overwriting unread bytes, which only the consumer may release.
	bool push(const uint8_t *data, size_t len) {
		size_t h = head.load(std::memory_order_relaxed);
		const size_t t = tail.load(std::memory_order_acquire);
		if (len > n - 1 - (h + n - t) % n) return false;
		for (size_t i = 0; i < len; i++) { buffer[h] = data[i]; h = (h + 1) % n; }
		head.store(h, std::memory_order_release);
		return true;
	}

	// Producer side. Bytes pushed before this call are discarded at the
	// consumer's next access, bytes pushed after it are kept.
	void purge() { cut.store(head.load(std::memory_order_relaxed) + 1, std::memory_order_release); }

	int pop() {
		const size_t h = sync();
		const size_t t = tail.load(std::memory_order_relaxed);
		if (h == t) return -1;
		const uint8_t value = buffer[t];
		tail.store((t + 1) % n, std::memory_order_release);
		return value;
	}

	int get(size_t index) {
		const size_t h = sync();
		const size_t t = tail.load(std::memory_order_relaxed);
		if (index >= (h + n - t) % n) return -1;
		return buffer[(t + index) % n];
	}

	size_t getLength() {
		const size_t h = sync();
		return (h + n - tail.load(std::memory_order_relaxed)) % n;
	}
};

#define RX_BUFFER_SIZE 6144
#define BLE_BUFFER_SIZE 512 // Must fit in max GATT attribute length
#define MIN_MTU 50

class BLESerial : public BLECharacteristicCallbacks, public BLEServerCallbacks, public BLESecurityCallbacks, public Stream {
public:
  BLESerial();

  void begin(const char *name);
  void end();
  void disconnect();
  void startAdvertising();
  void stopAdvertising();
  void onWrite(BLECharacteristic *characteristic);
  int available();
  int peek();
  int read();
  size_t readBytes(uint8_t *buffer, size_t bufferSize);
  size_t write(uint8_t byte);
  size_t write(const uint8_t *buffer, size_t bufferSize);
  size_t print(const char *value);
  void flush();
  void onConnect(BLEServer *server);
  void onMtuChanged(BLEServer *server, esp_ble_gatts_cb_param_t *param) override;
  #if BOARD_MODEL == BOARD_HELTEC32_V4
    // A decoder overflow invalidates a frame, not the connected host.
    size_t writeForLink(uint8_t byte, uint32_t epoch);
    uint32_t linkEpoch() const { return disconnects.load(); }
  #endif
  uint32_t streamEpoch() const { return rxEpoch.load(); }
  void onDisconnect(BLEServer *server);

  uint32_t onPassKeyRequest();
  void onPassKeyNotify(uint32_t passkey);
  bool onSecurityRequest();
  void onAuthenticationComplete(esp_ble_auth_cmpl_t);
  bool onConfirmPIN(uint32_t pin);

  bool connected();

  BLEServer *ble_server;
  BLEAdvertising *ble_adv;
  BLEService *SerialService;
  BLECharacteristic *TxCharacteristic;
  BLECharacteristic *RxCharacteristic;
  size_t transmitBufferLength;
  unsigned long long lastFlushTime;

private:
  BLESerial(BLESerial const &other) = delete;
  void operator=(BLESerial const &other) = delete;

  BLEFIFO<RX_BUFFER_SIZE> rx_buffer;
  std::atomic<uint32_t> rxEpoch{0};
  #if BOARD_MODEL == BOARD_HELTEC32_V4
    std::atomic<uint32_t> disconnects{0};
    uint32_t transmitEpoch = 0; // loop task only
  #endif
  uint8_t transmitBuffer[BLE_BUFFER_SIZE];
  // Set by the BLE task on disconnect. The loop task, which alone owns
  // transmitBuffer, drops any unsent bytes so they never reach the next peer.
  std::atomic<bool> txPurge{false};
  void dropStaleTx() { if (txPurge.exchange(false)) { transmitBufferLength = 0; } }

  int ConnectedDeviceCount;
  void SetupSerialService();

  // Default ATT MTU is 23. Three bytes are used by the notification header.
  std::atomic<uint32_t> maxTransferSize{20};


  const char *BLE_SERIAL_SERVICE_UUID = "6e400001-b5a3-f393-e0a9-e50e24dcca9e";
  const char *BLE_RX_UUID = "6e400002-b5a3-f393-e0a9-e50e24dcca9e";
  const char *BLE_TX_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e";

  bool started = false;
};

#endif
#endif