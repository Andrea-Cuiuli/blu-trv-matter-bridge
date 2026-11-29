// SPDX-License-Identifier: Apache-2.0
#pragma once
#include "bridge/enrollment.hpp"
#include "bridge/position_observation.hpp"
#include <esp_matter.h>
#include <optional>

struct RoomRequest {
    std::optional<int> deci_c; // Empty restores the internal sensor.
    uint64_t expires_ms = 0;
    uint32_t generation = 0;
    bool valve_only_trial = false;
    bool previously_owned = false;
};
bool room_request_current(size_t slot, const RoomRequest &request);
void room_rpc_finished(size_t slot, const RoomRequest &request, int result);
bool queue_room_rpc(size_t slot, const bridge::EnrollmentId &id, const RoomRequest &request);
void service_room_source(size_t slot, uint16_t ep, const bridge::EnrollmentId &id, uint64_t now);
void reset_room_source(size_t slot);
void register_room_console();
bool mark_room_owned(size_t slot, const bridge::EnrollmentId &id);
bool room_may_forget(size_t slot, const bridge::EnrollmentId &id);
