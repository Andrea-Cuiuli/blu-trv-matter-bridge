// SPDX-License-Identifier: Apache-2.0
#include "bridge/trv_readback.hpp"

namespace bridge {
std::optional<bool> TrvHealth::general_valve_fault(uint64_t now, uint64_t lifetime) const {
    if (!errors || !fresh(now, lifetime))
        return std::nullopt;
    if (*errors == 0)
        return false;
    constexpr int documented_errors = 0x0f; // Calibration, back cover, battery current, external temperature.
    if ((*errors & documented_errors) != 0)
        return true;
    return std::nullopt;
}

TrvValveFault::Change TrvValveFault::observe(std::optional<bool> value) {
    if (value == current_)
        return Change::none;
    current_ = value;
    if (value && *value != last_known_active_) {
        last_known_active_ = *value;
        return Change::fault;
    }
    return Change::availability;
}

std::optional<int8_t> current_ble_rssi(int8_t dbm, uint64_t sampled_ms, uint64_t now_ms,
                                       uint64_t lifetime_ms) {
    if (dbm < -127 || dbm > 20 || now_ms < sampled_ms || now_ms - sampled_ms >= lifetime_ms)
        return std::nullopt;
    return dbm;
}

std::optional<int> decode_trv_readback(TrvReadField field, const uint8_t *data, size_t size) {
    if (!data || field >= TrvReadField::count)
        return std::nullopt;
    if (field == TrvReadField::boost_active || field == TrvReadField::override_active) {
        const size_t width = field == TrvReadField::boost_active ? 4 : 3;
        if (size != width || data[0] > 1)
            return std::nullopt;
        return data[0];
    }
    const bool temperature = field == TrvReadField::target || field == TrvReadField::min_target ||
                             field == TrvReadField::max_target;
    size_t expected =
        temperature || field == TrvReadField::functions || field == TrvReadField::external_raw_u16 ? 2 : 1;
    if (size != expected)
        return std::nullopt;
    int value = data[0];
    if (size == 2)
        value |= int(data[1]) << 8;
    switch (field) {
    case TrvReadField::min_target:
    case TrvReadField::max_target:
    case TrvReadField::target:
        if (value < 40 || value > 300)
            return std::nullopt;
        return value * 10; // vendor deci-Celsius to Matter centi-Celsius
    case TrvReadField::position:
        if (value > 100)
            return std::nullopt;
        break;
    case TrvReadField::minimum_opening:
        if (value > 99)
            return std::nullopt;
        break;
    case TrvReadField::calibration:
        if (value > 1)
            return std::nullopt;
        break;
    default:
        break; // Preserve status bits; mapping is a separate semantic decision.
    }
    return value;
}
} // namespace bridge
