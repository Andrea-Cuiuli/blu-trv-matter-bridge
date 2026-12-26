// SPDX-License-Identifier: Apache-2.0
#include "matter_trv_position.h"
#include "bridge/trv_package.hpp"
#include "bridge/trv_readback.hpp"
#include "enrollment_actions.h"
#include "physical_battery.h"
#include "physical_thermostat.h"
#include "room_source.h"
#include "trv_binding_store.h"
#include "trv_gatt_probe.h"
#include "trv_update.h"
#include "trv_valve_cluster.h"
#include <app/clusters/valve-configuration-and-control-server/CodegenIntegration.h>
#include <app/reporting/reporting.h>
#include <clusters/ValveConfigurationAndControl/Commands.h>
#include <cstdio>
#include <cstring>
#include <data_model_provider/clusters/temperature_measurement/integration.h>
#include <data_model_provider/esp_matter_data_model_provider.h>
#include <esp_log.h>
#include <esp_matter.h>
#include <esp_matter_client.h>
#include <esp_matter_mem.h>
#include <esp_timer.h>
#include <nvs.h>
#include <type_traits>

namespace {
using namespace esp_matter;
using namespace chip::app::Clusters;

constexpr size_t capacity = bridge::Enrollment::capacity;
constexpr uint64_t poll_ms = 300000;
constexpr uint64_t stale_ms = poll_ms * 2 + 30000;
enum class CalibrationReceipt { none, awaiting_read, verified, failed, uncertain, queued };
struct Feed {
    CalibrationReceipt calibration_receipt = CalibrationReceipt::none;
    std::optional<bridge::EnrollmentId> binding;
    bridge::PositionObservation sample;
    bridge::TrvSensorObservation sensors;
    bridge::TrvHealth health;
    bridge::TrvHealth settings; // Optional registers read only during scheduled polls.
    bridge::TrvFirmware firmware{};
    std::optional<bridge::TrvClimate> climate;
    uint64_t climate_ms = 0;
    uint64_t calibration_read_due = 0;
    uint64_t sensor_attempt_ms = 0;
    int8_t link_rssi = bridge::ble_rssi_unavailable;
    uint32_t completions = 0;
    bridge::PositionReceipt receipt;
};
std::array<Feed, capacity> feeds;
portMUX_TYPE feed_lock = portMUX_INITIALIZER_UNLOCKED;
struct Published {
    uint16_t update_action = 0;
    uint16_t ep = chip::kInvalidEndpointId;
    bridge::EnrollmentId identity{};
    bool reachable = false;
    std::optional<uint8_t> last_level;
    std::optional<int16_t> temperature;
    std::optional<uint8_t> battery;
    bridge::TrvFirmware firmware{};
    uint64_t next_poll = 0;
    uint64_t last_publish = 0;
    PositionRejections blocked;
    uint32_t reachability_losses = 0;
};
std::array<Published, capacity> devices;
trv_staging::Package staged;
Feed get_feed(size_t slot);
using namespace chip::app;
namespace Valve = ValveConfigurationAndControl;
using chip::Protocols::InteractionModel::Status;

// Each registered server belongs to one enrolled valve. The SDK implements the
// standard attribute metadata and confirmed state. Pending commands live in RAM.
class PhysicalValve final : public TrvValveCluster {
  public:
    PhysicalValve(uint16_t ep, size_t slot) : TrvValveCluster(ep, nullptr), slot_(slot) {}

    std::optional<DataModel::ActionReturnStatus> InvokeCommand(const DataModel::InvokeRequest &request,
                                                               chip::TLV::TLVReader &input,
                                                               CommandHandler *) override {
        uint8_t target = 0;
        if (request.path.mCommandId == Valve::Commands::Open::Id) {
            Valve::Commands::Open::DecodableType args;
            ReturnErrorOnFailure(args.Decode(input));
            if (args.openDuration.HasValue() && !args.openDuration.Value().IsNull())
                return Status::ConstraintError;
            target = args.targetLevel.ValueOr(100);
            if (target == 0 || target > 100)
                return Status::ConstraintError;
        } else if (request.path.mCommandId == Valve::Commands::Close::Id) {
            Valve::Commands::Close::DecodableType args;
            ReturnErrorOnFailure(args.Decode(input));
        } else {
            return Status::UnsupportedCommand;
        }
        auto &d = devices[slot_];
        auto feed = get_feed(slot_);
        const uint64_t now = esp_timer_get_time() / 1000;
        const auto level = feed.sample.current(d.identity, now, stale_ms);
        CommandAdmission admission;
        if (!level || feed.binding != d.identity || !d.reachable)
            admission = CommandAdmission::unavailable;
        else if (feed.health.general_valve_fault(now, stale_ms).value_or(false))
            admission = CommandAdmission::valve_fault;
        else if (pending_.duplicate_close(target, feed.completions))
            return Status::Success; // The same Close is in flight. No second write or deadline extension.
        else if (pending_.target)
            admission = CommandAdmission::pending;
        else
            admission = queue_matter_position(slot_, d.identity, *level, target);
        if (admission != CommandAdmission::accepted) {
            d.blocked.record(admission, target, now);
            if (admission == CommandAdmission::unavailable)
                return Status::InvalidInState;
            if (admission == CommandAdmission::valve_fault)
                return chip::Protocols::InteractionModel::ClusterStatusCode::ClusterSpecificFailure(
                    Valve::StatusCodeEnum::kFailureDueToFault);
            return Status::Busy;
        }
        pending_.started_at = feed.completions;
        set_pending(target);
        return Status::Success;
    }

    DataModel::ActionReturnStatus ReadAttribute(const DataModel::ReadAttributeRequest &request,
                                                AttributeValueEncoder &encoder) override {
        switch (request.path.mAttributeId) {
        case Valve::Attributes::TargetLevel::Id:
            return pending_.target ? encoder.Encode(*pending_.target) : encoder.EncodeNull();
        case Valve::Attributes::TargetState::Id:
            return pending_.target ? encoder.Encode(*pending_.target ? Valve::ValveStateEnum::kOpen
                                                                     : Valve::ValveStateEnum::kClosed)
                                   : encoder.EncodeNull();
        case Valve::Attributes::CurrentState::Id:
            if (pending_.target)
                return encoder.Encode(Valve::ValveStateEnum::kTransitioning);
            [[fallthrough]];
        case Valve::Attributes::CurrentLevel::Id:
            if (pending_.target || !devices[slot_].last_level)
                return encoder.EncodeNull();
            break;
        case Valve::Attributes::DefaultOpenDuration::Id:
            return encoder.EncodeNull();
        }
        return TrvValveCluster::ReadAttribute(request, encoder);
    }

    DataModel::ActionReturnStatus WriteAttribute(const DataModel::WriteAttributeRequest &request,
                                                 AttributeValueDecoder &decoder) override {
        if (request.path.mAttributeId == Valve::Attributes::DefaultOpenDuration::Id) {
            DataModel::Nullable<uint32_t> duration;
            ReturnErrorOnFailure(decoder.Decode(duration));
            return duration.IsNull() ? Status::Success : Status::ConstraintError;
        }
        return ValveConfigurationAndControlCluster::WriteAttribute(request, decoder);
    }

    void publish_level(std::optional<uint8_t> level) {
        auto &last = devices[slot_].last_level;
        if (last == level)
            return;
        const bool validity_changed = last.has_value() != level.has_value();
        last = level;
        if (level) {
            UpdateCurrentLevel(*level);
            UpdateCurrentState(*level ? Valve::ValveStateEnum::kOpen : Valve::ValveStateEnum::kClosed);
        }
        if (validity_changed) {
            NotifyAttributeChanged(Valve::Attributes::CurrentLevel::Id);
            NotifyAttributeChanged(Valve::Attributes::CurrentState::Id);
        }
    }
    void reconcile(const Feed &feed) {
        if (pending_.target &&
            (feed.binding != devices[slot_].identity || !pending_.active(feed.completions)))
            set_pending(std::nullopt);
    }
    bool pending() const { return pending_.target.has_value(); }

  private:
    size_t slot_;
    bridge::PendingPosition pending_;
    void set_pending(std::optional<uint8_t> value) {
        pending_.target = value;
        NotifyAttributeChanged(Valve::Attributes::CurrentLevel::Id);
        NotifyAttributeChanged(Valve::Attributes::TargetLevel::Id);
        NotifyAttributeChanged(Valve::Attributes::TargetState::Id);
        NotifyAttributeChanged(Valve::Attributes::CurrentState::Id);
    }
};

template <typename T> struct PhysicalServer {
    LazyRegisteredServerCluster<T> instance;
    bool registered = false;
};
template <typename T> std::array<PhysicalServer<T>, capacity> physical_servers;
bool all_registered(size_t slot) {
    return physical_servers<PhysicalValve>[slot].registered &&
           physical_servers<PhysicalThermostat>[slot].registered &&
           physical_servers<PhysicalBattery>[slot].registered;
}
template <typename T> void start_cluster(uint16_t ep) {
    for (size_t i = 0; i < capacity; ++i) {
        auto &d = devices[i];
        if (d.ep != ep)
            continue;
        auto &[s, registered] = physical_servers<T>[i];
        if (registered)
            return;
        if (!s.IsConstructed()) {
            if constexpr (std::is_same_v<T, PhysicalThermostat>)
                s.Create(ep, i, d.identity);
            else if constexpr (std::is_same_v<T, PhysicalValve>)
                s.Create(ep, i);
            else
                s.Create(ep);
        }
        registered =
            data_model::provider::get_instance().registry().Register(s.Registration()) == CHIP_NO_ERROR;
        if (!registered)
            s.Destroy();
        return;
    }
}
template <typename T> void stop_cluster(uint16_t ep, ClusterShutdownType reason) {
    for (size_t i = 0; i < capacity; ++i) {
        auto &d = devices[i];
        auto &[s, registered] = physical_servers<T>[i];
        if (d.ep != ep || !s.IsConstructed())
            continue;
        if (registered) {
            if (data_model::provider::get_instance().registry().Unregister(&s.Cluster(), reason) !=
                CHIP_NO_ERROR) {
                ESP_LOGE("bridge", "Could not unregister cluster on physical endpoint %u", unsigned(ep));
                return;
            }
            registered = false;
        }
        if (reason == ClusterShutdownType::kPermanentRemove)
            s.Destroy();
        return;
    }
}
template <typename T> bool remove_server(size_t slot, uint16_t ep) {
    auto &s = physical_servers<T>[slot].instance;
    if (s.IsConstructed())
        stop_cluster<T>(ep, ClusterShutdownType::kPermanentRemove);
    return !s.IsConstructed();
}
constexpr size_t record_size = 2 + bridge::EnrollmentId{}.size();
using EndpointRecord = std::array<uint8_t, record_size>;
struct NvsCloser {
    nvs_handle_t h;
    ~NvsCloser() { nvs_close(h); }
};

bool add_physical_sensors(endpoint_t *ep) {
    cluster::temperature_measurement::config_t temperature{};
    cluster::power_source::config_t battery{};
    battery.features.battery.bat_replaceability =
        uint8_t(PowerSource::BatReplaceabilityEnum::kUserReplaceable);
    battery.features.replaceable.bat_quantity = 2;
    std::snprintf(battery.features.replaceable.bat_replacement_description,
                  sizeof(battery.features.replaceable.bat_replacement_description), "AA 1.5 V");
    battery.feature_flags = cluster::power_source::feature::battery::get_id() |
                            cluster::power_source::feature::replaceable::get_id();
    auto *power = cluster::power_source::create(ep, &battery, CLUSTER_FLAG_SERVER);
    static bool initialized_binding = false;
    const bool needs_binding_init =
        !initialized_binding &&
        endpoint::get_cluster_count(chip::kInvalidEndpointId, Binding::Id, CLUSTER_FLAG_SERVER) == 0;
    bool ready =
        power &&
        cluster::power_source::attribute::create_bat_percent_remaining(power, nullable<uint8_t>(), 0, 200) &&
        cluster::temperature_measurement::create(ep, &temperature,
                                                 CLUSTER_FLAG_SERVER | CLUSTER_FLAG_CLIENT) &&
        cluster::get(ep, Binding::Id);
    if (ready) {
        if (needs_binding_init)
            client::binding_manager_init();
        initialized_binding = true;
    }
    return ready;
}

std::array<char, 33> enrollment_uid(const bridge::EnrollmentId &id) {
    std::array<char, 2 * bridge::EnrollmentId{}.size() + 1> text{};
    for (size_t i = 0; i < id.size(); ++i)
        std::snprintf(text.data() + 2 * i, 3, "%02x", unsigned(id[i]));
    return text;
}

bool matches_enrollment_uid(uint16_t ep, const std::array<char, 33> &expected) {
    // Read through the Matter data-model provider, as a controller would.
    esp_matter_attr_val_t value{};
    if (attribute::get_val(ep, BridgedDeviceBasicInformation::Id,
                           BridgedDeviceBasicInformation::Attributes::UniqueID::Id, &value) != ESP_OK ||
        value.type != ESP_MATTER_VAL_TYPE_CHAR_STRING)
        return false;
    const bool matches = value.val.a.b && value.val.a.s == expected.size() - 1 &&
                         std::memcmp(value.val.a.b, expected.data(), value.val.a.s) == 0;
    esp_matter_mem_free(value.val.a.b);
    return matches;
}

esp_err_t create_endpoint(size_t slot, const bridge::EnrollmentId &id) {
    // Store the SDK-assigned endpoint id together with the physical enrollment
    // identity. A mismatched or damaged record must never alias another valve.
    nvs_handle_t nvs;
    esp_err_t err = nvs_open_from_partition("bridge_store", "matter_trv_v1", NVS_READWRITE, &nvs);
    if (err != ESP_OK)
        return err;
    NvsCloser close{nvs};
    const char key[] = {'s', char('0' + slot), 0};
    EndpointRecord record{};
    size_t size = record.size();
    err = nvs_get_blob(nvs, key, record.data(), &size);
    const bool first = err == ESP_ERR_NVS_NOT_FOUND;
    if (!first && err != ESP_OK)
        return err;
    const uint16_t saved = uint16_t(record[0] | (uint16_t(record[1]) << 8));
    if (!first && (size != record.size() || std::memcmp(record.data() + 2, id.data(), id.size()) ||
                   saved < 10 || saved == chip::kInvalidEndpointId))
        return ESP_ERR_INVALID_STATE;
    auto *node = node::get();
    endpoint::bridged_node::config_t bc;
    bc.bridged_device_basic_information.reachable = false;
    // The SDK creates UniqueID inside both create and resume. A later
    // create_unique_id call returns the existing attribute without changing it.
    const auto uid = enrollment_uid(id);
    static_assert(sizeof(bc.bridged_device_basic_information.unique_id) == uid.size());
    std::memcpy(bc.bridged_device_basic_information.unique_id, uid.data(), uid.size());
    auto *ep = first ? endpoint::bridged_node::create(node, &bc, ENDPOINT_FLAG_NONE, nullptr)
                     : endpoint::bridged_node::resume(node, &bc, ENDPOINT_FLAG_NONE, saved, nullptr);
    if (!ep)
        return ESP_FAIL;
    const auto number = endpoint::get_id(ep);
    endpoint::thermostat::config_t tc;
    tc.thermostat.control_sequence_of_operation = 2;
    tc.thermostat.feature_flags = cluster::thermostat::feature::heating::get_id();
    endpoint::water_valve::config_t vc;
    cluster::valve_configuration_and_control::feature::level::config_t level;
    char label[24];
    std::snprintf(label, sizeof(label), "Shelly BLU TRV %u", unsigned(slot + 1));
    auto *basic = cluster::get(ep, BridgedDeviceBasicInformation::Id);
    bool ready =
        number >= 10 && basic &&
        cluster::bridged_device_basic_information::attribute::create_node_label(basic, label,
                                                                                std::strlen(label)) &&
        endpoint::water_valve::add(ep, &vc) == ESP_OK && add_trv_valve_fault(cluster::get(ep, Valve::Id)) &&
        endpoint::thermostat::add(ep, &tc) == ESP_OK && add_physical_sensors(ep) &&
        cluster::valve_configuration_and_control::feature::level::add(
            cluster::get(ep, ValveConfigurationAndControl::Id), &level) == ESP_OK &&
        endpoint::set_parent_endpoint(ep, endpoint::get(1)) == ESP_OK;
    if (!ready ||
        cluster::set_init_and_shutdown_callbacks(cluster::get(ep, Valve::Id), start_cluster<PhysicalValve>,
                                                 stop_cluster<PhysicalValve>) != ESP_OK ||
        cluster::set_init_and_shutdown_callbacks(cluster::get(ep, Thermostat::Id),
                                                 start_cluster<PhysicalThermostat>,
                                                 stop_cluster<PhysicalThermostat>) != ESP_OK ||
        cluster::set_init_and_shutdown_callbacks(cluster::get(ep, PowerSource::Id),
                                                 start_cluster<PhysicalBattery>,
                                                 stop_cluster<PhysicalBattery>) != ESP_OK) {
        endpoint::destroy(node, ep);
        return ESP_FAIL;
    }
    if (first) {
        record[0] = uint8_t(number);
        record[1] = uint8_t(number >> 8);
        std::memcpy(record.data() + 2, id.data(), id.size());
        err = nvs_set_blob(nvs, key, record.data(), record.size());
        if (err == ESP_OK)
            err = nvs_commit(nvs);
        if (err != ESP_OK) {
            endpoint::destroy(node, ep);
            return err;
        }
    }
    // On the Matter task: command dispatch cannot interleave with creation.
    devices[slot].identity = id;
    devices[slot].ep = number;
    err = endpoint::enable(ep);
    if (err != ESP_OK || !all_registered(slot) || !matches_enrollment_uid(number, uid)) {
        endpoint::destroy(node, ep);
        devices[slot] = {};
        return ESP_FAIL;
    }
    notify_trv_actions_changed();
    return ESP_OK;
}
Feed get_feed(size_t slot) {
    portENTER_CRITICAL(&feed_lock);
    auto copy = feeds[slot];
    portEXIT_CRITICAL(&feed_lock);
    return copy;
}
} // namespace
void initialize_position_bindings() {
    bridge::Enrollment table;
    if (auto err = load_trv_bindings(table); err != ESP_OK) {
        ESP_LOGE("position", "Enrollment storage unavailable: %s", esp_err_to_name(err));
        return;
    }
    for (size_t i = 0; i < capacity; ++i)
        if (table.slots[i].state == bridge::EnrollmentState::verified)
            feeds[i].binding = table.slots[i].identity;
}
void enroll_trv_position(size_t slot, const bridge::EnrollmentId &id) {
    portENTER_CRITICAL(&feed_lock);
    feeds[slot].binding = id; // Next poll must independently confirm reachability.
    portEXIT_CRITICAL(&feed_lock);
}
void observe_trv_position(size_t slot, const bridge::EnrollmentId &id, uint8_t percent, uint64_t now_ms) {
    if (slot >= capacity || percent > 100)
        return;
    portENTER_CRITICAL(&feed_lock);
    feeds[slot].binding = id;
    feeds[slot].sample.observe(id, now_ms, percent);
    portEXIT_CRITICAL(&feed_lock);
}
void observe_trv_climate(size_t slot, const bridge::EnrollmentId &id,
                         std::optional<bridge::TrvClimate> state) {
    const uint64_t now = esp_timer_get_time() / 1000;
    portENTER_CRITICAL(&feed_lock);
    auto &f = feeds[slot];
    if (f.binding == id) {
        f.climate = state;
        f.climate_ms = now;
    }
    portEXIT_CRITICAL(&feed_lock);
}
void observe_trv_firmware(size_t slot, const bridge::EnrollmentId &id, const bridge::TrvFirmware &value) {
    if (slot >= capacity)
        return;
    trv_update::firmware_observed(slot, id, value.data());
    portENTER_CRITICAL(&feed_lock);
    if (feeds[slot].binding == id)
        feeds[slot].firmware = value;
    portEXIT_CRITICAL(&feed_lock);
}
void observe_trv_health(size_t slot, const bridge::EnrollmentId &id, const bridge::TrvHealth &health,
                        bool poll) {
    portENTER_CRITICAL(&feed_lock);
    if (slot < capacity && feeds[slot].binding == id &&
        health.observed_ms >= feeds[slot].calibration_read_due) {
        feeds[slot].health = health;
        if (poll)
            feeds[slot].settings = health;
        if (feeds[slot].calibration_read_due && health.calibration && health.errors) {
            if (feeds[slot].calibration_receipt == CalibrationReceipt::awaiting_read)
                feeds[slot].calibration_receipt = *health.calibration == 1 && (*health.errors & 1) == 0
                                                      ? CalibrationReceipt::verified
                                                      : CalibrationReceipt::failed;
            feeds[slot].calibration_read_due = 0;
        }
    }
    portEXIT_CRITICAL(&feed_lock);
}
void record_trv_sensor_read(size_t slot, const bridge::EnrollmentId &id,
                            std::optional<bridge::TrvSensorSample> sample, int8_t link_rssi) {
    if (slot >= capacity)
        return;
    const uint64_t now = esp_timer_get_time() / 1000;
    portENTER_CRITICAL(&feed_lock);
    auto &feed = feeds[slot];
    if (feed.binding == id) {
        feed.sensor_attempt_ms = now;
        feed.link_rssi = link_rssi;
        if (sample)
            feed.sensors.observe(*sample, now);
    }
    portEXIT_CRITICAL(&feed_lock);
}
void expire_trv_position_sample(size_t slot, const bridge::EnrollmentId &id, bool submitted) {
    const uint64_t now = esp_timer_get_time() / 1000;
    portENTER_CRITICAL(&feed_lock);
    if (feeds[slot].binding == id)
        feeds[slot].sample.invalidate_level(now, submitted);
    portEXIT_CRITICAL(&feed_lock);
}
void finish_matter_position(size_t slot, const bridge::EnrollmentId &id, bridge::PositionReceipt receipt) {
    portENTER_CRITICAL(&feed_lock);
    if (feeds[slot].binding == id) {
        ++feeds[slot].completions;
        feeds[slot].receipt = receipt;
    }
    portEXIT_CRITICAL(&feed_lock);
}
void invalidate_trv_position(size_t slot) {
    portENTER_CRITICAL(&feed_lock);
    feeds[slot] = {};
    portEXIT_CRITICAL(&feed_lock);
}
esp_err_t remove_trv_endpoint(size_t slot, const bridge::EnrollmentId &id) {
    if (slot >= capacity)
        return ESP_ERR_INVALID_ARG;
    // Called by the USB task with downstream operations excluded. Serialize
    // the endpoint record, the live server and PartsList updates with Matter.
    esp_matter::lock::ScopedChipStackLock lock(portMAX_DELAY);
    auto &d = devices[slot];
    if (d.ep != chip::kInvalidEndpointId && d.identity != id)
        return ESP_ERR_INVALID_STATE;
    nvs_handle_t nvs;
    auto err = nvs_open_from_partition("bridge_store", "matter_trv_v1", NVS_READWRITE, &nvs);
    if (err != ESP_OK)
        return err;
    NvsCloser close{nvs};
    const char key[] = {'s', char('0' + slot), 0};
    EndpointRecord record{};
    size_t size = record.size();
    err = nvs_get_blob(nvs, key, record.data(), &size);
    const bool has_record = err == ESP_OK;
    if (has_record) {
        const uint16_t saved = uint16_t(record[0] | (uint16_t(record[1]) << 8));
        if (size != record.size() || std::memcmp(record.data() + 2, id.data(), id.size()) || saved < 10 ||
            saved == chip::kInvalidEndpointId || (d.ep != saved && endpoint::get(saved)))
            return ESP_ERR_INVALID_STATE;
        if (d.ep != chip::kInvalidEndpointId && d.ep != saved)
            return ESP_ERR_INVALID_STATE;
    } else if (err != ESP_ERR_NVS_NOT_FOUND) {
        return err;
    }
    reset_room_source(slot);
    invalidate_trv_position(slot);
    if (d.ep != chip::kInvalidEndpointId) {
        if (auto *ep = endpoint::get(d.ep)) {
            if (auto rc = endpoint::destroy(node::get(), ep); rc != ESP_OK)
                return rc;
        }
        if (!remove_server<PhysicalBattery>(slot, d.ep) || !remove_server<PhysicalThermostat>(slot, d.ep) ||
            !remove_server<PhysicalValve>(slot, d.ep))
            return ESP_ERR_INVALID_STATE;
    }
    d = {};
    notify_trv_actions_changed();
    if (!has_record)
        return ESP_OK; // pending enrollment, or cleanup resumed after record deletion
    err = nvs_erase_key(nvs, key);
    return err == ESP_OK ? nvs_commit(nvs) : err;
}
namespace {
void publish_firmware(Published &d, bridge::TrvFirmware version) {
    if (!version[0] || version == d.firmware)
        return;
    namespace Info = BridgedDeviceBasicInformation;
    const auto length = std::strlen(version.data());
    if (!d.firmware[0]) {
        auto *basic = cluster::get(d.ep, Info::Id);
        if (!cluster::bridged_device_basic_information::attribute::create_software_version_string(
                basic, version.data(), length))
            return;
        MatterReportingAttributeChangeCallback(d.ep, Info::Id, Info::Attributes::AttributeList::Id);
        MatterReportingAttributeChangeCallback(d.ep, Info::Id, Info::Attributes::SoftwareVersionString::Id);
    } else {
        auto value = esp_matter_char_str(version.data(), length);
        if (attribute::update(d.ep, Info::Id, Info::Attributes::SoftwareVersionString::Id, &value) != ESP_OK)
            return;
    }
    d.firmware = version;
}
void publish_sensors(Published &d, PhysicalBattery &power, const bridge::TrvSensorSample *sample) {
    const auto temperature = sample ? std::optional<int16_t>(sample->measured_centi_c) : std::nullopt;
    if (temperature != d.temperature) {
        DataModel::Nullable<int16_t> value;
        if (temperature)
            value.SetNonNull(*temperature);
        if (TemperatureMeasurement::SetMeasuredValue(d.ep, value) == CHIP_NO_ERROR)
            d.temperature = temperature;
    }
    const auto battery = sample ? std::optional<uint8_t>(sample->battery_percent) : std::nullopt;
    if (battery != d.battery) {
        DataModel::Nullable<uint8_t> value;
        if (battery)
            value.SetNonNull(*battery * 2);
        if (power.SetBatPercentRemaining(value) == CHIP_NO_ERROR)
            d.battery = battery;
    }
}
} // namespace
namespace {
// Action IDs must survive stale controller requests across reboot, re-enrollment and release changes.
// Exhaustion disables new actions. A factory reset removes both NVS and the commissioned fabric.
uint16_t allocate_update_action() {
    nvs_handle_t handle;
    if (nvs_open("trv_ota", NVS_READWRITE, &handle) != ESP_OK)
        return 0;
    uint16_t last = 0;
    auto err = nvs_get_u16(handle, "action", &last);
    if (err == ESP_ERR_NVS_NOT_FOUND)
        last = 0x7fff;
    else if (err != ESP_OK || last < 0x8000)
        last = 0xffff;
    uint16_t id = 0;
    if (last < 0xfffe && nvs_set_u16(handle, "action", last + 1) == ESP_OK && nvs_commit(handle) == ESP_OK)
        id = last + 1;
    nvs_close(handle);
    return id;
}
void refresh_staging() {
    bool reachable = false;
    for (size_t i = 0; i < capacity; ++i) {
        const auto &d = devices[i];
        if (d.ep == chip::kInvalidEndpointId)
            continue;
        const auto feed = get_feed(i);
        reachable |= feed.binding == d.identity &&
                     feed.sample.current(d.identity, esp_timer_get_time() / 1000, stale_ms).has_value();
        const auto state = trv_update::status(i, d.identity).state;
        if (state >= trv_update::State::checking && state <= trv_update::State::confirming)
            return;
    }
    if (reachable && !trv_gatt_probe_active())
        trv_staging::poll();
    auto package = trv_staging::current();
    if (staged != package) {
        staged = package;
        for (auto &d : devices)
            d.update_action = 0;
        notify_trv_actions_changed();
    }
}
} // namespace
bool open_trv_staging() {
    bool reachable = false;
    for (size_t i = 0; i < capacity; ++i) {
        if (devices[i].ep == chip::kInvalidEndpointId)
            continue;
        const auto state = trv_update::status(i, devices[i].identity).state;
        if (state >= trv_update::State::checking && state <= trv_update::State::confirming)
            return false;
        reachable |= devices[i].reachable;
    }
    return reachable && trv_staging::open_local(allocate_update_action);
}
void publish_trv_positions() {
    static uint16_t approval = 0;
    const auto next = trv_staging::approval_action();
    if (approval != next) {
        approval = next;
        notify_trv_actions_changed();
    }
    refresh_staging();
    for (size_t i = 0; i < capacity; ++i) {
        auto &d = devices[i];
        const auto feed = get_feed(i);
        // BLE can publish a newer observation while the Matter task is running.
        const uint64_t now = esp_timer_get_time() / 1000;
        if (d.ep == chip::kInvalidEndpointId) {
            if (!feed.binding || now < d.next_poll)
                continue;
            if (auto err = create_endpoint(i, *feed.binding); err != ESP_OK) {
                ESP_LOGE("position", "slot=%u endpoint creation failed: %s", unsigned(i),
                         esp_err_to_name(err));
                d.next_poll = now + 60000;
                continue;
            }
        }
        if (!all_registered(i))
            continue;
        auto &server = physical_servers<PhysicalValve>[i].instance.Cluster();
        server.reconcile(feed);
        const bool bound = feed.binding && *feed.binding == d.identity;
        if (bound) {
            service_room_source(i, d.ep, d.identity, now);
            publish_firmware(d, feed.firmware);
            if (staged && !d.update_action &&
                bridge::newer_trv_release(staged->build.data(), d.firmware.data())) {
                const auto action = allocate_update_action();
                d.update_action = action ? action : 0xffff;
                notify_trv_actions_changed();
            }
        }
        const auto level = bound ? feed.sample.current(d.identity, now, stale_ms) : std::nullopt;
        const bool reachable = bound && feed.sample.recent_contact(d.identity, now, stale_ms);
        // A failed command must not take the thermostat and its sensors offline.
        // Request a new read once on loss of the level, then use normal backoff.
        if (reachable && d.last_level && !level)
            d.next_poll = now + 2000;
        server.publish_level(level);
        server.publish_fault(reachable ? feed.health.general_valve_fault(now, stale_ms) : std::nullopt);
        auto &power = physical_servers<PhysicalBattery>[i].instance.Cluster();
        power.publish_alarm(reachable ? feed.health.battery_low(now, stale_ms) : std::nullopt);
        publish_sensors(d, power,
                        reachable && feed.sensors.fresh(now, stale_ms) ? &*feed.sensors.sample : nullptr);
        const auto climate = reachable && now - feed.climate_ms < stale_ms ? feed.climate : std::nullopt;
        const auto external = reachable && feed.sensors.fresh(now, stale_ms)
                                  ? feed.sensors.sample->external_deci_c
                                  : std::nullopt;
        std::optional<int16_t> regulator_temperature = d.temperature;
        if (external) {
            const int centi = *external * 10;
            regulator_temperature =
                centi >= -27315 && centi <= INT16_MAX ? std::optional<int16_t>(centi) : std::nullopt;
        }
        physical_servers<PhysicalThermostat>[i].instance.Cluster().publish(
            climate, regulator_temperature,
            d.temperature ? std::optional<bool>(external.has_value()) : std::nullopt);
        if (level)
            d.last_publish = feed.sample.observed_ms;
        if (reachable != d.reachable) {
            LogErrorOnFailure(power.SetStatus(reachable ? PowerSource::PowerSourceStatusEnum::kActive
                                                        : PowerSource::PowerSourceStatusEnum::kUnspecified));
            auto v = esp_matter_bool(reachable);
            if (attribute::update(d.ep, BridgedDeviceBasicInformation::Id,
                                  BridgedDeviceBasicInformation::Attributes::Reachable::Id, &v) == ESP_OK) {
                d.reachable = reachable;
                if (!d.reachable)
                    ++d.reachability_losses;
            }
        }
        // Leave the BLE worker free for other TRVs while this motor settles.
        if (bound && now < feed.sample.read_after_ms)
            continue;
        if (bound && trv_update::status(i, d.identity).state == trv_update::State::confirming &&
            now >= d.next_poll) {
            d.next_poll = now + (queue_position_read(i, d.identity) ? 10000 : 2000);
        } else if (bound && feed.calibration_read_due && now >= feed.calibration_read_due &&
                   now >= d.next_poll) {
            d.next_poll = now + (queue_position_read(i, d.identity) ? 15000 : 2000);
        } else if (bound && now >= d.next_poll &&
                   (!level || now - feed.sample.observed_ms >= poll_ms || !feed.sensor_attempt_ms ||
                    now - feed.sensor_attempt_ms >= poll_ms || now - feed.climate_ms >= poll_ms)) {
            d.next_poll = now + (queue_position_read(i, d.identity) ? 60000 : 5000);
        }
    }
}
void show_trv_positions(uint64_t now) {
    for (size_t i = 0; i < capacity; ++i) {
        const auto &d = devices[i];
        const auto feed = get_feed(i);
        if (d.ep != chip::kInvalidEndpointId) {
            std::printf("Physical TRV slot=%u endpoint=%u reachable=%u confirmed_position=%d age_ms=%lld "
                        "blocked_commands=%lu matter_completed=%lu last_result=%d reachability_losses=%lu "
                        "identity_verified=%u\n",
                        unsigned(i), unsigned(d.ep), unsigned(d.reachable),
                        d.reachable && d.last_level ? int(*d.last_level) : -1,
                        d.last_publish ? static_cast<long long>(now - d.last_publish) : -1LL,
                        static_cast<unsigned long>(d.blocked.total()),
                        static_cast<unsigned long>(feed.completions),
                        feed.completions ? int(feed.receipt.result) : -1,
                        static_cast<unsigned long>(d.reachability_losses),
                        unsigned(matches_enrollment_uid(d.ep, enrollment_uid(d.identity))));
            std::printf("Physical position blocks slot=%u endpoint=%u", unsigned(i), unsigned(d.ep));
            for (size_t reason = 1; reason < admission_names.size(); ++reason)
                std::printf(" %s=%lu", admission_names[reason],
                            static_cast<unsigned long>(d.blocked.counts[reason]));
            std::printf(" last=%s last_ms=%llu last_target=%d\n", admission_names[size_t(d.blocked.last)],
                        static_cast<unsigned long long>(d.blocked.last_ms), d.blocked.last_target);
            if (d.reachable && feed.climate && now >= feed.climate_ms && now - feed.climate_ms < stale_ms)
                std::printf(
                    "Physical thermostat slot=%u endpoint=%u target_centi_c=%d regulator=%u min=%d max=%d\n",
                    unsigned(i), unsigned(d.ep), feed.climate->target, unsigned(feed.climate->functions & 1),
                    feed.climate->minimum, feed.climate->maximum);
            if (d.firmware[0])
                std::printf("Physical firmware slot=%u endpoint=%u build=%s\n", unsigned(i), unsigned(d.ep),
                            d.firmware.data());
            auto rssi = bridge::current_ble_rssi(feed.link_rssi, feed.sensor_attempt_ms, now, stale_ms);
            std::printf("Physical BLE link slot=%u endpoint=%u ", unsigned(i), unsigned(d.ep));
            if (d.reachable && feed.binding == d.identity && rssi)
                std::printf("rssi_dbm=%d age_ms=%llu\n", int(*rssi),
                            static_cast<unsigned long long>(now - feed.sensor_attempt_ms));
            else
                std::printf("rssi_dbm=unknown\n");
            std::printf("Physical sensors slot=%u endpoint=%u", unsigned(i), unsigned(d.ep));
            if (d.temperature)
                std::printf(" measured_centi_c=%d", int(*d.temperature));
            if (d.battery)
                std::printf(" battery_percent=%u", unsigned(*d.battery));
            std::printf("\n");
            const auto low = physical_servers<PhysicalBattery>[i].registered
                                 ? physical_servers<PhysicalBattery>[i].instance.Cluster().battery_low()
                                 : std::nullopt;
            const bool fresh = d.reachable && feed.binding == d.identity && feed.health.fresh(now, stale_ms);
            const auto fault = physical_servers<PhysicalValve>[i].registered
                                   ? physical_servers<PhysicalValve>[i].instance.Cluster().general_fault()
                                   : std::nullopt;
            std::printf("Physical health slot=%u endpoint=%u calibrated=%d error_mask=%d battery_charge=%s "
                        "general_fault=%s\n",
                        unsigned(i), unsigned(d.ep), fresh ? feed.health.calibration.value_or(-1) : -1,
                        fresh ? feed.health.errors.value_or(-1) : -1,
                        !low ? "unknown" : (*low ? "critical" : "ok"),
                        !fault ? "unknown" : (*fault ? "active" : "clear"));
        }
    }
}

uint16_t physical_endpoint(size_t slot) { return devices[slot].ep; }

bool request_trv_calibration(uint16_t ep) {
    const uint64_t now = esp_timer_get_time() / 1000;
    for (size_t i = 0; i < capacity; ++i) {
        auto &d = devices[i];
        if (d.ep != ep || !d.reachable)
            continue;
        const auto f = get_feed(i);
        if (f.binding != d.identity || f.calibration_read_due ||
            !f.sample.current(d.identity, now, stale_ms) || !f.health.fresh(now, stale_ms) ||
            !f.health.errors || (*f.health.errors & ~1))
            return false;
        if (!queue_trv_maintenance(i, d.identity, TrvMaintenance::calibrate))
            return false;
        d.next_poll = now + 12000;
        return true;
    }
    return false;
}

void begin_calibration_observation(size_t slot, const bridge::EnrollmentId &id, uint64_t now) {
    portENTER_CRITICAL(&feed_lock);
    if (feeds[slot].binding == id) {
        feeds[slot].calibration_receipt = CalibrationReceipt::uncertain;
        feeds[slot].health = {};
        feeds[slot].calibration_read_due = now + 12000;
    }
    portEXIT_CRITICAL(&feed_lock);
}

void calibration_queued(size_t slot, const bridge::EnrollmentId &id) {
    portENTER_CRITICAL(&feed_lock);
    if (feeds[slot].binding == id)
        feeds[slot].calibration_receipt = CalibrationReceipt::queued;
    portEXIT_CRITICAL(&feed_lock);
}
bool waiting_for_calibration(size_t slot) {
    if (slot >= capacity)
        return false;
    const auto now = uint64_t(esp_timer_get_time() / 1000);
    portENTER_CRITICAL(&feed_lock);
    const bool waiting = now < feeds[slot].calibration_read_due;
    portEXIT_CRITICAL(&feed_lock);
    return waiting;
}
void finish_calibration_request(size_t slot, const bridge::EnrollmentId &id, bool submitted,
                                bool acknowledged) {
    portENTER_CRITICAL(&feed_lock);
    if (feeds[slot].binding == id)
        feeds[slot].calibration_receipt = acknowledged ? CalibrationReceipt::awaiting_read
                                          : submitted  ? CalibrationReceipt::uncertain
                                                       : CalibrationReceipt::failed;
    portEXIT_CRITICAL(&feed_lock);
}

size_t format_trv_diagnostics(char *buffer, size_t size) {
    const uint64_t now = esp_timer_get_time() / 1000;
    // Stable v3 order, shared with the manager's maintenance.py decoder.
    static constexpr const char *steps[] = {"waiting",   "queued",       "connecting",  "security",
                                            "services",  "reading",      "configuring", "binding",
                                            "local_key", "scanning",     "advertising", "link_busy",
                                            "ble_scan",  "ble_unsynced", "ble_busy",    "invalid"};
    size_t used = snprintf(buffer, size, "BLU TRV diagnostics v3\n");
    if (used >= size)
        return 0;
    for (size_t i = 0; i < capacity; ++i) {
        const auto &d = devices[i];
        if (d.ep == chip::kInvalidEndpointId)
            continue;
        const auto f = get_feed(i);
        const bool current =
            d.reachable && f.binding == d.identity && f.sample.recent_contact(d.identity, now, stale_ms);
        const bool health = current && f.health.fresh(now, stale_ms) && !f.calibration_read_due;
        const auto rssi = current ? bridge::current_ble_rssi(f.link_rssi, f.sensor_attempt_ms, now, stale_ms)
                                  : std::nullopt;
        const auto trace = trv_poll_trace(i, d.identity);
        const auto age =
            trace.observed_ms
                ? std::min<uint64_t>((now >= trace.observed_ms ? now - trace.observed_ms : 0) / 1000, 65535)
                : 0;
        unsigned step = 0;
        while (step + 1 < std::size(steps) && std::strcmp(steps[step], trace.step))
            ++step;
        auto &server = physical_servers<PhysicalValve>[i];
        const bool settled = current && f.sample.current(d.identity, now, stale_ms).has_value() &&
                             server.registered && !server.instance.Cluster().pending();
        const auto &settings = f.settings;
        const bool have_settings = health && settings.fresh(now, stale_ms);
        const auto &receipt = f.receipt;
        // Four 94-byte rows and the header fit the 400-byte diagnostic response.
        // TTLs round down. The hex suffix carries confirmed level/TTL, command
        // target/stage/result and the read-only minimum, boost and override flags.
        int n = snprintf(buffer + used, size - used,
                         "%u %s %d %d %d %u %u %u %u %d %u %02x%03x%02x%02x%04x%02x%x%x\n", unsigned(d.ep),
                         enrollment_uid(d.identity).data(), health ? f.health.calibration.value_or(-1) : -1,
                         health ? f.health.errors.value_or(-1) : -1,
                         int(rssi.value_or(bridge::ble_rssi_unavailable)),
                         health ? unsigned((stale_ms - (now - f.health.observed_ms)) / 1000) : 0,
                         rssi ? unsigned((stale_ms - (now - f.sensor_attempt_ms)) / 1000) : 0,
                         unsigned(f.calibration_receipt), step, trace.result, unsigned(age),
                         settled ? unsigned(*f.sample.position) : 255u,
                         settled ? unsigned((stale_ms - (now - f.sample.observed_ms)) / 1000) : 0,
                         unsigned(receipt.target), unsigned(receipt.stage), unsigned(receipt.result),
                         have_settings ? unsigned(settings.minimum_opening.value_or(255)) : 255u,
                         have_settings ? unsigned(settings.boost_active.value_or(15)) : 15u,
                         have_settings ? unsigned(settings.override_active.value_or(15)) : 15u);
        if (n < 0 || size_t(n) >= size - used)
            return 0;
        used += size_t(n);
    }
    return used;
}

bool trv_update_capable(size_t slot) {
    const auto &d = devices[slot];
    const auto f = get_feed(slot);
    return staged && d.ep >= 10 && d.ep < 0x7fff && f.binding == d.identity &&
           bridge::parse_trv_release(f.firmware.data()).has_value();
}
uint16_t trv_install_action(size_t slot, char *name, size_t size) {
    if (!trv_update_capable(slot) || !devices[slot].update_action || devices[slot].update_action == 0xffff ||
        !bridge::newer_trv_release(staged->build.data(), devices[slot].firmware.data()))
        return 0;
    auto label = bridge::parse_trv_release(staged->build.data())->label;
    snprintf(name, size, "Install TRV %.*s", int(label.size()), label.data());
    return devices[slot].update_action;
}
bool request_trv_update(size_t slot) {
    if (!trv_update_capable(slot))
        return false;
    auto &d = devices[slot];
    auto f = get_feed(slot);
    const uint64_t now = esp_timer_get_time() / 1000;
    const auto state = trv_update::status(slot, d.identity, staged->build.data()).state;
    if (!d.reachable || !f.sample.current(d.identity, now, stale_ms) || !f.health.fresh(now, stale_ms) ||
        !f.health.errors || *f.health.errors || f.calibration_read_due ||
        !bridge::newer_trv_release(staged->build.data(), f.firmware.data()) ||
        staged != trv_staging::current() || std::strcmp(trv_staging::state(), "ready") != 0 ||
        (state != trv_update::State::idle && state != trv_update::State::failed))
        return false;
    if (!queue_trv_firmware_update(slot, d.identity, staged, f.firmware))
        return false;
    d.next_poll = now;
    return true;
}
size_t format_trv_update_log(char *out, size_t size) {
    if (auto candidate = trv_staging::pending()) {
        const int n = snprintf(out, size, "BLU TRV OTA v3 local_verify %s %s %u\n", candidate->build.data(),
                               candidate->digest.data(), unsigned(trv_staging::approval_action()));
        return n > 0 && size_t(n) < size ? size_t(n) : 0;
    }
    size_t used = snprintf(out, size, "BLU TRV OTA v2 %s %s %s\n", trv_staging::state(),
                           staged ? staged->build.data() : "-", staged ? staged->digest.data() : "-");
    if (used >= size)
        return 0;
    for (size_t i = 0; i < capacity; ++i) {
        if (!trv_update_capable(i))
            continue;
        const auto &d = devices[i];
        const auto receipt = trv_update::status(i, d.identity, staged->build.data());
        char name[32];
        const int n = snprintf(out + used, size - used, "%u %s %u %u %u\n", unsigned(d.ep),
                               enrollment_uid(d.identity).data(), unsigned(receipt.state), receipt.percent,
                               unsigned(trv_install_action(i, name, sizeof(name))));
        if (n < 0 || size_t(n) >= size - used)
            return 0;
        used += n;
    }
    return used;
}
