// SPDX-License-Identifier: Apache-2.0
#pragma once
#include "bridge/position_observation.hpp"
#include "bridge/trv_firmware.hpp"
#include "bridge/trv_position_write.hpp"
#include "bridge/trv_readback.hpp"
#include "bridge/trv_sensor_sample.hpp"
#include "bridge/trv_setpoint.hpp"
#include <cstddef>
#include <esp_err.h>

void initialize_position_bindings();
void publish_trv_positions();
void observe_trv_firmware(size_t slot, const bridge::EnrollmentId &id, const bridge::TrvFirmware &value);
void observe_trv_health(size_t slot, const bridge::EnrollmentId &id, const bridge::TrvHealth &health,
                        bool poll);
void show_trv_positions(uint64_t now_ms);
void observe_trv_position(size_t slot, const bridge::EnrollmentId &source, uint8_t percent, uint64_t now_ms);
void record_trv_sensor_read(size_t slot, const bridge::EnrollmentId &source,
                            std::optional<bridge::TrvSensorSample> sample, int8_t link_rssi);
void expire_trv_position_sample(size_t slot, const bridge::EnrollmentId &id, bool submitted);
void invalidate_trv_position(size_t slot);
esp_err_t remove_trv_endpoint(size_t slot, const bridge::EnrollmentId &id);
void finish_matter_position(size_t slot, const bridge::EnrollmentId &id, bridge::PositionReceipt receipt);
void observe_trv_climate(size_t slot, const bridge::EnrollmentId &id,
                         std::optional<bridge::TrvClimate> state);

void enroll_trv_position(size_t slot, const bridge::EnrollmentId &id);

uint16_t physical_endpoint(size_t slot);
bool request_trv_calibration(uint16_t ep);
void begin_calibration_observation(size_t slot, const bridge::EnrollmentId &id, uint64_t now);
size_t format_trv_diagnostics(char *buffer, size_t size);
void finish_calibration_request(size_t slot, const bridge::EnrollmentId &id, bool submitted,
                                bool acknowledged);
bool waiting_for_calibration(size_t slot);
void calibration_queued(size_t slot, const bridge::EnrollmentId &id);
uint16_t trv_install_action(size_t slot, char *name, size_t size);
bool request_trv_update(size_t slot);
size_t format_trv_update_log(char *out, size_t size);
bool open_trv_staging();
