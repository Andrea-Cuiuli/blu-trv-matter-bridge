// SPDX-License-Identifier: Apache-2.0
#pragma once
#include <app/clusters/power-source-server/PowerSourceCluster.h>
#include <optional>

using RadiatorPowerSource = chip::app::Clusters::PowerSourceCluster<
    chip::BitFlags<chip::app::Clusters::PowerSource::Feature>(
        chip::app::Clusters::PowerSource::Feature::kBattery,
        chip::app::Clusters::PowerSource::Feature::kReplaceable)
        .Raw(),
    chip::app::OptionalAttributeSet<
        chip::app::Clusters::PowerSource::Attributes::BatPercentRemaining::Id>::All()>;

class PhysicalBattery final : public RadiatorPowerSource {
  public:
    explicit PhysicalBattery(uint16_t ep);
    void Shutdown(chip::app::ClusterShutdownType reason) override;
    chip::app::DataModel::ActionReturnStatus
    ReadAttribute(const chip::app::DataModel::ReadAttributeRequest &r,
                  chip::app::AttributeValueEncoder &out) override;
    void publish_alarm(std::optional<bool> low);
    std::optional<bool> battery_low() const { return low_; }

  private:
    std::optional<bool> low_;
};
