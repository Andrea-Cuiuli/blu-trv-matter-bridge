// SPDX-License-Identifier: Apache-2.0
#pragma once
#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>

namespace bridge {
// Private identity bindings, separate from both Matter fabrics and BLE keys.
// Pending reservations survive failed pairing; slots are never silently reused.
enum class EnrollmentState : uint8_t { empty, pending, verified, removing };
struct TrvBinding {
    EnrollmentState state = EnrollmentState::empty;
    uint8_t address_type = 0;
    std::array<uint8_t, 6> address{};   // BLE little-endian public/static identity
    std::array<uint8_t, 16> identity{}; // unique to this physical enrollment
};
struct Enrollment {
    static constexpr size_t capacity = 4;
    static constexpr size_t encoded_size = 8 + capacity * 24;
    std::array<TrvBinding, capacity> slots{};
    bool valid() const;
    std::optional<size_t> pairing_slot(uint8_t type, const std::array<uint8_t, 6> &address) const;
    bool reserve(size_t slot, const TrvBinding &binding);
    bool begin_repair(size_t slot, uint8_t type, const std::array<uint8_t, 6> &selected);
    bool begin_removal(size_t slot, const std::optional<std::array<uint8_t, 6>> &expected_peer);
    bool finish_removal(size_t slot);
    std::array<uint8_t, encoded_size> encode() const;
    static std::optional<Enrollment> decode(const uint8_t *data, size_t size);
};

constexpr std::optional<bool> button_regulation(int64_t milliseconds) {
    if (milliseconds >= 1000 && milliseconds < 3000)
        return false;
    if (milliseconds >= 4500 && milliseconds <= 8000)
        return true;
    return std::nullopt;
}

// The Shelly flag is configuration, not a side effect of a position command.
// Preserve every other bit, including unknown future functions.
constexpr uint16_t valve_only_functions(uint16_t current) { return current & uint16_t(~uint16_t(1)); }
constexpr bool valve_only_enabled(uint16_t current) { return !(current & 1); }
} // namespace bridge
