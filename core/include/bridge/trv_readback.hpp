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
    external_raw_u16, // Opaque register readback. The vendor does not define an inactive encoding.
    minimum_opening,
    boost_active,
    override_active,
    count
};
// Target temperature is returned in centidegrees Celsius, position in percent,
// and status bitmasks unchanged. Confirming a pending command additionally needs
// transport freshness and intent correlation in the reconciliation layer.
std::optional<int> decode_trv_readback(TrvReadField field, const uint8_t *data, size_t size);

struct TrvHealth {
    uint64_t observed_ms = 0;
    std::optional<int> calibration;
    std::optional<int> errors;
    std::optional<int> minimum_opening{};
    std::optional<int> boost_active{};
    std::optional<int> override_active{};
    bool fresh(uint64_t now, uint64_t lifetime) const {
        return now >= observed_ms && now - observed_ms < lifetime;
    }
    std::optional<bool> battery_low(uint64_t now, uint64_t lifetime) const {
        if (!errors || !fresh(now, lifetime))
            return std::nullopt;
        return (*errors & 0x04) != 0; // Shelly Errors bit 2: insufficient current for normal operation.
    }
    std::optional<bool> general_valve_fault(uint64_t now, uint64_t lifetime) const;
};

// Losing telemetry invalidates the attribute without clearing an active fault.
class TrvValveFault {
  public:
    enum class Change { none, availability, fault };
    Change observe(std::optional<bool> value);
    std::optional<bool> current() const { return current_; }

  private:
    std::optional<bool> current_;
    bool last_known_active_ = false;
};

constexpr int8_t ble_rssi_unavailable = 127; // Bluetooth HCI Read RSSI sentinel for LE.
std::optional<int8_t> current_ble_rssi(int8_t dbm, uint64_t sampled_ms, uint64_t now_ms,
                                       uint64_t lifetime_ms);
} // namespace bridge
