// SPDX-License-Identifier: Apache-2.0
#include "enrollment_actions.h"
#include "ble_diagnostics.h"
#include "bridge/enrollment.hpp"
#include "matter_trv_position.h"
#include "trv_gatt_probe.h"
#include "trv_staging.h"
#include <access/AccessControl.h>
#include <app/AttributeValueEncoder.h>
#include <app/CommandHandler.h>
#include <app/server-cluster/AttributeListBuilder.h>
#include <app/server-cluster/DefaultServerCluster.h>
#include <app/server-cluster/ServerClusterInterfaceRegistry.h>
#include <clusters/Actions/Commands.h>
#include <clusters/Actions/Metadata.h>
#include <data_model_provider/esp_matter_data_model_provider.h>
#include <driver/gpio.h>
#include <esp_timer.h>

namespace {
using namespace chip;
using namespace chip::app;
namespace Act = Clusters::Actions;
using Status = Protocols::InteractionModel::Status;

constexpr EndpointId aggregator_ep = 1;
constexpr uint16_t valve_only = 1, regulated = 2;
constexpr uint16_t enrollment_list = 1;

// Both entry points and the BLE scheduler run on the Matter stack thread.
// The request is consumed once and expires even if the scanner was busy.
int64_t deadline = 0;
unsigned session = 0;
bool regulate = false;
bool request_window(bool mode) {
    if (deadline)
        return false;
    regulate = mode;
    deadline = esp_timer_get_time() / 1000 + 10000;
    return true;
}

class EnrollmentActions final : public DefaultServerCluster {
  public:
    EnrollmentActions() : DefaultServerCluster({aggregator_ep, Act::Id}) {}
    void changed() {
        NotifyAttributeChanged(Act::Attributes::ActionList::Id);
        NotifyAttributeChanged(Act::Attributes::EndpointLists::Id);
    }
    CHIP_ERROR Attributes(const ConcreteClusterPath &,
                          ReadOnlyBufferBuilder<DataModel::AttributeEntry> &out) override {
        static constexpr DataModel::AttributeEntry attrs[] = {Act::Attributes::ActionList::kMetadataEntry,
                                                              Act::Attributes::EndpointLists::kMetadataEntry};
        return AttributeListBuilder(out).Append(Span(attrs), {});
    }
    CHIP_ERROR AcceptedCommands(const ConcreteClusterPath &,
                                ReadOnlyBufferBuilder<DataModel::AcceptedCommandEntry> &out) override {
        static constexpr DataModel::AcceptedCommandEntry cmds[] = {
            Act::Commands::InstantAction::kMetadataEntry, Act::Commands::StartAction::kMetadataEntry};
        return out.ReferenceExisting(cmds);
    }
    DataModel::ActionReturnStatus ReadAttribute(const DataModel::ReadAttributeRequest &r,
                                                AttributeValueEncoder &out) override {
        switch (r.path.mAttributeId) {
        case Act::Attributes::ClusterRevision::Id:
            return out.Encode(Act::kRevision);
        case Act::Attributes::FeatureMap::Id:
            return out.Encode(uint32_t(0));
        case Act::Attributes::EndpointLists::Id:
            return out.EncodeList([](const auto &encoder) {
                Act::Structs::EndpointListStruct::Type list;
                list.endpointListID = enrollment_list;
                list.name = CharSpan::fromCharString("TRV bridge");
                list.type = Act::EndpointListTypeEnum::kOther;
                list.endpoints = DataModel::List<const EndpointId>(&aggregator_ep, 1);
                ReturnErrorOnFailure(encoder.Encode(list));
                for (size_t slot = 0; slot < bridge::Enrollment::capacity; ++slot) {
                    const auto ep = physical_endpoint(slot);
                    if (ep == kInvalidEndpointId)
                        continue;
                    list.endpointListID = ep;
                    list.name = CharSpan::fromCharString("Physical TRV");
                    list.endpoints = DataModel::List<const EndpointId>(&ep, 1);
                    ReturnErrorOnFailure(encoder.Encode(list));
                }
                return CHIP_NO_ERROR;
            });
        case Act::Attributes::ActionList::Id:
            return out.EncodeList([](const auto &encoder) {
                Act::Structs::ActionStruct::Type local;
                local.actionID = 3;
                local.name = CharSpan::fromCharString("Stage TRV firmware");
                local.type = Act::ActionTypeEnum::kOther;
                local.endpointListID = enrollment_list;
                local.supportedCommands.Set(Act::CommandBits::kStartAction);
                local.state = Act::ActionStateEnum::kInactive;
                ReturnErrorOnFailure(encoder.Encode(local));
                if (auto id = trv_staging::approval_action()) {
                    local.actionID = id;
                    local.name = CharSpan::fromCharString("Accept verified TRV firmware");
                    ReturnErrorOnFailure(encoder.Encode(local));
                }
                for (size_t n = 0; n < 2 + bridge::Enrollment::capacity; ++n) {
                    const auto id = n < 2 ? uint16_t(n + 1) : physical_endpoint(n - 2);
                    if (id == kInvalidEndpointId)
                        continue;
                    Act::Structs::ActionStruct::Type action;
                    action.actionID = id;
                    action.name = CharSpan::fromCharString(n >= 2             ? "Calibrate TRV"
                                                           : id == valve_only ? "Pair TRV (valve only)"
                                                                              : "Pair TRV (regulated)");
                    action.type = Act::ActionTypeEnum::kOther;
                    action.endpointListID = n < 2 ? enrollment_list : id;
                    action.supportedCommands.Set(Act::CommandBits::kInstantAction);
                    action.state = Act::ActionStateEnum::kInactive;
                    ReturnErrorOnFailure(encoder.Encode(action));
                    char name[32];
                    if (auto install = n < 2 ? 0 : trv_install_action(n - 2, name, sizeof(name))) {
                        action.actionID = install;
                        action.supportedCommands.ClearAll();
                        action.supportedCommands.Set(Act::CommandBits::kStartAction);
                        action.name = CharSpan::fromCharString(name);
                        ReturnErrorOnFailure(encoder.Encode(action));
                    }
                }
                return CHIP_NO_ERROR;
            });
        default:
            return Status::UnsupportedAttribute;
        }
    }
    std::optional<DataModel::ActionReturnStatus> InvokeCommand(const DataModel::InvokeRequest &r,
                                                               TLV::TLVReader &input,
                                                               CommandHandler *handler) override {
        using Command = Act::Commands::InstantAction::DecodableType;
        if (r.path.mCommandId != Act::Commands::InstantAction::Id &&
            r.path.mCommandId != Act::Commands::StartAction::Id)
            return Status::UnsupportedCommand;
        if (!handler)
            return Status::UnsupportedAccess;
        const auto subject = handler->GetSubjectDescriptor();
        const Access::RequestPath path{Act::Id, aggregator_ep, Access::RequestType::kCommandInvokeRequest,
                                       r.path.mCommandId};
        if (subject.authMode != Access::AuthMode::kCase ||
            Access::GetAccessControl().Check(subject, path, Access::Privilege::kAdminister) != CHIP_NO_ERROR)
            return Status::UnsupportedAccess;
        if (r.path.mCommandId == Act::Commands::StartAction::Id) {
            Act::Commands::StartAction::DecodableType args;
            ReturnErrorOnFailure(args.Decode(input));
            if (args.actionID == 3)
                return open_trv_staging() ? Status::Success : Status::Busy;
            if (trv_staging::approve(args.actionID))
                return Status::Success;
            char name[32];
            for (size_t slot = 0; args.actionID && slot < bridge::Enrollment::capacity; ++slot)
                if (trv_install_action(slot, name, sizeof(name)) == args.actionID)
                    return request_trv_update(slot) ? Status::Success : Status::InvalidInState;
            return Status::NotFound;
        }
        Command args;
        ReturnErrorOnFailure(args.Decode(input));
        if (args.actionID != valve_only && args.actionID != regulated) {
            for (size_t slot = 0; slot < bridge::Enrollment::capacity; ++slot)
                if (args.actionID != kInvalidEndpointId && args.actionID == physical_endpoint(slot))
                    return request_trv_calibration(args.actionID) ? Status::Success : Status::InvalidInState;
            return Status::NotFound;
        }
        return request_window(args.actionID == regulated) ? Status::Success : Status::Busy;
    }
};

LazyRegisteredServerCluster<EnrollmentActions> server;
void start(uint16_t) {
    if (!server.IsConstructed())
        server.Create();
    ESP_ERROR_CHECK(esp_matter::data_model::provider::get_instance().registry().Register(
                        server.Registration()) == CHIP_NO_ERROR
                        ? ESP_OK
                        : ESP_FAIL);
}
void stop(uint16_t, ClusterShutdownType reason) {
    if (server.IsConstructed()) {
        ESP_ERROR_CHECK(esp_matter::data_model::provider::get_instance().registry().Unregister(
                            &server.Cluster(), reason) == CHIP_NO_ERROR
                            ? ESP_OK
                            : ESP_FAIL);
        if (reason == ClusterShutdownType::kPermanentRemove)
            server.Destroy();
    }
}
} // namespace

void add_enrollment_actions(esp_matter::endpoint_t *ep) {
    using namespace esp_matter;
    // The aggregator may already expose the optional Actions server.
    auto *cluster = cluster::get(ep, Act::Id);
    if (!cluster) {
        // Install our server callbacks directly. The ESP-Matter generated factory
        // also links a legacy ActionsServer delegate on this SDK revision.
        cluster = cluster::create(ep, Act::Id, CLUSTER_FLAG_SERVER);
        ESP_ERROR_CHECK(
            cluster && cluster::global::attribute::create_feature_map(cluster, 0) &&
                    cluster::global::attribute::create_cluster_revision(cluster, Act::kRevision) &&
                    cluster::actions::attribute::create_action_list(cluster, nullptr, 0, 0) &&
                    cluster::actions::attribute::create_endpoint_lists(cluster, nullptr, 0, 0)
                ? ESP_OK
                : ESP_FAIL);
    }
    if (!command::get(cluster, Act::Commands::InstantAction::Id, COMMAND_FLAG_ACCEPTED))
        ESP_ERROR_CHECK(cluster::actions::command::create_instant_action(cluster) ? ESP_OK : ESP_FAIL);
    if (!command::get(cluster, Act::Commands::StartAction::Id, COMMAND_FLAG_ACCEPTED))
        ESP_ERROR_CHECK(cluster::actions::command::create_start_action(cluster) ? ESP_OK : ESP_FAIL);
    ESP_ERROR_CHECK(cluster::set_init_and_shutdown_callbacks(cluster, start, stop));
}

void poll_trv_enrollment() {
    static bool armed = false;
    static int64_t pressed = 0;
    const int64_t now = esp_timer_get_time() / 1000;
    const bool down = gpio_get_level(GPIO_NUM_0) == 0;
    if (deadline) {
        pressed = 0;
        armed = false;
        if (now >= deadline) {
            deadline = 0;
            session = 0;
        } else if (session && !ble_diagnostic_scan_active()) {
            ble_addr_t peer{};
            if (pairing_scan_peer(session, peer))
                enroll_pairing_peer(peer, regulate);
            deadline = 0;
            session = 0;
        } else if (!session && start_pairing_scan(session)) {
            deadline = now + 15000;
        }
        return;
    }
    if (!armed) {
        armed = !down;
    } else if (down && !pressed) {
        pressed = now;
    } else if (!down && pressed) {
        if (auto mode = bridge::button_regulation(now - pressed))
            request_window(*mode);
        pressed = 0;
    }
}

void notify_trv_actions_changed() {
    if (server.IsConstructed())
        server.Cluster().changed();
}
