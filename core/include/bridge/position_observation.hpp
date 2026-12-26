// SPDX-License-Identifier: Apache-2.0
#pragma once
#include <array>
#include <cstdint>
#include <optional>

namespace bridge {
using EnrollmentId = std::array<uint8_t, 16>;
struct PositionObservation {
    EnrollmentId source{};
    uint64_t observed_ms = 0;
    std::optional<uint8_t> position;
    // Losing the result of a command invalidates the percentage, not the
    // timestamp of the last authenticated read. Never extend it on failure.
    void invalidate_level() { position.reset(); }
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
