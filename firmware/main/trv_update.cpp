// SPDX-License-Identifier: Apache-2.0
#include "trv_update.h"
#include "bridge/enrollment.hpp"
#include <algorithm>
#include <array>
#include <cstring>
#include <esp_timer.h>
#include <freertos/FreeRTOS.h>
#include <host/ble_att.h>
#include <host/ble_gap.h>
#include <host/ble_gatt.h>
#include <host/ble_hs.h>
#include <nimble/nimble_port.h>
#include <os/os_mbuf.h>

namespace trv_update {
namespace {
struct Receipt {
    bridge::EnrollmentId id{};
    Status status{State::idle, 0};
    int64_t since = 0;
};
std::array<Receipt, bridge::Enrollment::capacity> receipts;
portMUX_TYPE lock = portMUX_INITIALIZER_UNLOCKED;
size_t selected;
#ifdef BLU_TRV_152_PILOT
void report(State state, unsigned percent = 0) {
    portENTER_CRITICAL(&lock);
    auto &r = receipts[selected];
    r.status = {state, percent};
    r.since = esp_timer_get_time();
    portEXIT_CRITICAL(&lock);
}
extern const uint8_t image[] asm("_binary_pilot_trv_image_start");
extern const uint8_t image_end[] asm("_binary_pilot_trv_image_end");
constexpr size_t image_size = 496348;
// The module has one caller on the NimBLE host queue and owns one transfer.
ble_uuid_any_t svc_uuid, control_uuid, data_uuid;
const ble_uuid16_t address_uuid = BLE_UUID16_INIT(0x2a03);
uint16_t conn = BLE_HS_CONN_HANDLE_NONE, first, last, control, data;
uint8_t boot_address[6];
size_t offset, pending;
bool boot, handover, finalized, ended, connecting, scanning;
bool (*authorized)();
void (*done)(int);
ble_npl_callout timer;
bool initialized;
uintptr_t generation;
void *token() { return reinterpret_cast<void *>(generation); }
bool current(uint16_t c, void *arg) { return done && !ended && arg == token() && conn == c; }
void reset_handles() { first = last = control = data = 0; }
void stop(int rc) {
    if (!done || ended)
        return;
    ended = true;
    if (!boot) {
        done(rc);
        return;
    }
    ble_npl_callout_stop(&timer);
    if (scanning && ble_gap_disc_active())
        ble_gap_disc_cancel();
    if (conn != BLE_HS_CONN_HANDLE_NONE && ble_gap_terminate(conn, BLE_ERR_REM_USER_CONN_TERM) == 0)
        return; // Finish after the matching disconnect.
    auto cb = done;
    done = nullptr;
    if (connecting && ble_gap_conn_active())
        ble_gap_conn_cancel();
    cb(rc);
}
void check(int rc) {
    if (rc)
        stop(rc);
}
void timeout(ble_npl_event *) { stop(BLE_HS_ETIMEOUT); }

int ending(uint16_t c, const ble_gatt_error *err, ble_gatt_attr *, void *arg) {
    if (current(c, arg)) {
        if (err->status)
            finalized = false;
        stop(err->status);
    }
    return 0;
}
int advance(uint16_t c, const ble_gatt_error *err, ble_gatt_attr *, void *arg) {
    if (!current(c, arg))
        return 0;
    if (err->status) {
        stop(err->status);
        return 0;
    }
    // A small negotiated MTU can take minutes. Abort only a stalled transfer.
    if (const int rc = ble_npl_callout_reset(&timer, ble_npl_time_ms_to_ticks32(45000))) {
        stop(rc);
        return 0;
    }
    offset += pending; // Only acknowledged writes count.
    report(State::transferring, unsigned(100 * offset / image_size));
    if (offset == image_size) {
        const uint8_t end = 3;
        const int rc = ble_gattc_write_flat(c, control, &end, 1, ending, token());
        finalized = rc == 0;
        check(rc);
    } else {
        const size_t mtu = ble_att_mtu(c);
        if (mtu < 23) {
            stop(BLE_HS_EBADDATA);
            return 0;
        }
        pending = std::min({image_size - offset, mtu - 3, size_t(244)});
        check(ble_gattc_write_flat(c, data, image + offset, pending, advance, token()));
    }
    return 0;
}
int handover_written(uint16_t c, const ble_gatt_error *err, ble_gatt_attr *, void *arg) {
    if (current(c, arg) && err->status && err->status != BLE_HS_ENOTCONN) {
        handover = false;
        stop(err->status);
    }
    return 0; // The application reboots into its own bootloader.
}
int declaration(uint16_t c, const ble_gatt_error *err, const ble_gatt_chr *chr, void *arg) {
    if (!current(c, arg))
        return 0;
    if (!err->status && chr) {
        if (ble_uuid_cmp(&chr->uuid.u, &control_uuid.u) == 0) {
            if (control || !(chr->properties & BLE_GATT_CHR_PROP_WRITE))
                stop(BLE_HS_EBADDATA);
            else
                control = chr->val_handle;
        } else if (ble_uuid_cmp(&chr->uuid.u, &data_uuid.u) == 0) {
            if (!boot || data || !(chr->properties & BLE_GATT_CHR_PROP_WRITE))
                stop(BLE_HS_EBADDATA);
            else
                data = chr->val_handle;
        }
        return 0;
    }
    if (err->status != BLE_HS_EDONE || !control || (boot && !data)) {
        stop(BLE_HS_EBADDATA);
        return 0;
    }
    const uint8_t begin = 0;
    if (boot) {
        offset = pending = 0;
        check(ble_gattc_write_flat(c, control, &begin, 1, advance, token()));
    } else if (authorized()) {
        const int rc = ble_gattc_write_flat(c, control, &begin, 1, handover_written, token());
        handover = rc == 0;
        if (handover)
            report(State::handover);
        check(rc);
    } else
        stop(BLE_HS_EAUTHEN);
    return 0;
}
int service(uint16_t c, const ble_gatt_error *err, const ble_gatt_svc *svc, void *arg) {
    if (!current(c, arg))
        return 0;
    if (!err->status && svc && !first) {
        first = svc->start_handle;
        last = svc->end_handle;
    } else if (err->status == BLE_HS_EDONE && first) {
        check(ble_gattc_disc_all_chrs(c, first, last, declaration, token()));
    } else
        stop(BLE_HS_EBADDATA);
    return 0;
}
void discover() {
    reset_handles();
    check(ble_gattc_disc_svc_by_uuid(conn, &svc_uuid.u, service, token()));
}
int mtu_done(uint16_t c, const ble_gatt_error *, uint16_t, void *arg) {
    if (current(c, arg))
        discover();
    return 0;
}
int boot_event(ble_gap_event *evt, void *arg) {
    if (!done || arg != token()) {
        if (evt->type == BLE_GAP_EVENT_CONNECT && !evt->connect.status)
            ble_gap_terminate(evt->connect.conn_handle, BLE_ERR_REM_USER_CONN_TERM);
        return 0;
    }
    switch (evt->type) {
    case BLE_GAP_EVENT_DISC:
        if (!ended && !connecting && !memcmp(evt->disc.addr.val, boot_address, sizeof(boot_address))) {
            const auto address = evt->disc.addr;
            connecting = true;
            if (const int rc = ble_gap_disc_cancel()) {
                stop(rc);
                break;
            }
            scanning = false;
            ble_gap_conn_params params{};
            params.scan_itvl = params.scan_window = 0x30;
            params.itvl_min = 12;
            params.itvl_max = 24;
            params.supervision_timeout = 400;
            check(ble_gap_connect(BLE_OWN_ADDR_PUBLIC, &address, 8000, &params, boot_event, token()));
        }
        break;
    case BLE_GAP_EVENT_DISC_COMPLETE:
        scanning = false;
        if (!ended && !connecting && conn == BLE_HS_CONN_HANDLE_NONE)
            stop(BLE_HS_ETIMEOUT);
        break;
    case BLE_GAP_EVENT_CONNECT:
        if (evt->connect.status) {
            stop(evt->connect.status);
            break;
        }
        connecting = false;
        conn = evt->connect.conn_handle;
        if (ended) {
            ble_gap_terminate(conn, BLE_ERR_REM_USER_CONN_TERM);
            break;
        }
        if (ble_gattc_exchange_mtu(conn, mtu_done, token()))
            discover();
        break;
    case BLE_GAP_EVENT_DISCONNECT:
        if (evt->disconnect.conn.conn_handle == conn) {
            ble_npl_callout_stop(&timer);
            conn = BLE_HS_CONN_HANDLE_NONE;
            auto cb = done;
            done = nullptr;
            if (finalized)
                report(State::confirming);
            cb(finalized ? 0 : BLE_HS_ENOTCONN);
        }
        break;
    default:
        break;
    }
    return 0;
}
bool found_address;
int reconnection_address(uint16_t c, const ble_gatt_error *err, ble_gatt_attr *a, void *arg) {
    if (!current(c, arg))
        return BLE_HS_EDONE;
    if (!err->status && a && a->om && !found_address && OS_MBUF_PKTLEN(a->om) == 6 &&
        !os_mbuf_copydata(a->om, 0, 6, boot_address)) {
        found_address = true;
        return 0;
    }
    if (err->status == BLE_HS_EDONE && found_address && authorized() &&
        !std::all_of(boot_address, boot_address + 6, [](uint8_t b) { return b == 0; }) &&
        !std::all_of(boot_address, boot_address + 6, [](uint8_t b) { return b == 255; }))
        discover();
    else
        stop(BLE_HS_EBADDATA);
    return BLE_HS_EDONE;
}
#endif
} // namespace
const char *staged_digest() {
#ifdef BLU_TRV_152_PILOT
    return BLU_TRV_IMAGE_SHA256;
#else
    return nullptr;
#endif
}
bool packaged() {
#ifdef BLU_TRV_152_PILOT
    return uintptr_t(image_end) - uintptr_t(image) == image_size;
#else
    return false;
#endif
}
bool preparing(size_t slot, const bridge::EnrollmentId &id) {
    if (!packaged() || slot >= receipts.size())
        return false;
    selected = slot;
    portENTER_CRITICAL(&lock);
    receipts[slot] = {id, {State::checking, 0}, esp_timer_get_time()};
    portEXIT_CRITICAL(&lock);
    return true;
}
void start_normal(uint16_t c, bool (*secure)(), void (*end)(int)) {
#ifdef BLU_TRV_152_PILOT
    if (!initialized) {
        if (ble_uuid_from_str(&svc_uuid, "1d14d6ee-fd63-4fa1-bfa4-8f47b42119f0") ||
            ble_uuid_from_str(&control_uuid, "f7bf3564-fb6d-4e53-88a4-5e37e0326063") ||
            ble_uuid_from_str(&data_uuid, "984227f3-34fc-4045-a5d0-2c581f81a153") ||
            ble_npl_callout_init(&timer, nimble_port_get_dflt_eventq(), timeout, nullptr)) {
            end(BLE_HS_EAPP);
            return;
        }
        initialized = true;
    }
    ++generation;
    done = end;
    authorized = secure;
    boot = ended = finalized = handover = found_address = connecting = scanning = false;
    conn = c;
    if (!secure()) {
        stop(BLE_HS_EAUTHEN);
        return;
    }
    check(ble_gattc_read_by_uuid(c, 1, UINT16_MAX, &address_uuid.u, reconnection_address, token()));
#else
    end(BLE_HS_ENOTSUP);
#endif
}
bool handover_disconnected(void (*finished)(int)) {
#ifdef BLU_TRV_152_PILOT
    if (!done || ended || !handover || boot)
        return false;
    boot = true;
    conn = BLE_HS_CONN_HANDLE_NONE;
    done = finished;
    report(State::searching);
    ble_gap_disc_params scan{};
    scan.passive = 1;
    scan.itvl = scan.window = 0x30;
    check(ble_npl_callout_reset(&timer, ble_npl_time_ms_to_ticks32(210000)));
    if (done) {
        const int rc = ble_gap_disc(BLE_OWN_ADDR_PUBLIC, 30000, &scan, boot_event, token());
        scanning = rc == 0;
        check(rc);
    }
    return true;
#else
    return false;
#endif
}
void cancel_normal() {
#ifdef BLU_TRV_152_PILOT
    if (initialized)
        ble_npl_callout_stop(&timer);
    done = nullptr;
#endif
}
void operation_finished(size_t slot, const bridge::EnrollmentId &id, bool failed) {
    if (failed && slot < receipts.size()) {
        portENTER_CRITICAL(&lock);
        auto &r = receipts[slot];
        if (r.id == id)
            r.status.state = r.status.state == State::checking ? State::failed : State::uncertain;
        portEXIT_CRITICAL(&lock);
    }
    cancel_normal();
}
void firmware_observed(size_t slot, const bridge::EnrollmentId &id, const char *build) {
    portENTER_CRITICAL(&lock);
    auto &r = receipts[slot];
    if (r.id == id && (r.status.state == State::confirming || r.status.state == State::uncertain) &&
        !std::strcmp(build, target))
        r.status = {State::confirmed, 100};
    portEXIT_CRITICAL(&lock);
}
Status status(size_t slot, const bridge::EnrollmentId &id) {
    portENTER_CRITICAL(&lock);
    auto &r = receipts[slot];
    if (r.status.state == State::confirming && esp_timer_get_time() - r.since > 120000000)
        r.status.state = State::uncertain;
    auto value = r.id == id ? r.status : Status{State::idle, 0};
    portEXIT_CRITICAL(&lock);
    return value;
}
} // namespace trv_update
