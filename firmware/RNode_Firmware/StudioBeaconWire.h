// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <Crypto.h>
#include <Curve25519.h>
#include <Ed25519.h>
#include <HKDF.h>
#include <SHA256.h>
#if defined(ESP32)
#include <mbedtls/aes.h>
#else
#include <AES.h>
#endif

// Outbound DATA only, RNS 1.6.2 SINGLE without ratchets. The caller owns
// consent, freshness, airtime and scheduling. No KISS or LoRa framing here.
// Single loop owner. Never share or copy a live instance between tasks.
class StudioBeaconWire {
    struct Session {
        uint8_t signing[32], stream[32], sender[64], peer[32];
        uint8_t senderHash[16], peerHash[16], address[16];
        uint32_t sequence;
        bool live;
    } session{};
    struct Scratch {
        uint8_t signedData[69], padded[128], ephemeral[48], shared[32], keys[64];
        ~Scratch() { clean(this, sizeof(*this)); }
    };

    static bool nonzero(const uint8_t *p, size_t n) {
        uint8_t any = 0;
        for (size_t i = 0; i < n; ++i) any |= p[i];
        return any != 0;
    }

    static bool publicX(uint8_t *pub, uint8_t *secret) {
        // Curve25519::eval takes an already-clamped scalar and NULL for x=9.
        secret[0] &= 248;
        secret[31] = (secret[31] & 127) | 64;
        return Curve25519::eval(pub, secret, nullptr);
    }

    static void digest(uint8_t *out, size_t len, const void *in, size_t bytes) {
        SHA256 hash;
        hash.update(in, bytes);
        hash.finalize(out, len);
    }

    static bool encrypt(uint8_t *out, const uint8_t *plain, const uint8_t *key, uint8_t *iv) {
#if defined(ESP32)
        // Use the target CBC API so a reported AES error cancels the packet.
        mbedtls_aes_context aes;
        mbedtls_aes_init(&aes);
        const bool ok = mbedtls_aes_setkey_enc(&aes, key, 256) == 0 &&
            mbedtls_aes_crypt_cbc(&aes, MBEDTLS_AES_ENCRYPT, 128, iv, plain, out) == 0;
        mbedtls_aes_free(&aes);
        return ok;
#else
        // Equivalent Arduino Crypto host backend for interoperability fixtures.
        AES256 aes;
        if (!aes.setKey(key, 32)) return false;
        for (size_t i = 0; i != 128; i += 16) {
            for (size_t j = 0; j != 16; ++j) iv[j] ^= plain[i+j];
            aes.encryptBlock(out+i, iv);
            memcpy(iv, out+i, 16);
        }
        return true;
#endif
    }

public:
    StudioBeaconWire() = default;
    StudioBeaconWire(const StudioBeaconWire &) = delete;
    StudioBeaconWire &operator=(const StudioBeaconWire &) = delete;
    ~StudioBeaconWire() { clear(); }

    void clear() { clean(&session, sizeof(session)); }
    const uint8_t *publicKey() const { return session.sender; }
    const uint8_t *destination() const { return session.address; }

    // Every arm must have a fresh independent 32-byte OS random seed. Reusing
    // a seed for the same receiver repeats ephemeral keys and IVs after reset.
    bool begin(const uint8_t seed[32], const uint8_t receiver[64]) {
        clear();
        if (!seed || !receiver || !nonzero(seed, 32) ||
            !nonzero(receiver, 32) || !nonzero(receiver+32, 32)) return false;
        digest(session.peerHash, 16, receiver, 64);
        memcpy(session.peer, receiver, 32);
        uint8_t addr[26];
        static const char name[] = "rnodestudio.gps.v1";
        digest(addr, 10, name, sizeof(name)-1);
        memcpy(addr+10, session.peerHash, 16);
        digest(session.address, 16, addr, sizeof(addr));

        // Reticulum public keys concatenate X25519 and Ed25519. Keep the
        // signing secret and the independent outbound key stream in RAM only.
        uint8_t material[96], check[32];
        static const char label[] = "Studio GPS beacon v1 session";
        hkdf<SHA256>(material, sizeof(material), seed, 32, session.peerHash, 16, label, sizeof(label)-1);
        memcpy(check, session.peer, 32);
        const bool ok = publicX(session.sender, material) && Curve25519::dh2(check, material);
        clean(check, sizeof(check));
        if (ok) {
            memcpy(session.signing, material+32, 32);
            memcpy(session.stream, material+64, 32);
            Ed25519::derivePublicKey(session.sender+32, session.signing);
            digest(session.senderHash, 16, session.sender, 64);
            session.live = true;
        } else {
            clear();
        }
        clean(material, sizeof(material));
        return ok;
    }

    // Returns 227 bytes for direct delivery or 243 for a configured next hop.
    // Output must be distinct from the inputs. A zero return must never be sent.
    size_t encode(uint8_t out[243], const uint8_t gps[32], const uint8_t *via = nullptr) {
        if (!out) return 0;
        clean(out, 243);
        if (!session.live || !gps || session.sequence == UINT32_MAX ||
            (via && !nonzero(via, 16))) return 0;
        Scratch tmp;
        const uint32_t n = ++session.sequence;  // consume even on failure
        const uint8_t info[] = {'R','N','S','G',1,uint8_t(n>>24),uint8_t(n>>16),uint8_t(n>>8),uint8_t(n)};
        hkdf<SHA256>(tmp.ephemeral, 48, session.stream, 32, session.address, 16, info, sizeof(info));

        // HEADER_1 broadcast or HEADER_2 transport, SINGLE, DATA, zero hops.
        uint8_t *dest = out + (via ? 18 : 2);
        out[0] = via ? 0x50 : 0;
        if (via) memcpy(out+2, via, 16);
        memcpy(dest, session.address, 16);
        uint8_t *epub = dest+17;  // context NONE
        uint8_t *iv = epub+32;
        memcpy(tmp.shared, session.peer, 32);
        if (!publicX(epub, tmp.ephemeral) || !Curve25519::dh2(tmp.shared, tmp.ephemeral)) {
            clean(out, 243);
            return 0;
        }
        hkdf<SHA256>(tmp.keys, 64, tmp.shared, 32, session.peerHash, 16, nullptr, 0);
        memcpy(iv, tmp.ephemeral+32, 16);

        // Sign the destination, sender and unmodified GPS v1 fix together.
        memcpy(tmp.signedData, info, 5);
        memcpy(tmp.signedData+5, session.address, 16);
        memcpy(tmp.padded, session.senderHash, 16);
        memcpy(tmp.padded+16, gps, 32);
        memcpy(tmp.signedData+21, tmp.padded, 48);
        Ed25519::sign(tmp.padded+48, session.signing, session.sender+32,
                      tmp.signedData, sizeof(tmp.signedData));
        memset(tmp.padded+112, 16, 16);  // PKCS#7 for a block-aligned 112-byte plaintext
        if (!encrypt(iv+16, tmp.padded, tmp.keys+32, tmp.ephemeral+32)) {
            clean(out, 243);
            return 0;
        }
        hmac<SHA256>(iv+144, 32, tmp.keys, 32, iv, 144);
        return via ? 243 : 227;
    }
};
