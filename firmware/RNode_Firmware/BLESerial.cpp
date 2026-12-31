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

#include "BLESerial.h"

uint32_t bt_passkey_callback();
void bt_passkey_notify_callback(uint32_t passkey);
bool bt_security_request_callback();
void bt_authentication_complete_callback(esp_ble_auth_cmpl_t auth_result);
bool bt_confirm_pin_callback(uint32_t pin);
void bt_connect_callback(BLEServer *server);
void bt_disconnect_callback(BLEServer *server);
bool bt_client_authenticated();

uint32_t BLESerial::onPassKeyRequest() { return bt_passkey_callback(); }
void BLESerial::onPassKeyNotify(uint32_t passkey) { bt_passkey_notify_callback(passkey); }
bool BLESerial::onSecurityRequest() { return bt_security_request_callback(); }
void BLESerial::onAuthenticationComplete(esp_ble_auth_cmpl_t auth_result) { bt_authentication_complete_callback(auth_result); }
void BLESerial::onConnect(BLEServer *server) {
  maxTransferSize.store(20);
  bt_connect_callback(server);
}
void BLESerial::onMtuChanged(BLEServer *server, esp_ble_gatts_cb_param_t *param) {
  if (!param || param->mtu.conn_id != server->getConnId()) return;
  uint32_t cap = param->mtu.mtu > 3 ? param->mtu.mtu - 3 : 0;
  maxTransferSize.store(cap > BLE_BUFFER_SIZE ? BLE_BUFFER_SIZE : cap);
}
void BLESerial::onDisconnect(BLEServer *server) {
  // Runs in the BLE task. Nothing from this link may be delivered to the next one.
  rx_buffer.purge();
  rxEpoch.fetch_add(1);
  #if BOARD_MODEL == BOARD_HELTEC32_V4
    disconnects.fetch_add(1);
  #endif
  txPurge.store(true);
  bt_disconnect_callback(server);
  ble_server->startAdvertising();
}
bool BLESerial::onConfirmPIN(uint32_t pin) { return bt_confirm_pin_callback(pin); };
bool BLESerial::connected() { return ble_server->getConnectedCount() > 0; }

int BLESerial::read() {
  return this->rx_buffer.pop();
}

size_t BLESerial::readBytes(uint8_t *buffer, size_t bufferSize) {
  size_t i = 0;
  while (i < bufferSize) {
    int value = this->rx_buffer.pop(); // may see a disconnect purge, check each byte
    if (value < 0) break;
    buffer[i++] = (uint8_t)value;
  }
  return i;
}

int BLESerial::peek() {
  if (this->rx_buffer.getLength() == 0) return -1;
  return this->rx_buffer.get(0);
}

int BLESerial::available() { return this->rx_buffer.getLength(); }

size_t BLESerial::print(const char *str) {
  if (ble_server->getConnectedCount() <= 0) return 0;
  size_t written = 0; for (size_t i = 0; str[i] != '\0'; i++)  { written += this->write(str[i]); }
  flush();

  return written;
}

size_t BLESerial::write(const uint8_t *buffer, size_t bufferSize) {
  if (ble_server->getConnectedCount() <= 0) { return 0; } else {
    size_t written = 0; for (int i = 0; i < bufferSize; i++) { written += this->write(buffer[i]); }
    flush();

    return written;
  }
}

size_t BLESerial::write(uint8_t byte) {
  #if BOARD_MODEL == BOARD_HELTEC32_V4
  return writeForLink(byte, linkEpoch());
}

size_t BLESerial::writeForLink(uint8_t byte, uint32_t epoch) {
  #endif
  dropStaleTx();
  #if BOARD_MODEL == BOARD_HELTEC32_V4
    if (epoch != linkEpoch()) return 0;
    if (epoch != transmitEpoch) transmitBufferLength = 0;
    transmitEpoch = epoch;
  #endif
  if (bt_client_authenticated()) {
    if (ble_server->getConnectedCount() <= 0) { return 0; } else {
      const uint32_t limit = maxTransferSize.load();
      if (limit == 0) { transmitBufferLength = 0; return 0; }
      if (transmitBufferLength >= limit) flush();
      #if BOARD_MODEL == BOARD_HELTEC32_V4
        if (epoch != linkEpoch()) return 0;
      #endif
      this->transmitBuffer[this->transmitBufferLength] = byte;
      this->transmitBufferLength++;
      if (this->transmitBufferLength >= limit) { flush(); }
      return 1;
    }
  } else {
    return 0;
  }
}

void BLESerial::flush() {
  dropStaleTx();
  if (this->transmitBufferLength > 0) {
    #if BOARD_MODEL == BOARD_HELTEC32_V4
      if (transmitEpoch != linkEpoch()) { transmitBufferLength = 0; return; }
    #endif
    if (!bt_client_authenticated() || ble_server->getConnectedCount() != 1 ||
        transmitBufferLength > maxTransferSize.load()) {
      transmitBufferLength = 0;
      return;
    }
    TxCharacteristic->setValue(this->transmitBuffer, this->transmitBufferLength);
    this->transmitBufferLength = 0;
    this->lastFlushTime = millis();
    #if BOARD_MODEL == BOARD_HELTEC32_V4
      if (transmitEpoch != linkEpoch()) return;
    #endif
    TxCharacteristic->notify(true);
  }
}

void BLESerial::disconnect() {
  if (ble_server->getConnectedCount() > 0) {
    uint16_t conn_id = ble_server->getConnId();
    // Serial.printf("Have connected: %d\n", conn_id);
    ble_server->disconnect(conn_id);
    // Serial.println("Disconnected");
  } else {
    // Serial.println("No connected");
  }
}

void BLESerial::begin(const char *name) {
  ConnectedDeviceCount = 0;
  BLEDevice::init(name);

  esp_ble_tx_power_set(ESP_BLE_PWR_TYPE_DEFAULT, ESP_PWR_LVL_P9); 
  esp_ble_tx_power_set(ESP_BLE_PWR_TYPE_ADV, ESP_PWR_LVL_P9);
  esp_ble_tx_power_set(ESP_BLE_PWR_TYPE_SCAN ,ESP_PWR_LVL_P9);

  ble_server = BLEDevice::createServer();
  ble_server->setCallbacks(this);
  BLEDevice::setEncryptionLevel(ESP_BLE_SEC_ENCRYPT_MITM);
  BLEDevice::setSecurityCallbacks(this);

  SetupSerialService();
  this->startAdvertising();
}

void BLESerial::startAdvertising() {
  ble_adv = BLEDevice::getAdvertising();
  ble_adv->addServiceUUID(BLE_SERIAL_SERVICE_UUID);
  ble_adv->setMinPreferred(0x20);
  ble_adv->setMaxPreferred(0x40);
  ble_adv->setScanResponse(true);
  ble_adv->start();
}

void BLESerial::stopAdvertising() {
  ble_adv = BLEDevice::getAdvertising();
  ble_adv->stop();
}

void BLESerial::end() {
  BLEDevice::deinit();
  rx_buffer.purge();
  rxEpoch.fetch_add(1);
  #if BOARD_MODEL == BOARD_HELTEC32_V4
    disconnects.fetch_add(1);
  #endif
  txPurge.store(true);
}

void BLESerial::onWrite(BLECharacteristic *characteristic) {
  if (characteristic->getUUID().toString() == BLE_RX_UUID) {
    auto value = characteristic->getValue();
    // One KISS frame can span many GATT writes. An overflow invalidates
    // the partial frame in the loop as well as the rest of this ring.
    if (!rx_buffer.push(reinterpret_cast<const uint8_t *>(value.c_str()), value.length())) {
      rx_buffer.purge();
      rxEpoch.fetch_add(1);
    }
  }
}

void BLESerial::SetupSerialService() {
  SerialService = ble_server->createService(BLE_SERIAL_SERVICE_UUID);

  RxCharacteristic = SerialService->createCharacteristic(BLE_RX_UUID, BLECharacteristic::PROPERTY_WRITE);
  RxCharacteristic->setAccessPermissions(ESP_GATT_PERM_WRITE_ENC_MITM);
  RxCharacteristic->addDescriptor(new BLE2902());
  RxCharacteristic->setWriteProperty(true);
  RxCharacteristic->setCallbacks(this);

  TxCharacteristic = SerialService->createCharacteristic(BLE_TX_UUID, BLECharacteristic::PROPERTY_NOTIFY);
  TxCharacteristic->setAccessPermissions(ESP_GATT_PERM_READ_ENC_MITM);
  TxCharacteristic->addDescriptor(new BLE2902());
  TxCharacteristic->setNotifyProperty(true);
  TxCharacteristic->setReadProperty(true);

  SerialService->start();
}

BLESerial::BLESerial() { }

#endif
#endif