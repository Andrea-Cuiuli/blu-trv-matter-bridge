// SPDX-License-Identifier: Apache-2.0
#include "trv_room_rpc.h"
#include "bridge/room_temperature.hpp"
#include "trv_update.h"
#include <algorithm>
#include <array>
#include <cJSON.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <esp_check.h>
#include <esp_random.h>
#include <host/ble_att.h>
#include <host/ble_gatt.h>
#include <host/ble_hs.h>
#include <nimble/nimble_port.h>
#include <os/os_mbuf.h>

namespace {
ble_uuid_any_t service_id, data_id, tx_id, rx_id;
uint16_t conn, data_handle, tx_handle, rx_handle, first, last;
unsigned request_id;
char request[144];
std::array<char, 513> response;
size_t length, sent, remaining, received;
ble_npl_callout poll;
bool (*allowed)();
void (*complete)(int);
bool read_update_info;
void *token() { return reinterpret_cast<void *>(uintptr_t(request_id)); }
bool current(uint16_t c, void *arg) { return complete && c == conn && arg == token(); }
void end(int rc) {
    auto cb = complete;
    cancel_room_rpc();
    if (cb)
        cb(rc);
}
void check(int rc) {
    if (rc)
        end(rc);
}
void read_length(ble_npl_event *);
int response_data(uint16_t c, const ble_gatt_error *err, ble_gatt_attr *a, void *arg) {
    if (!current(c, arg))
        return 0;
    if (err->status || !a || !a->om) {
        end(err->status ? err->status : BLE_HS_EBADDATA);
        return 0;
    }
    const size_t n = OS_MBUF_PKTLEN(a->om);
    if (!n || n > remaining || os_mbuf_copydata(a->om, 0, n, response.data() + received)) {
        end(BLE_HS_EBADDATA);
        return 0;
    }
    received += n;
    remaining -= n;
    if (remaining) {
        check(ble_gattc_read(conn, data_handle, response_data, token()));
        return 0;
    }
    response[received] = 0;
    const char *parsed = nullptr;
    auto *json = cJSON_ParseWithLengthOpts(response.data(), received + 1, &parsed, true);
    auto *id = cJSON_GetObjectItemCaseSensitive(json, "id");
    const bool match = cJSON_IsNumber(id) && id->valuedouble == request_id;
    const bool ok = match && cJSON_GetObjectItemCaseSensitive(json, "result") &&
                    !cJSON_GetObjectItemCaseSensitive(json, "error");
    bool eligible = true;
    if (ok && read_update_info) {
        const auto *info = cJSON_GetObjectItemCaseSensitive(json, "result");
        auto text_is = [info](const char *key, const char *expected) {
            const char *v = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(info, key));
            return v && std::strcmp(v, expected) == 0;
        };
        const auto *hw = cJSON_GetObjectItemCaseSensitive(info, "hw_id");
        const auto *bl = cJSON_GetObjectItemCaseSensitive(info, "bl_ver");
        eligible =
            text_is("model", "BluTRV") && text_is("app", "BluTRV") &&
            (text_is("hw_id", "0") || (cJSON_IsNumber(hw) && hw->valuedouble == 0)) && cJSON_IsNumber(bl) &&
            bl->valuedouble == 5 &&
            trv_update::matches_source(cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(info, "fw_id")));
    }
    const bool valid = cJSON_IsObject(json) && parsed == response.data() + received;
    cJSON_Delete(json);
    if (!valid || match)
        end(valid && ok && eligible ? 0 : BLE_HS_EBADDATA);
    else
        read_length(nullptr); // A different RPC response is not an acknowledgment.
    return 0;
}
int response_length(uint16_t c, const ble_gatt_error *err, ble_gatt_attr *a, void *arg) {
    if (!current(c, arg))
        return 0;
    uint8_t b[4];
    if (err->status || !a || !a->om || OS_MBUF_PKTLEN(a->om) != 4 || os_mbuf_copydata(a->om, 0, 4, b)) {
        end(err->status ? err->status : BLE_HS_EBADDATA);
        return 0;
    }
    uint32_t n = uint32_t(b[0]) << 24 | uint32_t(b[1]) << 16 | uint32_t(b[2]) << 8 | b[3];
    if (!n)
        check(ble_npl_callout_reset(&poll, ble_npl_time_ms_to_ticks32(150)));
    else if (n >= response.size())
        end(BLE_HS_EMSGSIZE);
    else {
        received = 0;
        remaining = n;
        check(ble_gattc_read(conn, data_handle, response_data, token()));
    }
    return 0;
}
void read_length(ble_npl_event *) {
    if (complete)
        check(ble_gattc_read(conn, rx_handle, response_length, token()));
}
int send_next(uint16_t c, const ble_gatt_error *err, ble_gatt_attr *, void *arg) {
    if (!current(c, arg))
        return 0;
    if (err->status)
        end(err->status);
    else if (sent == length)
        read_length(nullptr);
    else if (!allowed())
        end(BLE_HS_EAPP);
    else {
        const size_t n = std::min<size_t>(length - sent, ble_att_mtu(conn) - 3);
        const char *chunk = request + sent;
        sent += n;
        check(ble_gattc_write_flat(conn, data_handle, chunk, n, send_next, token()));
    }
    return 0;
}
int characteristic(uint16_t c, const ble_gatt_error *err, const ble_gatt_chr *chr, void *arg) {
    if (!current(c, arg))
        return 0;
    if (!err->status && chr) {
        if (!ble_uuid_cmp(&chr->uuid.u, &tx_id.u))
            tx_handle = chr->val_handle;
        if (!ble_uuid_cmp(&chr->uuid.u, &rx_id.u))
            rx_handle = chr->val_handle;
        if (!ble_uuid_cmp(&chr->uuid.u, &data_id.u))
            data_handle = chr->val_handle;
    } else if (err->status == BLE_HS_EDONE && tx_handle && rx_handle && data_handle && allowed()) {
        uint8_t size[4] = {0, 0, 0, uint8_t(length)};
        check(ble_gattc_write_flat(conn, tx_handle, size, sizeof(size), send_next, token()));
    } else
        end(err->status == BLE_HS_EDONE ? BLE_HS_ENOENT : (err->status ? err->status : BLE_HS_EBADDATA));
    return 0;
}
int service(uint16_t c, const ble_gatt_error *err, const ble_gatt_svc *svc, void *arg) {
    if (!current(c, arg))
        return 0;
    if (!err->status && svc) {
        first = svc->start_handle;
        last = svc->end_handle;
    } else if (err->status == BLE_HS_EDONE && first)
        check(ble_gattc_disc_all_chrs(conn, first, last, characteristic, token()));
    else
        end(err->status == BLE_HS_EDONE ? BLE_HS_ENOENT : (err->status ? err->status : BLE_HS_EBADDATA));
    return 0;
}
} // namespace
void init_room_rpc() {
    ESP_ERROR_CHECK(ble_uuid_from_str(&service_id, "5f6d4f53-5f52-5043-5f53-56435f49445f"));
    ESP_ERROR_CHECK(ble_uuid_from_str(&tx_id, "5f6d4f53-5f52-5043-5f74-785f63746c5f"));
    ESP_ERROR_CHECK(ble_uuid_from_str(&rx_id, "5f6d4f53-5f52-5043-5f72-785f63746c5f"));
    ESP_ERROR_CHECK(ble_uuid_from_str(&data_id, "5f6d4f53-5f52-5043-5f64-6174615f5f5f"));
    ble_npl_callout_init(&poll, nimble_port_get_dflt_eventq(), read_length, nullptr);
}
void cancel_room_rpc() {
    complete = nullptr;
    ble_npl_callout_stop(&poll);
}
static int start_request(uint16_t connection, std::optional<int> deci, bool info, bool (*may_write)(),
                         void (*done)(int)) {
    if (complete)
        return BLE_HS_EBUSY;
    conn = connection;
    allowed = may_write;
    request_id = 1 + esp_random() % 1000000000;
    read_update_info = info;
    const int n =
        info ? snprintf(request, sizeof(request),
                        R"({"id":%u,"src":"blu-bridge","method":"Shelly.GetDeviceInfo","params":{"id":0}})",
                        request_id)
             : bridge::format_room_rpc(request, sizeof(request), request_id, deci);
    if (n < 0 || size_t(n) >= sizeof(request) || n > UINT8_MAX)
        return BLE_HS_EINVAL;
    length = n;
    sent = 0;
    first = last = data_handle = tx_handle = rx_handle = 0;
    complete = done;
    int rc = ble_gattc_disc_svc_by_uuid(conn, &service_id.u, service, token());
    if (rc)
        cancel_room_rpc();
    return rc;
}

int start_room_rpc(uint16_t connection, std::optional<int> deci, bool (*may_write)(), void (*done)(int)) {
    return start_request(connection, deci, false, may_write, done);
}
int start_update_info_rpc(uint16_t connection, bool (*secure)(), void (*done)(int)) {
    return start_request(connection, {}, true, secure, done);
}
