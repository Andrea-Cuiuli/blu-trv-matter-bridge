// SPDX-License-Identifier: Apache-2.0
#pragma once
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <optional>
namespace bridge {
struct RoomReading {
    std::optional<int> deci_c;
    uint64_t expires_ms = 0;
    bool pending = false;

    bool expired(uint64_t now) const { return deci_c && now >= expires_ms; }
    // A failed sensor read cannot renew a reading or queue the previous value again.
    std::optional<int> next(uint64_t now) const { return pending && !expired(now) ? deci_c : std::nullopt; }
};
// Matter reports hundredths of a degree; Shelly accepts tenths. Round ties away from zero.
constexpr std::optional<int> room_deci_c(int centi) {
    if (centi < -27315 || centi > INT16_MAX)
        return std::nullopt;
    const int rounded = (centi + (centi < 0 ? -5 : 5)) / 10;
    return rounded < -2731 ? -2731 : rounded;
}
// Omitting t_C selects the internal sensor. Numeric zero is a real external reading.
inline int format_room_rpc(char *out, size_t size, unsigned id, std::optional<int> deci) {
    if (!out || !size || !id || (deci && (*deci < -2731 || *deci > 3277)))
        return -1;
    char field[32]{};
    if (deci) {
        const int n = std::abs(*deci);
        std::snprintf(field, sizeof(field), ",\"t_C\":%s%d.%d", *deci < 0 ? "-" : "", n / 10, n % 10);
    }
    const int n = std::snprintf(out, size,
                                "{\"id\":%u,\"src\":\"blu-bridge\",\"method\":\"TRV.SetExternalTemperature\","
                                "\"params\":{\"id\":0%s}}",
                                id, field);
    return n > 0 && size_t(n) < size ? n : -1;
}
} // namespace bridge
