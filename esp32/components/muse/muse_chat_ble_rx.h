/* Triggr's bounded, generation-scoped BLE subscription mailbox.
 * Caller serializes feed/take/reset. No allocation or parser on the session task. */
#pragma once
#include <stdint.h>
#include <stddef.h>
#include <string.h>

struct muse_chat_ble_rx {
    static constexpr size_t capacity = 32768;
    uint8_t bytes[capacity];
    uintptr_t generation = 0;
    size_t head = 0, used = 0;
    int status = 0;
    bool ended = false, failed = false;

    uintptr_t reset() {
        if (!++generation) ++generation;
        head = used = 0;
        status = 0;
        ended = failed = false;
        return generation;
    }
    void feed(uintptr_t gen, int code, const uint8_t *data, size_t len, bool end) {
        if (gen != generation || ended || failed) return;
        if (code < 0 || code >= 300 || len > capacity - used || (len && !data)) {
            failed = true;
            used = 0; // never parse a reply with dropped bytes
            return;
        }
        if (code) status = code;
        size_t tail = (head + used) % capacity;
        size_t first = len < capacity - tail ? len : capacity - tail;
        if (first) memcpy(bytes + tail, data, first);
        if (len > first) memcpy(bytes, data + first, len - first);
        used += len;
        ended = end;
    }
    size_t take(uint8_t *out, size_t cap, int *code, bool *end) {
        *code = failed ? -1 : status;
        status = 0;
        size_t n = used < cap ? used : cap;
        size_t first = n < capacity - head ? n : capacity - head;
        if (first) memcpy(out, bytes + head, first);
        if (n > first) memcpy(out + first, bytes, n - first);
        head = (head + n) % capacity;
        used -= n;
        *end = failed || (ended && !used);
        return n;
    }
};
