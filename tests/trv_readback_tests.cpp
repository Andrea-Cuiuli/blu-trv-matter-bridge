// SPDX-License-Identifier: Apache-2.0
#include "bridge/position_observation.hpp"
#include "bridge/room_temperature.hpp"
#include "bridge/trv_firmware.hpp"
#include "bridge/trv_position_write.hpp"
#include "bridge/trv_readback.hpp"
#include "bridge/trv_sensor_sample.hpp"
#include "bridge/trv_setpoint.hpp"
#include <cstdlib>
#include <iostream>
#include <vector>

#define CHECK(expr)                                                                                          \
    do {                                                                                                     \
        if (!(expr)) {                                                                                       \
            std::cerr << __LINE__ << ": " #expr "\n";                                                        \
            std::exit(1);                                                                                    \
        }                                                                                                    \
    } while (false)
using namespace bridge;
int main() {
    CHECK(room_deci_c(1824) == 182 && room_deci_c(1825) == 183 && room_deci_c(-5) == -1);
    CHECK(room_deci_c(-27315) == -2731 && room_deci_c(0) == 0 && !room_deci_c(-27316) && !room_deci_c(32768));
    char rpc[144];
    CHECK(format_room_rpc(rpc, sizeof(rpc), 12, std::nullopt) > 0 &&
          std::string(rpc).find("t_C") == std::string::npos);
    CHECK(format_room_rpc(rpc, sizeof(rpc), 12, 0) > 0 &&
          std::string(rpc).find("\"t_C\":0.0") != std::string::npos);
    CHECK(format_room_rpc(rpc, sizeof(rpc), 12, -5) > 0 &&
          std::string(rpc).find("\"t_C\":-0.5") != std::string::npos);
    CHECK(format_room_rpc(rpc, 8, 12, 0) < 0 && format_room_rpc(rpc, sizeof(rpc), 0, {}) < 0);
    CHECK(format_room_rpc(rpc, sizeof(rpc), 12, -3000) < 0);
    RoomReading room{0, 100, true};
    CHECK(room.next(99) == 0 && !room.expired(99));
    room.pending = false;
    CHECK(!room.next(99) && room.expired(100));
    room = {184, 200, true};
    CHECK(room.next(199) == 184 && !room.next(200));
    room = {};
    CHECK(!room.next(0) && !room.expired(0));

    TrvHealth health{100, 1, std::nullopt};
    CHECK(!health.battery_low(100, 10).has_value());
    CHECK(!health.general_valve_fault(100, 10).has_value());
    for (int flags = 0; flags < 256; ++flags) {
        health.errors = flags;
        CHECK(health.battery_low(109, 10) == ((flags & 4) != 0));
        const auto fault = health.general_valve_fault(109, 10);
        if (flags == 0)
            CHECK(fault == false);
        else if ((flags & 15) != 0)
            CHECK(fault == true);
        else
            CHECK(!fault.has_value());
    }
    CHECK(!health.general_valve_fault(99, 10) && !health.general_valve_fault(110, 10));
    health = {100, 0, 0};
    CHECK(health.general_valve_fault(100, 10) == false);
    TrvValveFault alarm;
    using Change = TrvValveFault::Change;
    CHECK(!alarm.current() && alarm.observe(std::nullopt) == Change::none);
    CHECK(alarm.observe(false) == Change::availability && alarm.current() == false);
    CHECK(alarm.observe(true) == Change::fault && alarm.current() == true);
    CHECK(alarm.observe(true) == Change::none);
    CHECK(alarm.observe(std::nullopt) == Change::availability && !alarm.current());
    CHECK(alarm.observe(true) == Change::availability && alarm.current() == true);
    CHECK(alarm.observe(std::nullopt) == Change::availability);
    CHECK(alarm.observe(false) == Change::fault && alarm.current() == false);
    CHECK(alarm.observe(false) == Change::none);
    CHECK(TrvValveFault{}.observe(true) == Change::fault);
    CHECK(!health.battery_low(99, 10).has_value() && !health.battery_low(110, 10).has_value());
    CHECK(current_ble_rssi(-127, 100, 100, 10) == -127);
    CHECK(current_ble_rssi(20, 100, 109, 10) == 20);
    CHECK(current_ble_rssi(0, 100, 109, 10) == 0);
    CHECK(!current_ble_rssi(ble_rssi_unavailable, 100, 100, 10));
    CHECK(!current_ble_rssi(-128, 100, 100, 10) && !current_ble_rssi(21, 100, 100, 10));
    CHECK(!current_ble_rssi(-60, 100, 99, 10) && !current_ble_rssi(-60, 100, 110, 10));
    TrvFirmwareRead fw;
    const uint8_t prefix[] = {'v', '1', '.'}, suffix[] = {'5', '.', '0'};
    CHECK(fw.append(0, prefix, 3));
    CHECK(!fw.append(0, prefix, 3) && !fw.append(4, suffix, 3));
    const uint8_t nul[] = {0};
    CHECK(!fw.append(3, nul, 1));
    CHECK(fw.append(3, suffix, 3) && std::string(fw.value.data()) == "v1.5.0");
    std::array<uint8_t, 59> tail{};
    tail.fill('a');
    CHECK(!fw.append(6, tail.data(), 59));
    CHECK(fw.append(6, tail.data(), 58) && fw.value.back() == 0 && fw.length == 64);
    const TrvClimate manual{2000, 160, 500, 2900};
    const TrvClimate automatic{2000, 161, 500, 2900};
    CHECK(manual.accepts(500) && manual.accepts(2900));
    CHECK(!manual.accepts(490) && !manual.accepts(2910) && !manual.accepts(2055));
    TrvSetpointWrite setpoint{2000, 2050, 160, 100};
    CHECK(setpoint.take(manual, 99) == SetpointDecision::write);
    CHECK(setpoint.take(manual, 99) == SetpointDecision::reject);
    CHECK(!setpoint.confirmed(manual));
    auto changed_target = manual;
    changed_target.target = 2050;
    CHECK(setpoint.confirmed(changed_target));
    changed_target.functions ^= 2;
    CHECK(!setpoint.confirmed(changed_target));
    for (const auto &request :
         {TrvSetpointWrite{1950, 2050, 160, 100}, TrvSetpointWrite{2000, 2050, 161, 100},
          TrvSetpointWrite{2000, 499, 160, 100}, TrvSetpointWrite{2000, 2050, 160, 99}}) {
        auto attempt = request;
        CHECK(attempt.take(manual, 99) == SetpointDecision::reject);
    }
    TrvSetpointWrite already{1950, 2000, 160, 100};
    CHECK(already.take(manual, 90) == SetpointDecision::verify);
    TrvSetpointWrite heat{2000, 2150, 161, 100};
    CHECK(heat.take(automatic, 90) == SetpointDecision::write);
    using Decision = PositionDecision;
    PendingPosition pending;
    CHECK(!pending.duplicate_close(0, 0)); // cold start
    pending = {0, 42};
    CHECK(pending.duplicate_close(0, 42));
    CHECK(!pending.duplicate_close(10, 42));
    CHECK(!pending.duplicate_close(0, 43)); // completed before the Matter loop ran
    pending = {12, 42};
    CHECK(!pending.duplicate_close(0, 42));
    CHECK(!pending.duplicate_close(12, 42));
    CHECK(invalidate_position(false, false, false)); // decoded position, incomplete preflight
    CHECK(invalidate_position(true, true, false));   // lost delayed read, even without a write
    CHECK(!invalidate_position(true, true, true));   // retain actual mismatched readback too
    CHECK(!invalidate_position(true, false, false)); // secure read, changed start, no write
    const std::array<std::optional<int>, size_t(TrvReadField::count)> live{400, 18, 1, 160, 0};
    // Direct Open and Close must work without reading a temperature setpoint.
    // Model a new secured connection with just the scheduled fields available.
    TrvPositionWrite::Readings position_fields{};
    for (size_t i = 0; i < position_fields.size(); ++i) {
        if (TrvPositionWrite::requires_read(TrvReadField(i)))
            position_fields[i] = live[i];
    }
    CHECK(!TrvPositionWrite::requires_read(TrvReadField::target));
    CHECK(!TrvPositionWrite::missing_read(position_fields));
    position_fields[size_t(TrvReadField::position)] = 0;
    TrvPositionWrite full_open{0, 100, 15000};
    CHECK(full_open.take(position_fields, 1000) == Decision::write);
    CHECK(full_open.take(position_fields, 1001) == Decision::reject);
    position_fields[size_t(TrvReadField::position)] = 100;
    TrvPositionWrite full_close{100, 0, 15000};
    CHECK(full_close.take(position_fields, 1000) == Decision::write);
    TrvPositionWrite close{18, 0, 15000};
    CHECK(close.retry_incomplete_read(false, 5000));
    CHECK(!close.retry_incomplete_read(true, 5000));
    CHECK(!close.retry_incomplete_read(false, 15000));
    CHECK(close.take(live, 14999) == Decision::write);
    CHECK(!close.retry_incomplete_read(false, 14999));
    CHECK(close.take(live, 14999) == Decision::reject);
    const TrvPositionWrite request{18, 20, 15000};
    auto decide = [request](auto fields, uint64_t when = 1) {
        auto once = request;
        return once.take(fields, when);
    };
    CHECK(decide(live, 15000) == Decision::reject);
    CHECK(decide(live, 0) == Decision::write);
    TrvPositionWrite noop{18, 18, 15000};
    CHECK(noop.take(live, 1) == Decision::already_at_target);
    CHECK(noop.take(live, 1) == Decision::reject);
    // HA last saw 20%. An independent change can put the valve at 0% before Close arrives.
    auto preflight = live;
    preflight[size_t(TrvReadField::position)] = 0;
    const TrvPositionWrite absolute_close{20, 0, 15000, PositionPrecondition::match_expected_or_target};
    auto once = absolute_close;
    CHECK(once.take(preflight, 7500) == Decision::already_at_target);
    CHECK(once.take(preflight, 7501) == Decision::reject);
    once = absolute_close;
    CHECK(once.take(live, 1) == Decision::reject); // 18% is neither the target nor the expected start
    preflight[size_t(TrvReadField::position)] = 20;
    TrvPositionWrite absolute_open{0, 20, 15000, PositionPrecondition::match_expected_or_target};
    CHECK(absolute_open.take(preflight, 1) == Decision::already_at_target);
    once = absolute_close;
    CHECK(once.take(preflight, 1) == Decision::write);
    preflight[size_t(TrvReadField::position)] = 0;
    TrvPositionWrite strict_close{20, 0, 15000};
    CHECK(strict_close.take(preflight, 1) == Decision::reject);
    once = absolute_close;
    CHECK(once.take(preflight, 15000) == Decision::reject);
    for (auto field :
         {TrvReadField::position, TrvReadField::functions, TrvReadField::calibration, TrvReadField::errors}) {
        auto unhealthy = preflight;
        unhealthy[size_t(TrvReadField::target)].reset();
        unhealthy[size_t(field)].reset();
        CHECK(TrvPositionWrite::missing_read(unhealthy) == field);
        once = absolute_close;
        CHECK(once.take(unhealthy, 1) == Decision::reject);
    }
    for (auto field : {TrvReadField::functions, TrvReadField::calibration, TrvReadField::errors}) {
        auto unhealthy = preflight;
        unhealthy[size_t(field)] = field == TrvReadField::calibration ? 0 : 1;
        once = absolute_close;
        CHECK(once.take(unhealthy, 1) == Decision::reject);
    }
    for (const int invalid_target : {-1, 101}) {
        TrvPositionWrite malformed{18, invalid_target, 15000};
        CHECK(malformed.take(live, 1) == Decision::reject);
    }
    for (auto field :
         {TrvReadField::position, TrvReadField::functions, TrvReadField::calibration, TrvReadField::errors}) {
        auto fields = live;
        fields[size_t(field)].reset();
        CHECK(decide(fields) == Decision::reject);
        if (field == TrvReadField::functions)
            fields[size_t(field)] = 161;
        else if (field == TrvReadField::errors)
            fields[size_t(field)] = 1;
        else
            fields[size_t(field)] = 0;
        CHECK(decide(fields) == Decision::reject);
    }
    EnrollmentId valve{1}, other{2};
    PositionObservation reading{};
    CHECK(!reading.current(valve, 20, 100));
    CHECK(!reading.recent_contact({}, 20, 100));
    reading = {valve, 20, 0};
    CHECK(reading.current(valve, 20, 100) == 0);
    CHECK(!reading.current(other, 20, 100));
    CHECK(!reading.current(valve, 19, 100));
    CHECK(reading.current(valve, 119, 100) == 0);
    CHECK(!reading.current(valve, 120, 100));
    // A failed Open must immediately withdraw the previous zero. The same
    // enrolled TRV remains reachable only within the original freshness window.
    reading.invalidate_level(21, false);
    CHECK(!reading.current(valve, 21, 100));
    CHECK(reading.recent_contact(valve, 21, 100));
    CHECK(!reading.recent_contact(other, 21, 100));
    CHECK(!reading.recent_contact(valve, 19, 100));
    reading.invalidate_level(30, false);
    CHECK(reading.recent_contact(valve, 119, 100));
    CHECK(!reading.recent_contact(valve, 120, 100));
    reading = {valve, 120, 12};
    reading.invalidate_level(121, false); // A failed Close cannot imply 0% either.
    CHECK(reading.recent_contact(valve, 121, 100) && !reading.current(valve, 121, 100));
    reading.observe(valve, 122, 12); // A preflight failure did not submit a motor write.
    CHECK(reading.current(valve, 122, 100) == 12);
    for (uint8_t target : {0, 100}) {
        const uint8_t before = 100 - target;
        reading = {valve, 1000, before};
        reading.invalidate_level(1100, true); // Link lost while waiting for acknowledgement.
        const auto due = 1100 + position_settle_ms;
        CHECK(reading.read_after_ms == due);
        reading.observe(valve, 3100, target);  // The early register may echo the write.
        reading.invalidate_level(3200, false); // Another failed check cannot shorten the delay.
        reading.observe(valve, due - 1, target);
        CHECK(!reading.current(valve, due, 630000));
        CHECK(reading.observed_ms == 1000);
        CHECK(!reading.recent_contact(valve, due, 10000));
        auto mismatch = reading;
        mismatch.observe(valve, due, before);
        CHECK(mismatch.current(valve, due, 630000) == before);
        reading.observe(valve, due, target);
        CHECK(reading.current(valve, due, 630000) == target);
        CHECK(!reading.current(other, due, 630000));
        reading.observe(valve, due - 1, before);
        CHECK(reading.current(valve, due + 1, 630000) == target);
        CHECK(reading.read_after_ms == 0);
    }
    reading = {}; // Restart or enrollment removal drops contact as well.
    CHECK(!reading.recent_contact(valve, 121, 100));
    reading = {valve, 120, 50};
    CHECK(reading.current(valve, 125, 100) == 50);
    reading.position = 101;
    CHECK(!reading.current(valve, 125, 100));
    const uint8_t minimum[] = {40, 0}, normal[] = {210, 0}, maximum[] = {44, 1};
    CHECK(decode_trv_readback(TrvReadField::target, minimum, 2) == 400);
    CHECK(decode_trv_readback(TrvReadField::target, normal, 2) == 2100);
    CHECK(decode_trv_readback(TrvReadField::target, maximum, 2) == 3000);
    const uint8_t wrong_units[] = {0x34, 0x08}, below[] = {39, 0}, negative[] = {0xff, 0xff};
    CHECK(!decode_trv_readback(TrvReadField::target, wrong_units, 2));
    CHECK(!decode_trv_readback(TrvReadField::target, below, 2));
    CHECK(!decode_trv_readback(TrvReadField::target, negative, 2));
    CHECK(!decode_trv_readback(TrvReadField::target, normal, 1));
    const uint8_t closed[] = {0}, open[] = {100}, invalid[] = {101}, calibration[] = {1};
    CHECK(decode_trv_readback(TrvReadField::position, closed, 1) == 0);
    CHECK(decode_trv_readback(TrvReadField::position, open, 1) == 100);
    CHECK(!decode_trv_readback(TrvReadField::position, invalid, 1));
    CHECK(!decode_trv_readback(TrvReadField::position, open, 2));
    const uint8_t limit_percent[]{12}, boost[]{1, 50, 0x20, 1}, inactive[]{0, 180, 0},
        invalid_flag[]{2, 0, 0};
    CHECK(decode_trv_readback(TrvReadField::minimum_opening, limit_percent, 1) == 12);
    CHECK(!decode_trv_readback(TrvReadField::minimum_opening, open, 1));
    CHECK(decode_trv_readback(TrvReadField::boost_active, boost, 4) == 1);
    CHECK(!decode_trv_readback(TrvReadField::boost_active, boost, 3));
    CHECK(decode_trv_readback(TrvReadField::override_active, inactive, 3) == 0);
    CHECK(!decode_trv_readback(TrvReadField::override_active, invalid_flag, 3));
    CHECK(decode_trv_readback(TrvReadField::calibration, calibration, 1) == 1);
    CHECK(!decode_trv_readback(TrvReadField::calibration, invalid, 1));
    const uint8_t flags[] = {0xa4, 0x91};
    CHECK(decode_trv_readback(TrvReadField::functions, flags, 2) == 0x91a4);
    CHECK(decode_trv_readback(TrvReadField::errors, invalid, 1) == 101);
    CHECK(!decode_trv_readback(TrvReadField::errors, nullptr, 1));
    CHECK(!decode_trv_readback(TrvReadField::count, closed, 1));
    const uint8_t external_raw[]{0xfb, 0xff}, external_zero[]{0, 0};
    CHECK(decode_trv_readback(TrvReadField::external_raw_u16, external_raw, 2) == 0xfffb);
    CHECK(decode_trv_readback(TrvReadField::external_raw_u16, external_zero, 2) == 0);
    CHECK(!decode_trv_readback(TrvReadField::external_raw_u16, external_raw, 1));
    // Synthetic BTHome v2 GATT sample: 21 C target, -0.5 C measured, 17 C external.
    std::vector<uint8_t> frame{0x44, 0, 255, 1, 0, 0x45, 210, 0, 0x45, 0xfb, 0xff, 0x45, 170, 0, 0x54, 1, 7};
    auto decode = [](const auto &v) { return decode_trv_sensor_sample(v.data(), v.size()); };
    auto sensor = decode(frame);
    CHECK(sensor && sensor->packet_id == 255 && sensor->battery_percent == 0 &&
          sensor->measured_centi_c == -50 && sensor->external_deci_c == 170);
    auto external = frame;
    external[12] = 0xfb;
    external[13] = 0xff;
    auto external_sample = decode(external);
    CHECK(external_sample && external_sample->external_deci_c == -5);
    external[12] = external[13] = 0;
    external_sample = decode(external);
    CHECK(external_sample && external_sample->external_deci_c == 0);
    // Firmware 1.5.2, valve-only mode: the raw object now carries four bytes.
    std::vector<uint8_t> extended{0x44, 0x00, 0x16, 0x01, 0x25, 0x45, 0xc8, 0x00, 0x45,
                                  0xad, 0x00, 0x54, 0x04, 0x22, 0x00, 0x04, 0x00};
    auto current = decode(extended);
    CHECK(current && current->battery_percent == 37 && current->measured_centi_c == 1730 &&
          !current->external_deci_c);
    // A separate read of the actual Sample BTHome Data characteristic.
    extended[2] = 0x25;
    extended[4] = 0x24;
    current = decode(extended);
    CHECK(current && current->packet_id == 0x25 && current->battery_percent == 36 &&
          current->measured_centi_c == 1730 && !current->external_deci_c);
    for (size_t size = 12; size < extended.size(); ++size)
        CHECK(!decode_trv_sensor_sample(extended.data(), size));
    // Raw data is opaque even if its contents resemble a temperature object.
    extended[13] = 0x45;
    extended.insert(extended.end(), {0x45, 0xc1, 0x00});
    current = decode(extended);
    CHECK(current && current->measured_centi_c == 1730 && current->external_deci_c == 193);
    auto damaged = frame;
    damaged[0] |= 1; // encrypted BTHome body
    CHECK(!decode(damaged));
    damaged = frame;
    damaged[4] = 101;
    CHECK(!decode(damaged));
    damaged = frame;
    damaged[9] = 0xff;
    damaged[10] = 0x7f;
    CHECK(!decode(damaged));
    for (size_t short_size : {0, 1, 4, 7, 8, 10, 12, 13, 16})
        CHECK(!decode_trv_sensor_sample(frame.data(), short_size));
    for (uint8_t extra : {0x00, 0x01, 0x45, 0xaa}) {
        damaged = frame;
        damaged.insert(damaged.end(), {extra, 0, 0});
        CHECK(!decode(damaged));
    }
    damaged = frame;
    damaged[15] = 4;
    CHECK(!decode(damaged));
    frame.resize(11); // no optional external temperature or status counter
    frame[0] = 0x40;
    frame[2] = 0;
    frame[4] = 100;
    frame[9] = frame[10] = 0;
    auto zero = decode(frame);
    CHECK(zero && zero->measured_centi_c == 0 && zero->battery_percent == 100 && !zero->external_deci_c);
    TrvSensorObservation last;
    CHECK(!last.fresh(200, 10));
    last.observe(*sensor, 200);
    last.observe(*sensor, 208); // a repeated characteristic value cannot renew freshness
    CHECK(last.fresh(209, 10) && !last.fresh(210, 10));
    last.observe(*zero, 212); // packet ID wraps from 255 to zero
    CHECK(last.fresh(212, 10) && last.sample->battery_percent == 100 && !last.sample->external_deci_c);
    std::cout << "TRV readback, BTHome sensor samples, freshness and flag checks passed\n";
}
