// SPDX-License-Identifier: Apache-2.0
#pragma once
#include "bridge/trv_readback.hpp"
#include <array>
#include <cstdint>

namespace bridge {
// A position request is consumed immediately before submission on the BLE host task.
// Only complete, decoded fields from the current encrypted connection are used.
enum class PositionDecision { reject, already_at_target, write };
enum class PositionPrecondition { match_expected, match_expected_or_target };

// EndUserSupport v3 wire values. A successful Matter Invoke only admits work.
enum class PositionStage : uint8_t {
    none,
    link,
    security,
    discovery,
    target,
    position,
    calibration,
    functions,
    errors,
    precondition,
    submission,
    acknowledgement,
    first_read,
    delayed_read,
    mismatch,
    verified
};
struct PositionReceipt {
    uint8_t target = 0;
    PositionStage stage = PositionStage::none;
    uint16_t result = 0;
};

// Only an identical Close can share an unfinished operation. The completion
// counter changes on the BLE task before the Matter task clears the target.
struct PendingPosition {
    std::optional<uint8_t> target;
    uint32_t started_at = 0;
    bool active(uint32_t completions) const { return target && completions == started_at; }
    bool duplicate_close(uint8_t requested, uint32_t completions) const {
        return requested == 0 && target == 0 && active(completions);
    }
};

// A submitted command or an already-at-target preflight requires a settled
// read. A failed preflight may only retain an independently verified sample.
inline bool invalidate_position(bool preflight_verified, bool verifying, bool delayed_read) {
    return !preflight_verified || (verifying && !delayed_read);
}
struct TrvPositionWrite {
    int expected = -1;
    int target = -1;
    uint64_t expires_ms = 0;
    PositionPrecondition precondition = PositionPrecondition::match_expected;

    // The thermostat setpoint is independent of direct valve control. Use the
    // same field list for scheduling, retry and the final admission check.
    using Readings = std::array<std::optional<int>, size_t(TrvReadField::count)>;
    static constexpr bool requires_read(TrvReadField field) {
        return field == TrvReadField::position || field == TrvReadField::calibration ||
               field == TrvReadField::functions || field == TrvReadField::errors;
    }
    static std::optional<TrvReadField> missing_read(const Readings &values) {
        for (size_t i = 0; i < values.size(); ++i)
            if (requires_read(TrvReadField(i)) && !values[i])
                return TrvReadField(i);
        return std::nullopt;
    }

    // Only missing reads can be repeated, once, on the same secured link.
    // take() consumes the deadline even on rejection, so a write cannot replay.
    bool retry_incomplete_read(bool retried, uint64_t now_ms) const {
        return !retried && now_ms < expires_ms;
    }

    PositionDecision take(const Readings &values, uint64_t now_ms) {
        const uint64_t deadline = expires_ms;
        expires_ms = 0;
        const auto position = values[size_t(TrvReadField::position)];
        const auto functions = values[size_t(TrvReadField::functions)];
        if (now_ms >= deadline || expected < 0 || expected > 100 || target < 0 || target > 100 ||
            missing_read(values) || (*functions & 1) || values[size_t(TrvReadField::calibration)] != 1 ||
            values[size_t(TrvReadField::errors)] != 0)
            return PositionDecision::reject;
        // An absolute Matter command may confirm a target already reached by the valve.
        // A differing live value still needs to match the expected start before any write.
        if (position != expected &&
            !(precondition == PositionPrecondition::match_expected_or_target && position == target))
            return PositionDecision::reject;
        return position == target ? PositionDecision::already_at_target : PositionDecision::write;
    }
};
} // namespace bridge
