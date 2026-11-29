// SPDX-License-Identifier: Apache-2.0
#include "room_source.h"
#include "bridge/position_observation.hpp"
#include "bridge/room_temperature.hpp"
#include <app/clusters/bindings/BindingManager.h>
#include <app/reporting/reporting.h>
#include <app/server/Server.h>
#include <array>
#include <atomic>
#include <charconv>
#include <clusters/TemperatureMeasurement/Attributes.h>
#include <controller/ReadInteraction.h>
#include <cstring>
#include <esp_console.h>
#include <esp_timer.h>
#include <limits>
#include <nvs.h>
#include <platform/CHIPDeviceLayer.h>

namespace {
using namespace chip;
namespace Binding = app::Clusters::Binding;
namespace Temp = app::Clusters::TemperatureMeasurement;
constexpr uint64_t refresh_ms = 180000, stale_ms = 600000, trial_ms = 180000;
constexpr size_t count = bridge::Enrollment::capacity;
uint64_t now_ms() { return esp_timer_get_time() / 1000; }
struct Source {
    ScopedNodeId peer;
    EndpointId remote;
    bool operator==(const Source &s) const { return peer == s.peer && remote == s.remote; }
    bool operator!=(const Source &s) const { return !(*this == s); }
};
struct Slot {
    EndpointId ep = kInvalidEndpointId;
    std::optional<Source> bound;
    bool owned = false, restore = false, writing = false, trial = false;
    bool initialized = false;
    bridge::RoomReading sample;
    uint64_t next_read = 0, next_write = 0;
    int last_ble = -1;
    CHIP_ERROR last_read = CHIP_ERROR_INCORRECT_STATE;
    std::optional<int> last_centi;
};
std::array<Slot, count> slots;
std::array<std::atomic<uint32_t>, count> generation{};
constexpr int waiting = -9999;
struct Receipt {
    bool clear = false;
    uint32_t generation = 0;
    std::atomic<int> result{waiting};
};
std::array<Receipt, count> receipts;
esp_err_t owner_record(size_t i, const bridge::EnrollmentId &id, std::optional<bool> write, bool &owned) {
    nvs_handle_t h;
    auto err =
        nvs_open_from_partition("bridge_store", "room_sensor", write ? NVS_READWRITE : NVS_READONLY, &h);
    if (!write && err == ESP_ERR_NVS_NOT_FOUND) {
        owned = false;
        return ESP_OK;
    }
    if (err != ESP_OK)
        return err;
    char key[8];
    std::snprintf(key, sizeof(key), "s%u", unsigned(i));
    if (!write) {
        bridge::EnrollmentId record{};
        size_t size = record.size();
        err = nvs_get_blob(h, key, record.data(), &size);
        owned = err == ESP_OK && size == record.size() && record == id;
        if (err == ESP_ERR_NVS_NOT_FOUND)
            err = ESP_OK;
    } else {
        err = *write ? nvs_set_blob(h, key, id.data(), id.size()) : nvs_erase_key(h, key);
        if (!*write && err == ESP_ERR_NVS_NOT_FOUND)
            err = ESP_OK;
        if (err == ESP_OK)
            err = nvs_commit(h);
        if (err == ESP_OK)
            owned = *write;
    }
    nvs_close(h);
    return err;
}
std::optional<Source> selected(EndpointId ep, bool *ambiguous = nullptr) {
    std::optional<Source> found;
    for (const auto &e : Binding::Manager::GetInstance().GetBindingTable()) {
        if (e.local != ep || e.clusterId != Temp::Id || e.type != Binding::MATTER_UNICAST_BINDING)
            continue;
        Source candidate{ScopedNodeId(e.nodeId, e.fabricIndex), e.remote};
        if (found && *found != candidate) {
            if (ambiguous)
                *ambiguous = true;
            return std::nullopt;
        }
        found = candidate;
    }
    return found;
}
void invalidate(size_t i) {
    ++generation[i];
    auto &s = slots[i];
    s.sample = {};
    s.next_read = s.next_write = 0;
    s.trial = false;
    s.restore = s.restore || s.owned;
}
enum class ReadMode { bound, peek, once };
struct ReadJob {
    size_t slot = 0;
    uint32_t version = 0;
    uint64_t deadline = 0;
    bool active = false;
    Source source{};
    ReadMode mode = ReadMode::peek;
    Callback::Callback<OnDeviceConnected> connected{on_connected, this};
    Callback::Callback<OnDeviceConnectionFailure> failed{on_failed, this};
    void finish(CHIP_ERROR err, std::optional<int> value = {}) {
        active = false;
        auto &s = slots[slot];
        if (version != generation[slot] || (mode == ReadMode::bound && selected(s.ep) != source))
            return;
        if (now_ms() >= deadline) {
            s.last_read = CHIP_ERROR_TIMEOUT;
            s.last_centi.reset();
            return;
        }
        s.last_read = err;
        s.last_centi = value;
        if (mode == ReadMode::peek)
            return;
        if (!value) {
            if (err == CHIP_NO_ERROR || err == CHIP_IM_GLOBAL_STATUS(UnsupportedAccess)) {
                invalidate(slot);
                s.next_read = now_ms() + refresh_ms;
            }
            return;
        }
        auto converted = bridge::room_deci_c(*value);
        if (!converted) {
            invalidate(slot);
            s.next_read = now_ms() + refresh_ms;
            return;
        }
        if (s.sample.deci_c != converted)
            ++generation[slot];
        s.trial = mode == ReadMode::once;
        s.sample = {converted, now_ms() + (s.trial ? trial_ms : stale_ms), true};
        s.next_write = 0;
    }
    static void on_failed(void *ctx, const ScopedNodeId &, CHIP_ERROR err) {
        static_cast<ReadJob *>(ctx)->finish(err);
    }
    static void on_connected(void *ctx, Messaging::ExchangeManager &mgr, const SessionHandle &session) {
        auto *self = static_cast<ReadJob *>(ctx);
        if (self->version != generation[self->slot] || now_ms() >= self->deadline) {
            self->finish(CHIP_ERROR_TIMEOUT);
            return;
        }
        auto err = Controller::ReadAttribute<Temp::Attributes::MeasuredValue::TypeInfo>(
            &mgr, session, self->source.remote,
            [self](const auto &, const auto &v) {
                self->finish(CHIP_NO_ERROR, v.IsNull() ? std::nullopt : std::optional<int>(v.Value()));
            },
            [self](const auto *, CHIP_ERROR err) { self->finish(err); });
        if (err != CHIP_NO_ERROR)
            self->finish(err);
    }
    static void open_session(intptr_t context) {
        auto *job = reinterpret_cast<ReadJob *>(context);
        if (job->version != generation[job->slot] || now_ms() >= job->deadline ||
            (job->mode == ReadMode::bound && selected(slots[job->slot].ep) != job->source)) {
            job->finish(CHIP_ERROR_INCORRECT_STATE);
            return;
        }
        Server::GetInstance().GetCASESessionManager()->FindOrEstablishSession(job->source.peer,
                                                                              &job->connected, &job->failed);
    }
    void start(size_t i, Source src, ReadMode m) {
        slot = i;
        source = src;
        mode = m;
        version = generation[i];
        active = true;
        deadline = now_ms() + 60000;
        slots[i].last_centi.reset();
        // A cached CASE session can invoke on_connected inline. Run the read on the Matter task
        // even when the USB console initiated it.
        auto err = DeviceLayer::PlatformMgr().ScheduleWork(open_session, reinterpret_cast<intptr_t>(this));
        if (err != CHIP_NO_ERROR)
            finish(err);
    }
};
std::array<ReadJob, count> reads;
bool number(const char *text, uint64_t &v) {
    const char *end = text + std::strlen(text);
    auto r = std::from_chars(text, end, v);
    return end != text && r.ec == std::errc() && r.ptr == end;
}
int command(int argc, char **argv) {
    uint64_t i;
    if (argc < 3 || !number(argv[1], i) || i >= count)
        return 1;
    esp_matter::lock::ScopedChipStackLock lock(portMAX_DELAY);
    auto &s = slots[i];
    auto &job = reads[i];
    if (!s.initialized || s.ep == kInvalidEndpointId)
        return 1;
    auto op = argv[2];
    const auto &fabrics = Server::GetInstance().GetFabricTable();
    if (argc == 3 && !std::strcmp(op, "fabrics")) {
        for (const auto &f : fabrics) {
            const auto label = f.GetFabricLabel();
            std::printf("Fabric index=%u vendor=%u bridge_node=%llu label=%.*s\n",
                        unsigned(f.GetFabricIndex()), unsigned(f.GetVendorId()),
                        static_cast<unsigned long long>(f.GetNodeId()), int(label.size()), label.data());
        }
        return 0;
    }
    if (argc == 3 && !std::strcmp(op, "status")) {
        std::printf("Room slot=%u endpoint=%u bound=%u reading=%u writing=%u owned=%u restore=%u "
                    "ble_result=%d read_result=0x%08lx room_centi_c=",
                    unsigned(i), unsigned(s.ep), unsigned(bool(s.bound)), unsigned(job.active),
                    unsigned(s.writing), unsigned(s.owned), unsigned(s.restore), s.last_ble,
                    static_cast<unsigned long>(s.last_read.AsInteger()));
        if (s.last_centi)
            std::printf("%d\n", *s.last_centi);
        else
            std::printf("unknown\n");
        std::printf("Matter read status: %s\n", ErrorStr(s.last_read));
        return 0;
    }
    bool ambiguous = false;
    auto binding = selected(s.ep, &ambiguous);
    if (argc == 3 && !std::strcmp(op, "internal") && !binding) {
        invalidate(i);
        s.restore = true;
        return 0;
    }
    if (argc == 4 && !std::strcmp(op, "test") && !binding && !ambiguous && !job.active && !s.writing &&
        !s.restore && !s.sample.deci_c && !s.owned) {
        int deci = 0;
        const char *end = argv[3] + std::strlen(argv[3]);
        auto r = std::from_chars(argv[3], end, deci);
        if (r.ec != std::errc() || r.ptr != end || deci < -2731 || deci > 3277)
            return 1;
        ++generation[i];
        s.sample = {deci, now_ms() + trial_ms, true};
        s.trial = true;
        s.next_write = 0;
        return 0;
    }
    uint64_t node = 0, remote = 0;
    if ((argc != 5 && argc != 6) || !number(argv[3], node) || !IsOperationalNodeId(node) ||
        !number(argv[4], remote) || remote >= kInvalidEndpointId)
        return 1;
    uint64_t index = 0;
    if (argc == 6) {
        if (!number(argv[5], index) || index == 0 || index > kMaxValidFabricIndex)
            return 1;
    } else if (fabrics.FabricCount() == 1)
        index = fabrics.begin()->GetFabricIndex();
    else {
        std::printf("Use trv_room SLOT fabrics and specify the sensor's fabric index\n");
        return 1;
    }
    auto *f = fabrics.FindFabricWithIndex(static_cast<FabricIndex>(index));
    if (!f || node == f->GetNodeId())
        return 1;
    Source src{ScopedNodeId(node, f->GetFabricIndex()), static_cast<EndpointId>(remote)};
    if (job.active || s.restore || s.writing)
        return 1;
    if (!std::strcmp(op, "peek")) {
        job.start(i, src, ReadMode::peek);
        return 0;
    }
    if (!std::strcmp(op, "once") && !binding && !ambiguous && !s.sample.deci_c && !s.owned) {
        ++generation[i];
        job.start(i, src, ReadMode::once);
        return 0;
    }
    return 1;
}
} // namespace
bool room_request_current(size_t slot, const RoomRequest &r) {
    return slot < count && generation[slot] == r.generation && now_ms() < r.expires_ms;
}
void room_rpc_finished(size_t i, const RoomRequest &r, int result) {
    auto &receipt = receipts[i];
    receipt.clear = !r.deci_c;
    receipt.generation = r.generation;
    receipt.result.store(result);
}
void service_room_source(size_t i, uint16_t ep, const bridge::EnrollmentId &id, uint64_t now) {
    auto &s = slots[i];
    if (!s.initialized) {
        s.ep = ep;
        if (owner_record(i, id, std::nullopt, s.owned) != ESP_OK)
            return;
        s.restore = s.owned;
        s.initialized = true;
    }
    auto &receipt = receipts[i];
    if (s.writing) {
        const int rc = receipt.result.exchange(waiting);
        if (rc != waiting) {
            s.writing = false;
            s.last_ble = rc;
            if (rc == 0 && receipt.clear) {
                s.restore = owner_record(i, id, false, s.owned) != ESP_OK;
            }
            if (!receipt.clear) {
                if (owner_record(i, id, std::nullopt, s.owned) != ESP_OK) {
                    s.owned = true;
                    s.restore = true;
                }
                if (rc != 0 && receipt.generation == generation[i]) {
                    invalidate(i);
                    s.next_read = now + refresh_ms;
                }
                if (!s.sample.deci_c && s.owned)
                    s.restore = true;
            }
            s.next_write = now + (rc ? 30000 : refresh_ms);
            if (s.restore && !receipt.clear)
                s.next_write = 0;
            if (rc == 0 && s.sample.pending)
                s.next_write = 0;
        }
    }
    const auto source = selected(ep);
    if (source != s.bound) {
        invalidate(i);
        s.bound = source;
    }
    if (s.sample.expired(now))
        invalidate(i);
    if (source && !reads[i].active && !s.restore && now >= s.next_read) {
        s.next_read = now + refresh_ms;
        reads[i].start(i, *source, ReadMode::bound);
    }
    const auto pending = s.sample.next(now);
    if (s.writing || now < s.next_write || (!s.restore && !pending))
        return;
    RoomRequest r{s.restore ? std::nullopt : pending, s.restore ? now + 60000 : s.sample.expires_ms,
                  generation[i], !s.restore && s.trial, s.owned};
    if (queue_room_rpc(i, id, r)) {
        if (!s.restore)
            s.sample.pending = false;
        s.writing = true;
    } else
        s.next_write = now + 1500;
}
bool room_may_forget(size_t i, const bridge::EnrollmentId &id) {
    bool owned = false;
    return owner_record(i, id, std::nullopt, owned) == ESP_OK && !owned;
}
bool mark_room_owned(size_t i, const bridge::EnrollmentId &id) {
    bool owned = false;
    return owner_record(i, id, true, owned) == ESP_OK;
}
void reset_room_source(size_t i) {
    ++generation[i];
    slots[i] = {};
    receipts[i].result = waiting;
}
void register_room_console() {
    esp_console_cmd_t cmd{};
    cmd.command = "trv_room";
    cmd.help = "trv_room SLOT status|fabrics|internal|test DECI_C|peek NODE ENDPOINT [FABRIC]|once NODE "
               "ENDPOINT [FABRIC]";
    cmd.func = command;
    ESP_ERROR_CHECK(esp_console_cmd_register(&cmd));
}
