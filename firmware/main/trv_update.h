// SPDX-License-Identifier: Apache-2.0
#pragma once
#include "bridge/position_observation.hpp"
#include <cstddef>
#include <cstdint>

namespace trv_update {
inline constexpr char source[] = "20260728-102342/v1.5.0@aa8644cc";
inline constexpr char target[] = "20261118-081429/v1.5.2@1cf4e423";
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
bool packaged();
const char *staged_digest();
bool preparing(size_t slot, const bridge::EnrollmentId &id);
void cancel_normal();
void start_normal(uint16_t conn, bool (*secure)(), void (*end)(int));
bool handover_disconnected(void (*finished)(int));
void operation_finished(size_t slot, const bridge::EnrollmentId &id, bool failed);
void firmware_observed(size_t slot, const bridge::EnrollmentId &id, const char *build);
Status status(size_t slot, const bridge::EnrollmentId &id);
} // namespace trv_update
