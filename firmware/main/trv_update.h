// SPDX-License-Identifier: Apache-2.0
#pragma once
#include "bridge/position_observation.hpp"
#include "trv_staging.h"
#include <cstddef>
#include <cstdint>

namespace trv_update {
enum class State {
    idle,
    checking,
    handover,
    searching,
    transferring,
    confirming,
    confirmed,
    failed,
    uncertain
};
struct Status {
    State state;
    unsigned percent;
};
bool matches_source(const char *observed);
bool preparing(size_t slot, const bridge::EnrollmentId &id, const trv_staging::Package &package,
               const bridge::TrvFirmware &installed);
void cancel_normal();
void start_normal(uint16_t conn, bool (*secure)(), void (*end)(int));
bool handover_disconnected(void (*finished)(int));
void operation_finished(size_t slot, const bridge::EnrollmentId &id, bool failed);
void firmware_observed(size_t slot, const bridge::EnrollmentId &id, const char *build);
Status status(size_t slot, const bridge::EnrollmentId &id, const char *target = nullptr);
} // namespace trv_update
