// SPDX-License-Identifier: Apache-2.0
#pragma once
#include <array>
#include <cstddef>
#include <cstdint>
#include <numeric>

enum class CommandAdmission {
    accepted,
    unavailable,
    valve_fault,
    pending,
    ble_scan,
    ble_unsynced,
    ble_busy,
    invalid,
    count
};
constexpr std::array<const char *, size_t(CommandAdmission::count)> admission_names{
    "none", "unavailable", "valve_fault", "pending", "ble_scan", "ble_unsynced", "ble_busy", "invalid"};

struct PositionRejections {
    std::array<uint32_t, admission_names.size()> counts{};
    CommandAdmission last = CommandAdmission::accepted;
    uint64_t last_ms = 0;
    int last_target = -1;

    void record(CommandAdmission reason, uint8_t target, uint64_t now) {
        ++counts[size_t(reason)];
        last = reason;
        last_ms = now;
        last_target = target;
    }

    uint32_t total() const { return std::accumulate(counts.begin(), counts.end(), uint32_t{0}); }
};
