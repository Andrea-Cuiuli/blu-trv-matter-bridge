// SPDX-License-Identifier: Apache-2.0
#pragma once
#include "bridge/position_observation.hpp"
#include "bridge/trv_setpoint.hpp"
#include "position_rejections.h"
#include <cstddef>
enum class TrvMaintenance { calibrate, regulated, valve_only };
bool queue_trv_maintenance(size_t slot, const bridge::EnrollmentId &id, TrvMaintenance command);
bool queue_position_read(size_t slot, const bridge::EnrollmentId &id);
struct TrvPollTrace {
    const char *step = "waiting";
    int result = -1;
    uint64_t observed_ms = 0;
};
TrvPollTrace trv_poll_trace(size_t slot, const bridge::EnrollmentId &id);
CommandAdmission queue_matter_position(size_t slot, const bridge::EnrollmentId &id, uint8_t expected,
                                       uint8_t target);
bool queue_matter_setpoint(size_t slot, const bridge::EnrollmentId &id, const bridge::TrvClimate &observed,
                           int target);
void register_trv_gatt_probe();
bool trv_gatt_probe_active();
#include <nimble/ble.h>
bool enroll_pairing_peer(const ble_addr_t &target, bool regulated);
#include "trv_staging.h"
bool queue_trv_firmware_update(size_t slot, const bridge::EnrollmentId &id,
                               const trv_staging::Package &package, const bridge::TrvFirmware &installed);
