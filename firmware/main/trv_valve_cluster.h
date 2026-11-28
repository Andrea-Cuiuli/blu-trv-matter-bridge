// SPDX-License-Identifier: Apache-2.0
#pragma once
#include "bridge/trv_readback.hpp"
#include <app/clusters/valve-configuration-and-control-server/ValveConfigurationAndControlCluster.h>
#include <esp_matter.h>

bool add_trv_valve_fault(esp_matter::cluster_t *cluster);

class TrvValveCluster : public chip::app::Clusters::ValveConfigurationAndControlCluster {
  public:
    TrvValveCluster(uint16_t ep, chip::app::Clusters::ValveConfigurationAndControl::Delegate *delegate);
    chip::app::DataModel::ActionReturnStatus
    ReadAttribute(const chip::app::DataModel::ReadAttributeRequest &request,
                  chip::app::AttributeValueEncoder &encoder) override;
    std::optional<bool> general_fault() const { return fault_.current(); }
    void publish_fault(std::optional<bool> value);

  private:
    bridge::TrvValveFault fault_;
};
