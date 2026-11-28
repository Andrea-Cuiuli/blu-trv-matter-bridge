// SPDX-License-Identifier: Apache-2.0
#pragma once
#include <cstddef>
#include <cstdint>
#include <optional>

namespace bridge {
enum class TrvReadField : uint8_t {
    target,
    position,
    calibration,
    functions,
    errors,
    min_target,
    max_target,
    count
};
// Target temperature is returned in centidegrees Celsius, position in percent,
// and status bitmasks unchanged. Confirming a pending command additionally needs
// transport freshness and intent correlation in the reconciliation layer.
std::optional<int> decode_trv_readback(TrvReadField field, const uint8_t *data, size_t size);

constexpr int8_t ble_rssi_unavailable = 127; // Bluetooth HCI Read RSSI sentinel for LE.
std::optional<int8_t> current_ble_rssi(int8_t dbm, uint64_t sampled_ms, uint64_t now_ms,
                                       uint64_t lifetime_ms);
} // namespace bridge
