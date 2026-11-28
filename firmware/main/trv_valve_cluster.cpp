// SPDX-License-Identifier: Apache-2.0
#include "trv_valve_cluster.h"

using namespace chip::app;
namespace Valve = Clusters::ValveConfigurationAndControl;

bool add_trv_valve_fault(esp_matter::cluster_t *cluster) {
    namespace model = esp_matter::cluster::valve_configuration_and_control;
    return model::attribute::create_valve_fault(cluster, 0) && model::event::create_valve_fault(cluster);
}

TrvValveCluster::TrvValveCluster(uint16_t ep, Valve::Delegate *delegate)
    : ValveConfigurationAndControlCluster(
          ep,
          {chip::BitFlags<Valve::Feature>(Valve::Feature::kLevel),
           OptionalAttributeSet(chip::app::OptionalAttributeSet<Valve::Attributes::ValveFault::Id>::All()),
           {{}, 100, 1},
           nullptr,
           delegate}) {}

DataModel::ActionReturnStatus TrvValveCluster::ReadAttribute(const DataModel::ReadAttributeRequest &request,
                                                             AttributeValueEncoder &encoder) {
    if (request.path.mAttributeId == Valve::Attributes::ValveFault::Id && !general_fault().has_value())
        return chip::Protocols::InteractionModel::Status::Failure;
    return ValveConfigurationAndControlCluster::ReadAttribute(request, encoder);
}

void TrvValveCluster::publish_fault(std::optional<bool> value) {
    const auto change = fault_.observe(value);
    if (change == bridge::TrvValveFault::Change::none)
        return;
    if (change == bridge::TrvValveFault::Change::fault) {
        chip::BitMask<Valve::ValveFaultBitmap> flags;
        flags.Set(Valve::ValveFaultBitmap::kGeneralFault, *value);
        SetValveFault(flags);
    }
    NotifyAttributeChanged(Valve::Attributes::ValveFault::Id);
}
