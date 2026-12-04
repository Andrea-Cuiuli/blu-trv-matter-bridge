// SPDX-License-Identifier: Apache-2.0
#pragma once
#include "bridge/trv_package.hpp"

namespace trv_staging {
using Package = bridge::StagedTrvPackage;
// Matter polls only when at least one physical TRV has been enrolled.
void poll();
bool open_local(uint16_t (*allocate)());
Package pending();
uint16_t approval_action();
bool approve(uint16_t id);
Package current();
const char *state();
} // namespace trv_staging
