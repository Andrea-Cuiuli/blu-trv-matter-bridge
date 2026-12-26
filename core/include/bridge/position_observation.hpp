// SPDX-License-Identifier: Apache-2.0
#pragma once
#include <array>
#include <cstdint>
#include <optional>

namespace bridge {
using EnrollmentId = std::array<uint8_t, 16>;
inline constexpr uint32_t position_settle_ms = 12000;

struct PositionObservation {
    EnrollmentId source{};
    uint64_t observed_ms = 0;
    std::optional<uint8_t> position;
    uint64_t read_after_ms = 0;

    // Losing the result of a command invalidates the percentage, not the
    // timestamp of the last authenticated read. Never extend it on failure.
    void invalidate_level(uint64_t now_ms, bool submitted) {
        position.reset();
        // A disconnected write may have moved the motor. Even an independent
        // read can echo its target before the usual settling interval ends.
        if (submitted)
            read_after_ms = now_ms + position_settle_ms;
    }
    void observe(const EnrollmentId &id, uint64_t read_ms, uint8_t level) {
        if (level > 100 || (source == id && (read_ms < read_after_ms || read_ms < observed_ms)))
            return;
        *this = {id, read_ms, level};
    }
    bool recent_contact(const EnrollmentId &expected, uint64_t now, uint64_t lifetime) const {
        return (observed_ms != 0 || position.has_value()) && source == expected && now >= observed_ms &&
               now - observed_ms < lifetime;
    }
    std::optional<uint8_t> current(const EnrollmentId &expected, uint64_t now, uint64_t lifetime) const {
        if (!position || *position > 100 || !recent_contact(expected, now, lifetime))
            return std::nullopt;
        return position;
    }
};
} // namespace bridge
