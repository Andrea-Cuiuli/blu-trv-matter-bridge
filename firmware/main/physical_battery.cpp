// SPDX-License-Identifier: Apache-2.0
#include "physical_battery.h"
#include <platform/DefaultTimerDelegate.h>

using namespace chip;
using namespace chip::app;
namespace Power = Clusters::PowerSource;
namespace {
DefaultTimerDelegate timer;
}

PhysicalBattery::PhysicalBattery(uint16_t ep)
    : RadiatorPowerSource(ep,
                          Config("TRV batteries"_span, Power::BatReplaceabilityEnum::kUserReplaceable, timer)
                              .MakeReplaceable("AA 1.5 V"_span, 2)) {}

DataModel::ActionReturnStatus PhysicalBattery::ReadAttribute(const DataModel::ReadAttributeRequest &r,
                                                             AttributeValueEncoder &out) {
    switch (r.path.mAttributeId) {
    case Power::Attributes::BatChargeLevel::Id:
        if (low_)
            return out.Encode(*low_ ? Power::BatChargeLevelEnum::kCritical : Power::BatChargeLevelEnum::kOk);
        break;
    case Power::Attributes::BatReplacementNeeded::Id:
        if (low_)
            return out.Encode(*low_);
        break;
    default:
        return RadiatorPowerSource::ReadAttribute(r, out);
    }
    // Both attributes are non-nullable. A missing register cannot establish healthy batteries.
    return Protocols::InteractionModel::Status::Failure;
}

void PhysicalBattery::Shutdown(ClusterShutdownType reason) {
    // This SDK schedules later percentage reports using a timer owned by the cluster.
    batPercentRemainingNotifyTimerContext.CancelCurrentTimer();
    RadiatorPowerSource::Shutdown(reason);
}

void PhysicalBattery::publish_alarm(std::optional<bool> low) {
    if (low == low_)
        return;
    low_ = low;
    NotifyAttributeChanged(Power::Attributes::BatChargeLevel::Id);
    NotifyAttributeChanged(Power::Attributes::BatReplacementNeeded::Id);
}
