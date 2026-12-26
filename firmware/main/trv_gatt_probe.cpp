// SPDX-License-Identifier: Apache-2.0
#include "trv_gatt_probe.h"
#include "ble_diagnostics.h"
#include "bridge/enrollment.hpp"
#include "bridge/trv_position_write.hpp"
#include "bridge/trv_readback.hpp"
#include "matter_trv_position.h"
#include "room_source.h"
#include "trv_binding_store.h"
#include "trv_room_rpc.h"
#include "trv_update.h"
#include <algorithm>
#include <array>
#include <atomic>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <esp_console.h>
#include <esp_random.h>
#include <esp_timer.h>
#include <freertos/FreeRTOS.h>
#include <host/ble_att.h>
#include <host/ble_gap.h>
#include <host/ble_gatt.h>
#include <host/ble_hs.h>
#include <host/ble_hs_id.h>
#include <host/ble_store.h>
#include <limits>
#include <nimble/nimble_port.h>
#include <os/os_mbuf.h>

namespace {
constexpr size_t field_count = size_t(bridge::TrvReadField::count);
const char *names[] = {"target_centi_c",  "position",           "calibration",        "functions",
                       "errors",          "min_target_centi_c", "max_target_centi_c", "external_raw_u16",
                       "minimum_opening", "boost_active",       "override_active"};
const char *uuids[] = {"4936d0ba-ff05-472c-907b-6551898fc016", "c3020a1d-f05b-4430-b2e9-f97df761c33b",
                       "6db6f15e-43d6-425e-8669-5b449ab08250", "7ff16da2-6f68-4dc6-a97a-bee89d36e739",
                       "00a347f9-4a0a-4ad4-a2d5-1cc01f9b3fe8", "a4e3b1d7-7c92-4f38-b5a1-1d2e3f4a5b6c",
                       "b5f4c2e8-8da3-5049-c6b2-2e3f4a5b6c7d", "5cb70992-381e-4c21-84d8-b7fd1173597e",
                       "8f4ec08c-91be-4e44-b75a-59c0432cd5b2", "3becac15-13db-4e51-bcb0-3a3f79376604",
                       "9e592fdf-20f4-4d8a-aeae-fa588b642e12"};
static_assert(std::size(names) == field_count && std::size(uuids) == field_count);
enum class Phase { idle, queued, connecting, security, services, reading, configuring, disconnecting, done };
const char *phases[] = {"idle",    "queued",      "connecting",    "security", "services",
                        "reading", "configuring", "disconnecting", "done"};
enum class Operation {
    probe,
    enroll,
    reconnect,
    valve_only,
    repair,
    position,
    set_position,
    matter_position,
    matter_setpoint,
    room,
    button_valve,
    button_heat,
    calibrate,
    mode_heat,
    mode_valve,
    update
};
const char *operations[] = {"probe",           "enroll",    "reconnect",    "valve_only",
                            "repair",          "position",  "set_position", "matter_position",
                            "matter_setpoint", "room",      "button_valve", "button_heat",
                            "calibrate",       "mode_heat", "mode_valve",   "update"};
bool writes_position(Operation op) {
    return op == Operation::set_position || op == Operation::matter_position;
}
bool changes_mode(Operation op) { return op == Operation::mode_heat || op == Operation::mode_valve; }
bool maintenance(Operation op) { return changes_mode(op) || op == Operation::calibrate; }
uint64_t maintenance_deadline = 0;
bool guided(Operation op) { return op == Operation::button_valve || op == Operation::button_heat; }
bool pairs_peer(Operation op) { return guided(op) || op == Operation::enroll || op == Operation::repair; }
struct Snapshot {
    Phase phase = Phase::idle;
    int result = 0;
    std::array<std::optional<int>, field_count> values;
    std::array<int, field_count> status;
    uint64_t elapsed_ms = 0;
    Operation operation = Operation::probe;
    int slot = -1;
    int expected = -1, target = -1;
    std::optional<int> preflight_position;
    bool submitted = false, acknowledged = false;
    std::optional<int> first_position, later_position;
    bool encrypted = false, bonded = false, authenticated = false;
    std::optional<int> sensor_result;
    std::optional<bridge::TrvSensorSample> sensor_sample;
    std::optional<int> firmware_result;
};
Snapshot snapshot;
struct PollRecord {
    bridge::EnrollmentId id{};
    TrvPollTrace trace;
};
std::array<PollRecord, bridge::Enrollment::capacity> polls;
std::optional<Snapshot> last_setpoint;
std::array<std::optional<Snapshot>, 2> position_history; // newest completed command first
portMUX_TYPE snapshot_lock = portMUX_INITIALIZER_UNLOCKED;
std::atomic<bool> active{false};
ble_npl_event start_event;
ble_npl_callout timeout;
ble_npl_callout position_followup;
bridge::TrvPositionWrite position_request;
using bridge::PositionStage;
PositionStage position_stage = PositionStage::none;
bool position_retried = false;
bool preflight_verified = false;
bool verifying_position = false;
bridge::TrvSetpointWrite setpoint_request;
RoomRequest room_request;
std::optional<uint8_t> room_packet;
bool room_ack = false;
ble_npl_callout room_verify;
bool verifying_setpoint = false;
bool setpoint_observed_after_write = false;
bridge::EnrollmentId requested_identity{};
ble_addr_t peer;
ble_uuid_any_t service_uuid;
ble_uuid_any_t sample_uuid;
uint16_t sample_handle = 0;
const ble_uuid16_t firmware_uuid = BLE_UUID16_INIT(0x2a26); // Firmware Revision String
uint16_t firmware_handle = 0;
bridge::TrvFirmwareRead firmware_read;
struct FirmwareSchedule {
    bridge::EnrollmentId identity{};
    uint64_t next_ms = 0;
};
std::array<FirmwareSchedule, bridge::Enrollment::capacity> firmware_schedule;
std::array<ble_uuid_any_t, field_count> characteristic_uuids;
std::array<uint16_t, field_count> handles{};
uint16_t connection = BLE_HS_CONN_HANDLE_NONE;
uint16_t service_start = 0, service_end = 0;
size_t reading = 0;
constexpr size_t first_limit = size_t(bridge::TrvReadField::min_target);
constexpr size_t position_field = size_t(bridge::TrvReadField::position);
uint64_t position_observed_ms = 0;
unsigned successes = 0;
int final_result = 0;
bool bonding_overridden = false;
bool stopping = false;
uint8_t saved_bonding = 0;
uint64_t started_ms = 0;
Operation operation = Operation::probe;
size_t selected_slot = 0;
bridge::Enrollment bindings;
bool secured = false;
uint16_t expected_functions = 0;

bool peer_has_key(const ble_addr_t &address) {
    ble_store_key_sec key{};
    key.peer_addr = address;
    ble_store_value_sec value{};
    const int result = ble_store_read_peer_sec(&key, &value);
    bool found = result == 0 && value.ltk_present && value.key_size == 16;
    // Key bytes stay local to this lookup and are never returned or logged.
    volatile uint8_t *bytes = reinterpret_cast<volatile uint8_t *>(&value);
    for (size_t i = 0; i < sizeof(value); ++i)
        bytes[i] = 0;
    return found;
}
bool secure_peer() {
    ble_gap_conn_desc desc{};
    if (ble_gap_conn_find(connection, &desc) || !desc.sec_state.encrypted || !desc.sec_state.bonded ||
        desc.sec_state.key_size != 16 || (desc.peer_id_addr.type & 1) != peer.type ||
        std::memcmp(desc.peer_id_addr.val, peer.val, 6) || !peer_has_key(peer))
        return false;
    portENTER_CRITICAL(&snapshot_lock);
    snapshot.encrypted = desc.sec_state.encrypted;
    snapshot.bonded = desc.sec_state.bonded;
    snapshot.authenticated = desc.sec_state.authenticated;
    portEXIT_CRITICAL(&snapshot_lock);
    return true;
}

// The host task owns the admitted operation. Keep its automatic read result after the link closes.
void poll_step(const char *step) {
    if (operation != Operation::position)
        return;
    portENTER_CRITICAL(&snapshot_lock);
    polls[selected_slot].trace = {step, -1, uint64_t(esp_timer_get_time() / 1000)};
    portEXIT_CRITICAL(&snapshot_lock);
}
void phase(Phase value) {
    if (value != Phase::disconnecting)
        poll_step(phases[size_t(value)]);
    portENTER_CRITICAL(&snapshot_lock);
    snapshot.phase = value;
    portEXIT_CRITICAL(&snapshot_lock);
}
void finish(int result) {
    if (operation == Operation::update) {
        cancel_room_rpc();
        trv_update::operation_finished(selected_slot, requested_identity, result != 0);
        firmware_schedule[selected_slot] = {};
    }
    if (operation == Operation::calibrate)
        finish_calibration_request(selected_slot, requested_identity, snapshot.submitted,
                                   snapshot.acknowledged);
    if (operation == Operation::room) {
        cancel_room_rpc();
        ble_npl_callout_stop(&room_verify);
        room_rpc_finished(selected_slot, room_request, result);
    }
    ble_npl_callout_stop(&timeout);
    ble_npl_callout_stop(&position_followup);
    if (writes_position(operation) && bridge::invalidate_position(preflight_verified, verifying_position,
                                                                  snapshot.later_position.has_value()))
        expire_trv_position_sample(selected_slot,
                                   operation == Operation::matter_position
                                       ? requested_identity
                                       : bindings.slots[selected_slot].identity,
                                   snapshot.submitted);
    if (changes_mode(operation) && snapshot.submitted && result)
        observe_trv_climate(selected_slot, requested_identity, std::nullopt);
    if (operation == Operation::matter_setpoint && snapshot.submitted && !setpoint_observed_after_write)
        observe_trv_climate(selected_slot, requested_identity, std::nullopt);
    if (bonding_overridden) {
        ble_hs_cfg.sm_bonding = saved_bonding;
        bonding_overridden = false;
    }
    connection = BLE_HS_CONN_HANDLE_NONE;
    portENTER_CRITICAL(&snapshot_lock);
    if (operation == Operation::position) {
        auto &trace = polls[selected_slot].trace;
        trace.result = result;
        trace.observed_ms = uint64_t(esp_timer_get_time() / 1000);
    }
    snapshot.phase = Phase::done;
    snapshot.result = result;
    snapshot.elapsed_ms = uint64_t(esp_timer_get_time() / 1000) - started_ms;
    if (operation == Operation::matter_setpoint)
        last_setpoint = snapshot;
    if (writes_position(operation)) {
        position_history[1] = position_history[0];
        position_history[0] = snapshot;
    }
    portEXIT_CRITICAL(&snapshot_lock);
    if (operation == Operation::matter_position) {
        finish_matter_position(selected_slot, requested_identity,
                               {uint8_t(position_request.target), position_stage, uint16_t(result)});
    }
    active.store(false);
}
void disconnect(int result) {
    if (stopping)
        return;
    stopping = true;
    final_result = result;
    phase(Phase::disconnecting);
    if (connection != BLE_HS_CONN_HANDLE_NONE) {
        int err = ble_gap_terminate(connection, BLE_ERR_REM_USER_CONN_TERM);
        if (err == BLE_HS_ENOTCONN)
            finish(result);
    } else if (!ble_gap_conn_active()) {
        finish(result);
    } else {
        int err = ble_gap_conn_cancel();
        if (err != 0)
            finish(result);
    }
}
void next_read();
std::optional<bridge::TrvClimate> climate_readback();
void complete_mode(int status) {
    if (!status && changes_mode(operation))
        observe_trv_climate(selected_slot, requested_identity, climate_readback());
    if (!status && guided(operation)) {
        bindings.slots[selected_slot].state = bridge::EnrollmentState::verified;
        if (save_trv_bindings(bindings) != ESP_OK)
            status = BLE_HS_ESTORE_FAIL;
    }
    if (!status && guided(operation))
        enroll_trv_position(selected_slot, bindings.slots[selected_slot].identity);
    disconnect(status);
}
int confirm_functions(uint16_t conn, const ble_gatt_error *error, ble_gatt_attr *attribute, void *) {
    if (!active.load() || stopping || conn != connection)
        return 0;
    int status = error->status;
    std::optional<int> value;
    uint8_t bytes[2];
    if (!status && attribute && attribute->om && OS_MBUF_PKTLEN(attribute->om) == 2 &&
        os_mbuf_copydata(attribute->om, 0, 2, bytes) == 0)
        value = bridge::decode_trv_readback(bridge::TrvReadField::functions, bytes, 2);
    if (!status && (!value || *value != expected_functions || !secure_peer()))
        status = BLE_HS_EBADDATA;
    portENTER_CRITICAL(&snapshot_lock);
    snapshot.values[3] = value;
    snapshot.status[3] = status;
    portEXIT_CRITICAL(&snapshot_lock);
    complete_mode(status);
    return 0;
}
int functions_written(uint16_t conn, const ble_gatt_error *error, ble_gatt_attr *, void *) {
    if (!active.load() || stopping || conn != connection)
        return 0;
    int err = error->status;
    if (!err)
        err = ble_gattc_read(connection, handles[3], confirm_functions, nullptr);
    if (err)
        disconnect(err);
    return 0;
}
int position_readback(uint16_t conn, const ble_gatt_error *error, ble_gatt_attr *attr, void *arg) {
    if (!active.load() || stopping || conn != connection || !writes_position(operation))
        return 0;
    uint8_t byte;
    std::optional<int> value;
    if (!error->status && attr && attr->om && OS_MBUF_PKTLEN(attr->om) == 1 &&
        os_mbuf_copydata(attr->om, 0, 1, &byte) == 0 && secure_peer())
        value = bridge::decode_trv_readback(bridge::TrvReadField::position, &byte, 1);
    if (!value) {
        disconnect(error->status ? error->status : BLE_HS_EBADDATA);
        return 0;
    }
    const bool later = arg != nullptr;
    // The immediate register can echo the request before the motor settles.
    // Keep that observation in USB history only.
    if (later)
        observe_trv_position(selected_slot, bindings.slots[selected_slot].identity, uint8_t(*value),
                             esp_timer_get_time() / 1000);
    portENTER_CRITICAL(&snapshot_lock);
    (later ? snapshot.later_position : snapshot.first_position) = value;
    snapshot.values[position_field] = value;
    portEXIT_CRITICAL(&snapshot_lock);
    if (later) {
        position_stage =
            *value == position_request.target ? PositionStage::verified : PositionStage::mismatch;
        disconnect(*value == position_request.target ? 0 : BLE_HS_EAGAIN);
    } else {
        position_stage = PositionStage::delayed_read;
        if (ble_npl_callout_reset(&position_followup,
                                  ble_npl_time_ms_to_ticks32(bridge::position_settle_ms)) != BLE_NPL_OK)
            disconnect(BLE_HS_ENOMEM);
    }
    return 0;
}
void read_position_again(ble_npl_event *) {
    if (!active.load() || stopping || !writes_position(operation))
        return;
    if (int err = ble_gattc_read(connection, handles[position_field], position_readback, &position_followup))
        disconnect(err);
}
int position_written(uint16_t conn, const ble_gatt_error *error, ble_gatt_attr *, void *) {
    if (!active.load() || stopping || conn != connection || !writes_position(operation))
        return 0;
    int err = error->status;
    if (!err) {
        portENTER_CRITICAL(&snapshot_lock);
        snapshot.acknowledged = true;
        portEXIT_CRITICAL(&snapshot_lock);
        position_stage = PositionStage::first_read;
        phase(Phase::reading);
        err = ble_gattc_read(conn, handles[position_field], position_readback, nullptr);
    }
    if (err)
        disconnect(err);
    return 0;
}
void apply_position_request() {
    position_stage = PositionStage::precondition;
    const auto decision = position_request.take(snapshot.values, esp_timer_get_time() / 1000);
    if (decision == bridge::PositionDecision::reject) {
        disconnect(BLE_HS_EINVAL);
        return;
    }
    verifying_position = true;
    if (decision == bridge::PositionDecision::already_at_target) {
        position_stage = PositionStage::first_read;
        if (int err = ble_gattc_read(connection, handles[position_field], position_readback, nullptr))
            disconnect(err);
        return;
    }
    phase(Phase::configuring);
    position_stage = PositionStage::submission;
    const uint8_t target = uint8_t(position_request.target);
    if (int err = ble_gattc_write_flat(connection, handles[position_field], &target, 1, position_written,
                                       nullptr)) {
        disconnect(err);
        return;
    }
    position_stage = PositionStage::acknowledgement;
    portENTER_CRITICAL(&snapshot_lock);
    snapshot.submitted = true;
    portEXIT_CRITICAL(&snapshot_lock);
}
void finish_firmware_read(int rc) {
    auto &schedule = firmware_schedule[selected_slot];
    if (!rc) {
        observe_trv_firmware(selected_slot, schedule.identity, firmware_read.value);
        schedule.next_ms = uint64_t(esp_timer_get_time() / 1000) + 6 * 60 * 60 * 1000;
    }
    portENTER_CRITICAL(&snapshot_lock);
    snapshot.firmware_result = rc;
    portEXIT_CRITICAL(&snapshot_lock);
    disconnect(0); // Metadata failure does not invalidate confirmed telemetry.
}
int firmware_fragment(uint16_t conn, const ble_gatt_error *error, ble_gatt_attr *attr, void *) {
    if (!active.load() || stopping || conn != connection)
        return BLE_HS_EDONE;
    if (error->status == BLE_HS_EDONE) {
        finish_firmware_read(firmware_read.length && secure_peer() ? 0 : BLE_HS_EBADDATA);
        return 0;
    }
    uint8_t bytes[64];
    if (!error->status && attr && attr->handle == firmware_handle && attr->om) {
        const size_t len = OS_MBUF_PKTLEN(attr->om);
        if (len <= sizeof(bytes) && os_mbuf_copydata(attr->om, 0, len, bytes) == 0 &&
            firmware_read.append(attr->offset, bytes, len))
            return 0;
    }
    finish_firmware_read(error->status ? error->status : BLE_HS_EBADDATA);
    return BLE_HS_EDONE;
}
int firmware_lookup(uint16_t conn, const ble_gatt_error *error, ble_gatt_attr *attr, void *) {
    if (!active.load() || stopping || conn != connection)
        return BLE_HS_EDONE;
    if (!error->status && attr && !firmware_handle) {
        firmware_handle = attr->handle;
        return 0;
    }
    if (error->status == BLE_HS_EDONE && firmware_handle) {
        // A read-by-type response can truncate the build ID. Fetch the entire characteristic.
        if (int rc = ble_gattc_read_long(conn, firmware_handle, 0, firmware_fragment, nullptr))
            finish_firmware_read(rc);
    } else {
        finish_firmware_read(error->status ? error->status : BLE_HS_EBADDATA);
    }
    return BLE_HS_EDONE;
}
void finish_sensor_read(int rc, std::optional<bridge::TrvSensorSample> sample = {}) {
    int8_t rssi = bridge::ble_rssi_unavailable;
    if (!secure_peer() || ble_gap_conn_rssi(connection, &rssi) != 0)
        rssi = bridge::ble_rssi_unavailable;
    record_trv_sensor_read(selected_slot, bindings.slots[selected_slot].identity, sample, rssi);
    portENTER_CRITICAL(&snapshot_lock);
    snapshot.sensor_result = rc;
    snapshot.sensor_sample = sample;
    portEXIT_CRITICAL(&snapshot_lock);
    const auto &id = bindings.slots[selected_slot].identity;
    const uint64_t now = esp_timer_get_time() / 1000;
    auto &schedule = firmware_schedule[selected_slot];
    if (operation != Operation::reconnect && schedule.identity == id && now < schedule.next_ms &&
        trv_update::status(selected_slot, id).state != trv_update::State::confirming) {
        disconnect(0);
        return;
    }
    schedule = {id, now + 60 * 60 * 1000};
    firmware_handle = 0;
    firmware_read = {};
    if (int err =
            ble_gattc_read_by_uuid(connection, 1, UINT16_MAX, &firmware_uuid.u, firmware_lookup, nullptr))
        finish_firmware_read(err);
}
// Limits are optional on older firmware. A partial or unreadable pair is not usable.
std::optional<bridge::TrvClimate> climate_readback() {
    const auto &v = snapshot.values;
    if (!v[0] || !v[3])
        return std::nullopt;
    const bool limits = handles[first_limit] || handles[first_limit + 1];
    if (limits && (!v[first_limit] || !v[first_limit + 1]))
        return std::nullopt;
    bridge::TrvClimate state{*v[0], uint16_t(*v[3]),
                             v[first_limit].value_or(bridge::TrvClimate::absolute_min),
                             v[first_limit + 1].value_or(bridge::TrvClimate::absolute_max)};
    if (state.minimum >= state.maximum)
        return std::nullopt;
    return state;
}
void verify_setpoint() {
    verifying_setpoint = true;
    reading = successes = 0;
    portENTER_CRITICAL(&snapshot_lock);
    snapshot.values = {};
    snapshot.status.fill(-1);
    portEXIT_CRITICAL(&snapshot_lock);
    phase(Phase::reading);
    next_read();
}
int setpoint_written(uint16_t conn, const ble_gatt_error *error, ble_gatt_attr *, void *) {
    if (!active.load() || stopping || conn != connection || operation != Operation::matter_setpoint)
        return 0;
    if (error->status || !secure_peer()) {
        disconnect(error->status ? error->status : BLE_HS_EAUTHEN);
        return 0;
    }
    portENTER_CRITICAL(&snapshot_lock);
    snapshot.acknowledged = true;
    portEXIT_CRITICAL(&snapshot_lock);
    verify_setpoint();
    return 0;
}
void apply_setpoint(const bridge::TrvClimate &live) {
    if (verifying_setpoint) {
        setpoint_observed_after_write = true;
        disconnect(setpoint_request.confirmed(live) ? 0 : BLE_HS_EAGAIN);
        return;
    }
    switch (setpoint_request.take(live, esp_timer_get_time() / 1000)) {
    case bridge::SetpointDecision::reject:
        disconnect(BLE_HS_EINVAL);
        return;
    case bridge::SetpointDecision::verify:
        verify_setpoint();
        return;
    case bridge::SetpointDecision::write:
        break;
    }
    const unsigned deci = unsigned(setpoint_request.target) / 10;
    const uint8_t bytes[] = {uint8_t(deci), uint8_t(deci >> 8)};
    phase(Phase::configuring);
    if (int err =
            ble_gattc_write_flat(connection, handles[0], bytes, sizeof(bytes), setpoint_written, nullptr)) {
        disconnect(err);
        return;
    }
    portENTER_CRITICAL(&snapshot_lock);
    snapshot.submitted = true;
    portEXIT_CRITICAL(&snapshot_lock);
}
bool may_send_room_rpc() {
    return active.load() && !stopping && operation == Operation::room && secure_peer() &&
           room_request_current(selected_slot, room_request);
}
void room_sample_again(ble_npl_event *);
void complete_sample_read(int error, const std::optional<bridge::TrvSensorSample> &sample) {
    if (operation != Operation::room) {
        finish_sensor_read(error, sample);
        return;
    }
    if (error || !may_send_room_rpc() || !sample) {
        disconnect(error ? error : BLE_HS_EAPP);
        return;
    }
    if (!room_ack) {
        if (room_request.deci_c && !room_request.previously_owned &&
            ((room_request.valve_only_trial && sample->external_deci_c) ||
             !mark_room_owned(selected_slot, requested_identity))) {
            disconnect(BLE_HS_EAPP);
            return;
        }
        room_packet = sample->packet_id;
        phase(Phase::configuring);
        int rc = start_room_rpc(connection, room_request.deci_c, may_send_room_rpc, [](int result) {
            if (result || !may_send_room_rpc()) {
                disconnect(result ? result : BLE_HS_EAPP);
                return;
            }
            room_ack = true;
            room_sample_again(nullptr);
        });
        if (rc)
            disconnect(rc);
    } else if (sample->packet_id != room_packet && sample->external_deci_c == room_request.deci_c) {
        portENTER_CRITICAL(&snapshot_lock);
        snapshot.sensor_result = 0;
        snapshot.sensor_sample = sample;
        portEXIT_CRITICAL(&snapshot_lock);
        finish_sensor_read(0, sample);
    } else if (int rc = ble_npl_callout_reset(&room_verify, ble_npl_time_ms_to_ticks32(1200)))
        disconnect(rc);
}
std::array<uint8_t, 64> sample_bytes;
size_t sample_length;
int sample_fragment(uint16_t conn, const ble_gatt_error *error, ble_gatt_attr *attr, void *) {
    if (!active.load() || stopping || conn != connection)
        return BLE_HS_EDONE;
    if (error->status == BLE_HS_EDONE && secure_peer()) {
        auto sample = bridge::decode_trv_sensor_sample(sample_bytes.data(), sample_length);
        complete_sample_read(sample ? 0 : BLE_HS_EBADDATA, sample);
        return 0;
    }
    if (!error->status && secure_peer() && attr && attr->handle == sample_handle && attr->om) {
        const size_t n = OS_MBUF_PKTLEN(attr->om);
        if (attr->offset == sample_length && n <= sample_bytes.size() - sample_length &&
            os_mbuf_copydata(attr->om, 0, n, sample_bytes.data() + sample_length) == 0) {
            sample_length += n;
            return 0;
        }
    }
    complete_sample_read(error->status ? error->status : BLE_HS_EBADDATA, {});
    return BLE_HS_EDONE;
}
int sample_lookup(uint16_t conn, const ble_gatt_error *error, ble_gatt_attr *attr, void *) {
    if (!active.load() || stopping || conn != connection)
        return BLE_HS_EDONE;
    if (!error->status && attr && !sample_handle) {
        sample_handle = attr->handle;
        return 0;
    }
    if (error->status == BLE_HS_EDONE && sample_handle) {
        if (int rc = ble_gattc_read_long(conn, sample_handle, 0, sample_fragment, nullptr))
            complete_sample_read(rc, {});
    } else {
        complete_sample_read(error->status ? error->status : BLE_HS_EBADDATA, {});
    }
    return BLE_HS_EDONE;
}
int read_sample() {
    sample_length = 0;
    if (!secure_peer())
        return BLE_HS_EAUTHEN;
    if (sample_handle)
        return ble_gattc_read_long(connection, sample_handle, 0, sample_fragment, nullptr);
    return ble_gattc_read_by_uuid(connection, 1, UINT16_MAX, &sample_uuid.u, sample_lookup, nullptr);
}
void room_sample_again(ble_npl_event *) {
    if (stopping || !active.load() || operation != Operation::room)
        return;
    int rc = read_sample();
    if (rc)
        disconnect(rc);
}
int calibration_written(uint16_t conn, const ble_gatt_error *error, ble_gatt_attr *, void *) {
    if (active.load() && !stopping && conn == connection && operation == Operation::calibrate) {
        portENTER_CRITICAL(&snapshot_lock);
        snapshot.acknowledged = !error->status;
        portEXIT_CRITICAL(&snapshot_lock);
        disconnect(error->status);
    }
    return 0;
}
void reads_complete() {
    if (operation == Operation::probe) {
        disconnect(successes ? 0 : BLE_HS_ENOENT);
        return;
    }
    const bool poll = operation == Operation::position;
    if (writes_position(operation))
        position_stage = PositionStage::security;
    if (!secure_peer() ||
        ((poll || writes_position(operation) || operation == Operation::matter_setpoint ||
          operation == Operation::room || maintenance(operation) || operation == Operation::update) &&
         bindings.slots[selected_slot].state != bridge::EnrollmentState::verified)) {
        disconnect(BLE_HS_EAUTHEN);
        return;
    }
    if (writes_position(operation)) {
        if (const auto missing = position_request.missing_read(snapshot.values)) {
            if (position_request.retry_incomplete_read(position_retried, esp_timer_get_time() / 1000)) {
                position_retried = true;
                reading = successes = 0;
                portENTER_CRITICAL(&snapshot_lock);
                snapshot.values = {};
                snapshot.status.fill(-1);
                snapshot.preflight_position.reset();
                portEXIT_CRITICAL(&snapshot_lock);
                next_read();
                return;
            }
            const auto i = size_t(*missing);
            position_stage = PositionStage(size_t(PositionStage::target) + i);
            disconnect(snapshot.status[i] > 0 ? snapshot.status[i] : BLE_HS_EBADDATA);
            return;
        }
    } else if (!snapshot.values[position_field] || (!poll && successes < first_limit)) {
        disconnect(BLE_HS_EBADDATA);
        return;
    }
    // A reservation becomes verified only after encrypted, bonded access and
    // every allowlisted read (including the protected error characteristic).
    if (!guided(operation) && bindings.slots[selected_slot].state == bridge::EnrollmentState::pending) {
        bindings.slots[selected_slot].state = bridge::EnrollmentState::verified;
        if (save_trv_bindings(bindings) != ESP_OK) {
            disconnect(BLE_HS_ESTORE_FAIL);
            return;
        }
    }
    if (!guided(operation)) {
        observe_trv_position(selected_slot, bindings.slots[selected_slot].identity,
                             uint8_t(*snapshot.values[position_field]), position_observed_ms);
        observe_trv_health(selected_slot, bindings.slots[selected_slot].identity,
                           {uint64_t(esp_timer_get_time() / 1000),
                            snapshot.values[size_t(bridge::TrvReadField::calibration)],
                            snapshot.values[size_t(bridge::TrvReadField::errors)],
                            snapshot.values[size_t(bridge::TrvReadField::minimum_opening)],
                            snapshot.values[size_t(bridge::TrvReadField::boost_active)],
                            snapshot.values[size_t(bridge::TrvReadField::override_active)]},
                           poll);
    }
    if (operation == Operation::update) {
        const auto errors = snapshot.values[size_t(bridge::TrvReadField::errors)];
        if (!errors || *errors || bindings.slots[selected_slot].identity != requested_identity) {
            disconnect(BLE_HS_EINVAL);
            return;
        }
        auto checked = [](int rc) {
            if (rc)
                disconnect(rc);
            else
                trv_update::start_normal(connection, secure_peer, disconnect);
        };
        if (int rc = start_update_info_rpc(connection, secure_peer, checked))
            disconnect(rc);
        return;
    }
    if (maintenance(operation)) {
        const auto now = uint64_t(esp_timer_get_time() / 1000);
        if (now >= maintenance_deadline) {
            disconnect(BLE_HS_ETIMEOUT);
            return;
        }
        if (operation == Operation::calibrate) {
            // Calibration is needed when bit 0 is set. Other faults require attention first.
            if (!snapshot.values[4] || (*snapshot.values[4] & ~1)) {
                disconnect(BLE_HS_EINVAL);
                return;
            }
            const uint8_t trigger = 1;
            phase(Phase::configuring);
            const int rc =
                ble_gattc_write_flat(connection, handles[2], &trigger, 1, calibration_written, nullptr);
            if (rc)
                disconnect(rc);
            else {
                portENTER_CRITICAL(&snapshot_lock);
                snapshot.submitted = true;
                portEXIT_CRITICAL(&snapshot_lock);
                begin_calibration_observation(selected_slot, requested_identity, now);
            }
            return;
        }
        if (!climate_readback() ||
            (operation == Operation::mode_heat && (snapshot.values[2] != 1 || snapshot.values[4] != 0))) {
            disconnect(BLE_HS_EINVAL);
            return;
        }
    }
    if (operation == Operation::room) {
        if (!may_send_room_rpc() || (room_request.valve_only_trial && (snapshot.values[3].value_or(1) & 1))) {
            disconnect(BLE_HS_EAPP);
            return;
        }
        room_ack = false;
        room_packet.reset();
        room_sample_again(nullptr);
        return;
    }
    if (poll || operation == Operation::matter_setpoint) {
        auto climate = climate_readback();
        observe_trv_climate(selected_slot, bindings.slots[selected_slot].identity, climate);
        if (operation == Operation::matter_setpoint) {
            if (!climate || snapshot.values[2] != 1 || snapshot.values[4] != 0)
                disconnect(BLE_HS_EINVAL);
            else
                apply_setpoint(*climate);
            return;
        }
    }
    if (writes_position(operation)) {
        preflight_verified = true;
        apply_position_request();
        return;
    }
    if (poll || operation == Operation::reconnect) {
        const int err = read_sample();
        if (err)
            finish_sensor_read(err);
        return;
    }
    if (operation != Operation::valve_only && !guided(operation) && !changes_mode(operation)) {
        disconnect(0);
        return;
    }
    int functions;
    portENTER_CRITICAL(&snapshot_lock);
    functions = *snapshot.values[3];
    portEXIT_CRITICAL(&snapshot_lock);
    expected_functions = (operation == Operation::button_heat || operation == Operation::mode_heat)
                             ? uint16_t(functions | 1)
                             : bridge::valve_only_functions(uint16_t(functions));
    if (expected_functions == functions) {
        complete_mode(0); // already configured; no write
        return;
    }
    phase(Phase::configuring);
    const uint8_t bytes[] = {uint8_t(expected_functions), uint8_t(expected_functions >> 8)};
    // This operation changes only the explicitly requested regulator bit.
    int err = ble_gattc_write_flat(connection, handles[3], bytes, sizeof(bytes), functions_written, nullptr);
    if (!err && changes_mode(operation)) {
        portENTER_CRITICAL(&snapshot_lock);
        snapshot.submitted = true;
        portEXIT_CRITICAL(&snapshot_lock);
    }
    if (err)
        disconnect(err);
}
int read_value(uint16_t conn, const ble_gatt_error *error, ble_gatt_attr *attribute, void *) {
    if (!active.load() || stopping || conn != connection || reading >= field_count)
        return 0;
    std::optional<int> decoded;
    int status = error->status;
    if (!status && attribute && attribute->om) {
        uint8_t bytes[4];
        auto size = OS_MBUF_PKTLEN(attribute->om);
        if (size <= sizeof(bytes) && os_mbuf_copydata(attribute->om, 0, size, bytes) == 0)
            decoded = bridge::decode_trv_readback(bridge::TrvReadField(reading), bytes, size);
        if (!decoded)
            status = BLE_HS_EBADDATA;
    } else if (!status) {
        status = BLE_HS_EBADDATA;
    }
    portENTER_CRITICAL(&snapshot_lock);
    snapshot.values[reading] = decoded;
    snapshot.status[reading] = status;
    if (writes_position(operation) && reading == position_field)
        snapshot.preflight_position = decoded;
    portEXIT_CRITICAL(&snapshot_lock);
    if (decoded) {
        if (reading < first_limit)
            ++successes;
        if (reading == position_field)
            position_observed_ms = esp_timer_get_time() / 1000;
    }
    ++reading;
    next_read();
    return 0;
}
void next_read() {
    if (!active.load() || stopping)
        return;
    while (reading < field_count) {
        const bool external = reading == size_t(bridge::TrvReadField::external_raw_u16);
        const bool diagnostic = reading >= size_t(bridge::TrvReadField::minimum_opening);
        const bool wanted =
            writes_position(operation) ? position_request.requires_read(bridge::TrvReadField(reading))
            : external
                ? (operation == Operation::reconnect &&
                   bindings.slots[selected_slot].state == bridge::EnrollmentState::verified && secure_peer())
            : diagnostic ? operation == Operation::position
                         : (reading < first_limit || operation == Operation::position ||
                            operation == Operation::matter_setpoint || changes_mode(operation));
        if (!wanted) {
            ++reading;
            continue;
        }
        if (writes_position(operation))
            position_stage = PositionStage(size_t(PositionStage::target) + reading);
        int err = handles[reading] ? ble_gattc_read(connection, handles[reading], read_value, nullptr)
                                   : BLE_HS_ENOENT;
        if (err == 0)
            return;
        portENTER_CRITICAL(&snapshot_lock);
        snapshot.status[reading] = err;
        portEXIT_CRITICAL(&snapshot_lock);
        ++reading;
    }
    reads_complete();
}
int characteristic(uint16_t conn, const ble_gatt_error *error, const ble_gatt_chr *chr, void *) {
    if (!active.load() || stopping || conn != connection)
        return 0;
    if (!error->status && chr) {
        if (ble_uuid_cmp(&chr->uuid.u, &sample_uuid.u) == 0)
            sample_handle = chr->val_handle;
        for (size_t i = 0; i < field_count; ++i)
            if (ble_uuid_cmp(&chr->uuid.u, &characteristic_uuids[i].u) == 0)
                handles[i] = chr->val_handle;
    } else if (error->status == BLE_HS_EDONE) {
        phase(Phase::reading);
        reading = 0;
        next_read();
    } else {
        disconnect(error->status);
    }
    return 0;
}
int service(uint16_t conn, const ble_gatt_error *error, const ble_gatt_svc *svc, void *) {
    if (!active.load() || stopping || conn != connection)
        return 0;
    if (!error->status && svc) {
        service_start = svc->start_handle;
        service_end = svc->end_handle;
    } else if (error->status == BLE_HS_EDONE) {
        int err = service_start ? ble_gattc_disc_all_chrs(connection, service_start, service_end,
                                                          characteristic, nullptr)
                                : BLE_HS_ENOENT;
        if (err)
            disconnect(err);
    } else {
        disconnect(error->status);
    }
    return 0;
}
void discover_services() {
    if (writes_position(operation))
        position_stage = PositionStage::discovery;
    phase(Phase::services);
    if (int err = ble_gattc_disc_svc_by_uuid(connection, &service_uuid.u, service, nullptr))
        disconnect(err);
}
int gap_event(ble_gap_event *event, void *) {
    if (!active.load())
        return 0;
    switch (event->type) {
    case BLE_GAP_EVENT_CONNECT:
        if (event->connect.status) {
            finish(final_result ? final_result : event->connect.status);
            break;
        }
        connection = event->connect.conn_handle;
        if (stopping) {
            if (ble_gap_terminate(connection, BLE_ERR_REM_USER_CONN_TERM) == BLE_HS_ENOTCONN)
                finish(final_result);
            break;
        }
        if (operation == Operation::probe) {
            discover_services();
        } else {
            phase(Phase::security);
            if (writes_position(operation))
                position_stage = PositionStage::security;
            // Reconnect requires a pre-existing LTK. No automatic re-pairing,
            // bond deletion or fallback to plaintext on a missing/stale key.
            ble_gap_conn_desc desc{};
            if (ble_gap_conn_find(connection, &desc) || desc.our_id_addr.type != BLE_ADDR_PUBLIC ||
                desc.peer_id_addr.type != peer.type || std::memcmp(desc.peer_id_addr.val, peer.val, 6)) {
                disconnect(BLE_HS_EINVAL);
                break;
            }
            if (!pairs_peer(operation) && !peer_has_key(peer)) {
                disconnect(BLE_HS_EAUTHEN);
                break;
            }
            if (int err = ble_gap_security_initiate(connection))
                disconnect(err);
        }
        break;
    case BLE_GAP_EVENT_ENC_CHANGE:
        if (stopping || operation == Operation::probe || secured)
            break;
        if (event->enc_change.status || !secure_peer()) {
            disconnect(event->enc_change.status ? event->enc_change.status : BLE_HS_EAUTHEN);
        } else {
            secured = true;
            discover_services();
        }
        break;
    case BLE_GAP_EVENT_DISCONNECT:
        if (operation == Operation::update && !stopping) {
            connection = BLE_HS_CONN_HANDLE_NONE;
            ble_npl_callout_stop(&timeout);
            if (trv_update::handover_disconnected(finish))
                break;
        }
        finish(stopping ? final_result : BLE_HS_ENOTCONN);
        break;
    case BLE_GAP_EVENT_PASSKEY_ACTION:
        disconnect(BLE_HS_EAUTHEN); // PIN-protected enrollment is not implemented; never guess or downgrade
        break;
    case BLE_GAP_EVENT_REPEAT_PAIRING:
        return BLE_GAP_REPEAT_PAIRING_IGNORE; // never delete an existing bond
    default:
        break;
    }
    return 0;
}
void timed_out(ble_npl_event *) { disconnect(BLE_HS_ETIMEOUT); }

bool existing_connection() {
    // Use public APIs only. HCI handles 0x0f00..0x0fff are reserved. This bounded
    // check runs once per explicit probe, never per advertisement or report.
    for (uint16_t handle = 0; handle < 0x0f00; ++handle)
        if (ble_gap_conn_find(handle, nullptr) == 0)
            return true;
    return false;
}
void start_probe(ble_npl_event *) {
    started_ms = esp_timer_get_time() / 1000;
    position_stage = PositionStage::link;
    position_retried = preflight_verified = verifying_position = false;
    const char *busy = nullptr;
    if (ble_diagnostic_scan_active() || ble_gap_disc_active())
        busy = "scanning";
    else if (ble_gap_adv_active())
        busy = "advertising";
    else if (ble_gap_conn_active() || existing_connection())
        busy = "link_busy";
    if (busy) {
        poll_step(busy);
        finish(BLE_HS_EBUSY);
        return;
    }
    poll_step("binding");
    // Matter generates a random static commissioning address on boot. This SDK
    // prefers that address in infer_auto(), which invalidates downstream bonds
    // on reboot. Select the controller's public identity only for bonded GATT.
    uint8_t own_type = BLE_OWN_ADDR_PUBLIC;
    int err = operation == Operation::probe ? ble_hs_id_infer_auto(0, &own_type)
                                            : ble_hs_id_copy_addr(BLE_ADDR_PUBLIC, nullptr, nullptr);
    if (err) {
        finish(err);
        return;
    }
    verifying_setpoint = setpoint_observed_after_write = false;
    handles = {};
    sample_handle = 0;
    service_start = service_end = 0;
    successes = 0;
    position_observed_ms = 0;
    final_result = 0;
    stopping = false;
    secured = false;
    if (operation != Operation::probe) {
        if (load_trv_bindings(bindings) != ESP_OK) {
            finish(BLE_HS_ESTORE_FAIL);
            return;
        }
        auto &binding = bindings.slots[selected_slot];
        if (binding.state == bridge::EnrollmentState::removing) {
            finish(BLE_HS_ENOENT);
            return;
        }
        if ((operation == Operation::matter_position || operation == Operation::matter_setpoint ||
             operation == Operation::position ||
             (operation == Operation::room || maintenance(operation) || operation == Operation::update)) &&
            binding.identity != requested_identity) {
            finish(BLE_HS_ENOENT);
            return;
        }
        if (pairs_peer(operation)) {
            const bool pending = binding.state == bridge::EnrollmentState::pending;
            if ((guided(operation) || operation == Operation::enroll) &&
                (binding.state == bridge::EnrollmentState::verified ||
                 (pending &&
                  (binding.address_type != peer.type || std::memcmp(binding.address.data(), peer.val, 6))))) {
                finish(BLE_HS_EALREADY);
                return;
            }
            int count = 0, our_count = 0;
            if (ble_store_util_count(BLE_STORE_OBJ_TYPE_PEER_SEC, &count) ||
                ble_store_util_count(BLE_STORE_OBJ_TYPE_OUR_SEC, &our_count) ||
                (!peer_has_key(peer) &&
                 (count >= CONFIG_BT_NIMBLE_MAX_BONDS || our_count >= CONFIG_BT_NIMBLE_MAX_BONDS))) {
                finish(BLE_HS_ESTORE_CAP); // no least-used bond eviction
                return;
            }
            if (operation == Operation::repair) {
                std::array<uint8_t, 6> selected;
                std::copy(peer.val, peer.val + selected.size(), selected.begin());
                if (!bindings.begin_repair(selected_slot, peer.type, selected)) {
                    finish(BLE_HS_EINVAL);
                    return;
                }
                // Commit before clearing this peer's local keys. Power loss
                // leaves the same identity reserved for a deliberate retry.
                if (save_trv_bindings(bindings) != ESP_OK) {
                    finish(BLE_HS_ESTORE_FAIL);
                    return;
                }
                invalidate_trv_position(selected_slot);
                int rc = ble_gap_unpair(&peer);
                if (rc && rc != BLE_HS_ENOENT) {
                    finish(rc);
                    return;
                }
            } else if (!pending) {
                bridge::TrvBinding reservation;
                reservation.state = bridge::EnrollmentState::pending;
                reservation.address_type = peer.type;
                std::copy(peer.val, peer.val + 6, reservation.address.begin());
                esp_fill_random(reservation.identity.data(), reservation.identity.size());
                if (!bindings.reserve(selected_slot, reservation) || save_trv_bindings(bindings) != ESP_OK) {
                    finish(BLE_HS_ESTORE_FAIL);
                    return;
                }
            }
        } else {
            if (binding.state == bridge::EnrollmentState::empty ||
                ((operation == Operation::valve_only || operation == Operation::position ||
                  writes_position(operation) || operation == Operation::matter_setpoint ||
                  (operation == Operation::room || maintenance(operation) ||
                   operation == Operation::update)) &&
                 binding.state != bridge::EnrollmentState::verified)) {
                finish(BLE_HS_ENOENT);
                return;
            }
            peer.type = binding.address_type;
            std::copy(binding.address.begin(), binding.address.end(), peer.val);
            if (!peer_has_key(peer)) {
                poll_step("local_key");
                finish(BLE_HS_EAUTHEN);
                return;
            }
        }
    }
    // Matter owns this single host and its callbacks. Change only the bonding
    // request bit, on the host task, with no other BLE link or advertisement.
    // Only enrollment or explicit repair requests a new bond. The probe never requests
    // bonding, and reconnect/configuration require existing keys.
    saved_bonding = ble_hs_cfg.sm_bonding;
    ble_hs_cfg.sm_bonding = operation == Operation::probe ? 0 : 1;
    bonding_overridden = true;
    phase(Phase::connecting);
    if (ble_npl_callout_reset(
            &timeout,
            ble_npl_time_ms_to_ticks32(
                operation == Operation::probe
                    ? 20000
                    : ((writes_position(operation) || operation == Operation::room) ? 45000 : 30000))) !=
        BLE_NPL_OK) {
        finish(BLE_HS_ENOMEM);
        return;
    }
    err = ble_gap_connect(own_type, &peer, 10000, nullptr, gap_event, nullptr);
    if (err)
        finish(err);
}
void print_snapshot(const Snapshot &value) {
    std::printf("TRV probe state=%s result=%d elapsed_ms=%llu host_bonding=%u\n", phases[size_t(value.phase)],
                value.result, static_cast<unsigned long long>(value.elapsed_ms),
                unsigned(ble_hs_cfg.sm_bonding));
    std::printf("TRV operation=%s slot=%d encrypted=%u bonded=%u authenticated=%u\n",
                operations[size_t(value.operation)], value.slot, unsigned(value.encrypted),
                unsigned(value.bonded), unsigned(value.authenticated));
    if (value.sensor_result) {
        std::printf("TRV sensor_read result=%d", *value.sensor_result);
        if (const auto &sample = value.sensor_sample) {
            std::printf(" packet_id=%u bthome_external_deci_c=", unsigned(sample->packet_id));
            if (sample->external_deci_c)
                std::printf("%d\n", int(*sample->external_deci_c));
            else
                std::printf("absent\n");
        } else {
            std::printf(" bthome_external_deci_c=unknown\n");
        }
    }
    if (value.firmware_result)
        std::printf("TRV firmware_read result=%d\n", *value.firmware_result);
    if (writes_position(value.operation))
        std::printf("TRV position submitted=%u acknowledged=%u first=%d later=%d expected=%d target=%d "
                    "preflight=%d\n",
                    unsigned(value.submitted), unsigned(value.acknowledged),
                    value.first_position.value_or(-1), value.later_position.value_or(-1), value.expected,
                    value.target, value.preflight_position.value_or(-1));
    if (value.operation == Operation::matter_setpoint)
        std::printf("TRV setpoint expected=%d requested=%d submitted=%u acknowledged=%u\n", value.expected,
                    value.target, unsigned(value.submitted), unsigned(value.acknowledged));
    for (size_t i = 0; i < field_count; ++i) {
        std::printf("TRV read field=%s status=%d", names[i], value.status[i]);
        if (value.values[i])
            std::printf(" value=%d", *value.values[i]);
        std::printf("\n");
    }
}
void print_status(bool position_only = false) {
    Snapshot value;
    portENTER_CRITICAL(&snapshot_lock);
    if (!position_only || writes_position(snapshot.operation))
        value = snapshot;
    else if (position_history[0])
        value = *position_history[0];
    portEXIT_CRITICAL(&snapshot_lock);
    if (position_only && !writes_position(value.operation)) {
        std::printf("No position request since reboot\n");
        return;
    }
    print_snapshot(value);
}
void print_position_history() {
    portENTER_CRITICAL(&snapshot_lock);
    const auto retained = position_history;
    portEXIT_CRITICAL(&snapshot_lock);
    if (!retained[0])
        std::printf("No completed position requests since reboot\n");
    for (const auto &entry : retained)
        if (entry)
            print_snapshot(*entry);
}
bool parse_peer_address(const char *text, std::array<uint8_t, 6> &address) {
    if (std::strlen(text) != 17)
        return false;
    for (size_t i = 0; i < 6; ++i) {
        if (i < 5 && text[i * 3 + 2] != ':')
            return false;
        unsigned octet = 0;
        for (size_t digit = 0; digit < 2; ++digit) {
            char c = text[i * 3 + digit];
            int nibble = c >= '0' && c <= '9'   ? c - '0'
                         : c >= 'a' && c <= 'f' ? c - 'a' + 10
                         : c >= 'A' && c <= 'F' ? c - 'A' + 10
                                                : -1;
            if (nibble < 0)
                return false;
            octet = (octet << 4) | unsigned(nibble);
        }
        address[5 - i] = uint8_t(octet);
    }
    return true;
}
bool selected_address(const char *text, ble_addr_t &selected, bool pairing_required) {
    // Enrollment can use the anonymous discovery token. No vendor gateway/app,
    // known MAC, or address dump is needed for a factory-new valve.
    const char *separator = std::strchr(text, ':');
    if (pairing_required && separator && separator == std::strrchr(text, ':')) {
        char *end;
        errno = 0;
        if (text[0] < '0' || text[0] > '9' || separator[1] < '0' || separator[1] > '9')
            return false;
        auto session = std::strtoul(text, &end, 10);
        if (errno || end != separator || session > std::numeric_limits<unsigned>::max())
            return false;
        auto index = std::strtoul(separator + 1, &end, 10);
        if (errno || *end || index > std::numeric_limits<unsigned>::max() ||
            !find_discovered_trv_candidate(unsigned(session), unsigned(index), selected)) {
            std::printf("Candidate must belong to the latest discovery and be in pairing mode with PIN "
                        "protection off\n");
            return false;
        }
        return selected.type == BLE_ADDR_PUBLIC ||
               (selected.type == BLE_ADDR_RANDOM && (selected.val[5] & 0xc0) == 0xc0);
    }
    std::array<uint8_t, 6> address;
    if (!parse_peer_address(text, address))
        return false;
    if (!find_discovered_trv(address.data(), selected, pairing_required)) {
        std::printf("Target must be an unambiguous recently discovered TRV");
        if (pairing_required)
            std::printf(" in pairing mode with PIN protection off");
        std::printf("\n");
        return false;
    }
    return selected.type == BLE_ADDR_PUBLIC ||
           (selected.type == BLE_ADDR_RANDOM && (selected.val[5] & 0xc0) == 0xc0);
}
CommandAdmission queue_operation(Operation selected_operation, size_t slot, const ble_addr_t &target,
                                 bridge::TrvPositionWrite request = {},
                                 const bridge::EnrollmentId &identity = {},
                                 bridge::TrvSetpointWrite setpoint = {}, RoomRequest room = {},
                                 const trv_staging::Package &package = {},
                                 const bridge::TrvFirmware &installed = {}) {
    if (waiting_for_calibration(slot) && selected_operation != Operation::probe)
        return CommandAdmission::ble_busy;
    if (ble_diagnostic_scan_active())
        return CommandAdmission::ble_scan;
    if (!ble_hs_synced())
        return CommandAdmission::ble_unsynced;
    bool expected = false;
    if (!active.compare_exchange_strong(expected, true))
        return CommandAdmission::ble_busy;
    if (selected_operation == Operation::update &&
        !trv_update::preparing(slot, identity, package, installed)) {
        active.store(false);
        return CommandAdmission::invalid;
    }
    maintenance_deadline = uint64_t(esp_timer_get_time() / 1000) + 15000;
    peer = target;
    operation = selected_operation;
    selected_slot = slot;
    position_request = request;
    setpoint_request = setpoint;
    room_request = room;
    requested_identity = identity;
    portENTER_CRITICAL(&snapshot_lock);
    snapshot = {};
    snapshot.status.fill(-1);
    snapshot.phase = Phase::queued;
    if (selected_operation == Operation::position)
        polls[slot] = {identity, {"queued", -1, uint64_t(esp_timer_get_time() / 1000)}};
    snapshot.operation = selected_operation;
    snapshot.expected =
        selected_operation == Operation::matter_setpoint ? setpoint.expected : request.expected;
    snapshot.target = selected_operation == Operation::matter_setpoint ? setpoint.target : request.target;
    snapshot.slot = selected_operation == Operation::probe ? -1 : int(slot);
    portEXIT_CRITICAL(&snapshot_lock);
    if (selected_operation == Operation::calibrate)
        calibration_queued(slot, identity);
    ble_npl_eventq_put(nimble_port_get_dflt_eventq(), &start_event);
    if (selected_operation != Operation::position)
        std::printf("TRV operation=%s queued\n", operations[size_t(selected_operation)]);
    return CommandAdmission::accepted;
}
int probe_command(int argc, char **argv) {
    if (argc != 2)
        return 1;
    if (std::strcmp(argv[1], "status") == 0) {
        print_status();
        return 0;
    }
    // The address argument and all console history/captures are private.
    ble_addr_t target;
    return !selected_address(argv[1], target, false) ||
           queue_operation(Operation::probe, 0, target) != CommandAdmission::accepted;
}
void enrollment_status() {
    print_status();
    bridge::Enrollment table;
    auto err = load_trv_bindings(table);
    if (err != ESP_OK) {
        std::printf("TRV bindings storage_error=%d; no automatic erase\n", int(err));
        return;
    }
    const char *states[] = {"empty", "pending", "verified", "removing"};
    for (size_t i = 0; i < table.capacity; ++i)
        std::printf("TRV enrollment slot=%u state=%s\n", unsigned(i), states[size_t(table.slots[i].state)]);
}
esp_err_t forget_slot(size_t slot, const std::optional<std::array<uint8_t, 6>> &expected_peer) {
    bridge::Enrollment table;
    if (auto rc = load_trv_bindings(table); rc != ESP_OK)
        return rc;
    if (slot < table.slots.size() && !room_may_forget(slot, table.slots[slot].identity)) {
        std::printf("Restore the internal room sensor before removing this enrollment\n");
        return ESP_ERR_INVALID_STATE;
    }
    if (!table.begin_removal(slot, expected_peer))
        return ESP_ERR_NOT_FOUND;
    if (auto rc = save_trv_bindings(table); rc != ESP_OK)
        return rc;
    // A power cut from this point leaves a reserved, non-controllable slot.
    // Every cleanup step can be repeated for that exact binding.
    invalidate_trv_position(slot);
    const auto &binding = table.slots[slot];
    ble_addr_t address{};
    address.type = binding.address_type;
    std::copy(binding.address.begin(), binding.address.end(), address.val);
    const int rc = ble_gap_unpair(&address);
    if (rc && rc != BLE_HS_ENOENT) {
        std::printf("TRV forget bond_error=%d\n", rc);
        return ESP_FAIL;
    }
    if (peer_has_key(address))
        return ESP_ERR_INVALID_STATE;
    if (auto err = remove_trv_endpoint(slot, binding.identity); err != ESP_OK)
        return err;
    if (!table.finish_removal(slot))
        return ESP_ERR_INVALID_STATE;
    if (auto err = save_trv_bindings(table); err != ESP_OK)
        return err;
    portENTER_CRITICAL(&snapshot_lock);
    if (last_setpoint && last_setpoint->slot == int(slot))
        last_setpoint.reset();
    if (snapshot.slot == int(slot))
        snapshot = {};
    for (auto &entry : position_history)
        if (entry && entry->slot == int(slot))
            entry.reset();
    if (!position_history[0])
        position_history[0].swap(position_history[1]);
    portEXIT_CRITICAL(&snapshot_lock);
    return ESP_OK;
}
int forget_command(int argc, char **argv) {
    if ((argc != 2 && argc != 3) || std::strlen(argv[1]) != 1 || argv[1][0] < '0' ||
        argv[1][0] >= '0' + int(bridge::Enrollment::capacity))
        return 1;
    const size_t slot = size_t(argv[1][0] - '0');
    std::optional<std::array<uint8_t, 6>> expected_peer;
    if (argc == 3 && !parse_peer_address(argv[2], expected_peer.emplace()))
        return 1;
    bool idle = false;
    if (!ble_hs_synced() || !active.compare_exchange_strong(idle, true)) {
        std::printf("TRV forget busy\n");
        return 1;
    }
    const auto result = forget_slot(slot, expected_peer);
    active.store(false);
    std::printf("TRV forget slot=%u result=%s\n", unsigned(slot), esp_err_to_name(result));
    return result == ESP_OK ? 0 : 1;
}
int set_position_command(int argc, char **argv) {
    if (argc == 2 && std::strcmp(argv[1], "history") == 0) {
        print_position_history();
        return 0;
    }
    if (argc == 2 && std::strcmp(argv[1], "status") == 0) {
        print_status(true);
        return 0;
    }
    if (argc != 4 || std::strlen(argv[1]) != 1 || argv[1][0] < '0' ||
        argv[1][0] >= '0' + int(bridge::Enrollment::capacity))
        return 1;
    int levels[2]{};
    for (size_t i = 0; i < 2; ++i) {
        const char *p = argv[i + 2];
        if (!*p)
            return 1;
        for (; *p; ++p) {
            if (*p < '0' || *p > '9')
                return 1;
            levels[i] = levels[i] * 10 + *p - '0';
            if (levels[i] > 100)
                return 1;
        }
    }
    return queue_operation(Operation::set_position, size_t(argv[1][0] - '0'), {},
                           {levels[0], levels[1], uint64_t(esp_timer_get_time() / 1000) + 15000}) !=
           CommandAdmission::accepted;
}
int enrollment_command(int argc, char **argv) {
    if (argc == 2 && std::strcmp(argv[1], "status") == 0) {
        enrollment_status();
        return 0;
    }
    Operation op = std::strcmp(argv[0], "trv_enroll") == 0       ? Operation::enroll
                   : std::strcmp(argv[0], "trv_repair") == 0     ? Operation::repair
                   : std::strcmp(argv[0], "trv_valve_only") == 0 ? Operation::valve_only
                                                                 : Operation::reconnect;
    if (argc != (pairs_peer(op) ? 3 : 2) || std::strlen(argv[1]) != 1 || argv[1][0] < '0' ||
        argv[1][0] >= '0' + int(bridge::Enrollment::capacity))
        return 1;
    size_t slot = size_t(argv[1][0] - '0');
    ble_addr_t target{};
    if (pairs_peer(op) && !selected_address(argv[2], target, true))
        return 1;
    return queue_operation(op, slot, target) != CommandAdmission::accepted;
}
} // namespace

bool enroll_pairing_peer(const ble_addr_t &target, bool regulated) {
    bridge::Enrollment table;
    if (load_trv_bindings(table) != ESP_OK)
        return false;
    std::array<uint8_t, 6> address;
    std::copy_n(target.val, address.size(), address.begin());
    auto slot = table.pairing_slot(target.type, address);
    return slot && queue_operation(regulated ? Operation::button_heat : Operation::button_valve, *slot,
                                   target) == CommandAdmission::accepted;
}
bool queue_trv_maintenance(size_t slot, const bridge::EnrollmentId &id, TrvMaintenance command) {
    auto op = command == TrvMaintenance::calibrate   ? Operation::calibrate
              : command == TrvMaintenance::regulated ? Operation::mode_heat
                                                     : Operation::mode_valve;
    return slot < bridge::Enrollment::capacity &&
           queue_operation(op, slot, {}, {}, id) == CommandAdmission::accepted;
}
bool queue_trv_firmware_update(size_t slot, const bridge::EnrollmentId &id,
                               const trv_staging::Package &package, const bridge::TrvFirmware &installed) {
    return slot < bridge::Enrollment::capacity &&
           queue_operation(Operation::update, slot, {}, {}, id, {}, {}, package, installed) ==
               CommandAdmission::accepted;
}
TrvPollTrace trv_poll_trace(size_t slot, const bridge::EnrollmentId &id) {
    portENTER_CRITICAL(&snapshot_lock);
    auto value = slot < polls.size() && polls[slot].id == id ? polls[slot].trace : TrvPollTrace{};
    portEXIT_CRITICAL(&snapshot_lock);
    return value;
}
bool queue_position_read(size_t slot, const bridge::EnrollmentId &id) {
    if (slot >= polls.size())
        return false;
    auto admission = queue_operation(Operation::position, slot, {}, {}, id);
    if (admission == CommandAdmission::accepted)
        return true;
    portENTER_CRITICAL(&snapshot_lock);
    auto &record = polls[slot];
    // Preserve the phase and age of a read that is still in flight for this TRV.
    if (!(record.id == id && record.trace.observed_ms && record.trace.result == -1))
        record = {id, {admission_names[size_t(admission)], -2, uint64_t(esp_timer_get_time() / 1000)}};
    portEXIT_CRITICAL(&snapshot_lock);
    return false;
}

CommandAdmission queue_matter_position(size_t slot, const bridge::EnrollmentId &id, uint8_t expected,
                                       uint8_t target) {
    if (slot >= bridge::Enrollment::capacity || expected > 100 || target > 100)
        return CommandAdmission::invalid;
    return queue_operation(Operation::matter_position, slot, {},
                           {expected, target, uint64_t(esp_timer_get_time() / 1000) + 15000,
                            bridge::PositionPrecondition::match_expected_or_target},
                           id);
}

bool queue_matter_setpoint(size_t slot, const bridge::EnrollmentId &id, const bridge::TrvClimate &observed,
                           int target) {
    return slot < bridge::Enrollment::capacity && observed.accepts(target) &&
           queue_operation(Operation::matter_setpoint, slot, {}, {}, id,
                           {observed.target, target, observed.functions,
                            uint64_t(esp_timer_get_time() / 1000) + 15000}) == CommandAdmission::accepted;
}

bool queue_room_rpc(size_t slot, const bridge::EnrollmentId &id, const RoomRequest &request) {
    return slot < bridge::Enrollment::capacity &&
           queue_operation(Operation::room, slot, {}, {}, id, {}, request) == CommandAdmission::accepted;
}
bool trv_gatt_probe_active() { return active.load(); }
void register_trv_gatt_probe() {
    init_room_rpc();
    register_room_console();
    ESP_ERROR_CHECK(
        ble_npl_callout_init(&room_verify, nimble_port_get_dflt_eventq(), room_sample_again, nullptr));
    ESP_ERROR_CHECK(ble_uuid_from_str(&sample_uuid, "d52246df-98ac-4d21-be1b-70d5f66a5ddb") == 0 ? ESP_OK
                                                                                                 : ESP_FAIL);
    ESP_ERROR_CHECK(ble_uuid_from_str(&service_uuid, "de8a5aac-a99b-c315-0c80-60d4cbb51225") == 0 ? ESP_OK
                                                                                                  : ESP_FAIL);
    for (size_t i = 0; i < field_count; ++i)
        ESP_ERROR_CHECK(ble_uuid_from_str(&characteristic_uuids[i], uuids[i]) == 0 ? ESP_OK : ESP_FAIL);
    ble_npl_event_init(&start_event, start_probe, nullptr);
    ESP_ERROR_CHECK(ble_npl_callout_init(&timeout, nimble_port_get_dflt_eventq(), timed_out, nullptr) == 0
                        ? ESP_OK
                        : ESP_FAIL);
    ESP_ERROR_CHECK(ble_npl_callout_init(&position_followup, nimble_port_get_dflt_eventq(),
                                         read_position_again, nullptr) == 0
                        ? ESP_OK
                        : ESP_FAIL);
    esp_console_cmd_t setpoint{};
    setpoint.command = "trv_setpoint";
    setpoint.help = "Show the last completed Matter setpoint write and protected readback";
    setpoint.func = [](int argc, char **) -> int {
        if (argc != 1)
            return 1;
        portENTER_CRITICAL(&snapshot_lock);
        auto done = last_setpoint;
        portEXIT_CRITICAL(&snapshot_lock);
        if (done)
            print_snapshot(*done);
        else
            std::printf("No completed setpoint write since boot\n");
        return 0;
    };
    ESP_ERROR_CHECK(esp_console_cmd_register(&setpoint));
    esp_console_cmd_t position{};
    position.command = "trv_position";
    position.help =
        "Direct bonded USB test: trv_position SLOT EXPECTED_PERCENT TARGET_PERCENT | status | history";
    position.func = set_position_command;
    ESP_ERROR_CHECK(esp_console_cmd_register(&position));
    esp_console_cmd_t forget{};
    forget.command = "trv_forget";
    forget.help =
        "Remove one bridge enrollment, local bond and Matter endpoint: trv_forget SLOT [PRIVATE_MAC]";
    forget.func = forget_command;
    ESP_ERROR_CHECK(esp_console_cmd_register(&forget));
    esp_console_cmd_t command{};
    command.command = "trv_probe";
    command.help = "Read-only GATT probe: trv_probe PRIVATE_MAC|status; run trv_discover first";
    command.func = probe_command;
    ESP_ERROR_CHECK(esp_console_cmd_register(&command));
    for (const auto *name : {"trv_enroll", "trv_repair", "trv_reconnect", "trv_valve_only"}) {
        esp_console_cmd_t cmd{};
        cmd.command = name;
        cmd.help =
            std::strcmp(name, "trv_enroll") == 0
                ? "USB enrollment: trv_enroll SLOT(0..3) SESSION:INDEX|PRIVATE_MAC, or status; requires "
                  "pairing mode"
            : std::strcmp(name, "trv_repair") == 0 ? "Refresh the same valve's BLE keys: trv_repair SLOT "
                                                     "SESSION:INDEX|PRIVATE_MAC; requires pairing mode"
            : std::strcmp(name, "trv_reconnect") == 0
                ? "Encrypted read using stored bond: trv_reconnect SLOT(0..3)|status"
                : "Explicitly disable only automatic temperature control, with readback: trv_valve_only "
                  "SLOT(0..3)|status";
        cmd.func = enrollment_command;
        ESP_ERROR_CHECK(esp_console_cmd_register(&cmd));
    }
}
