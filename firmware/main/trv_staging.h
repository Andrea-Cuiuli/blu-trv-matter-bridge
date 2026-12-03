// SPDX-License-Identifier: Apache-2.0
#pragma once
#include "bridge/trv_package.hpp"

namespace trv_staging {
using Package = bridge::StagedTrvPackage;
// Matter polls only when at least one physical TRV has been enrolled.
void poll();
Package current();
const char *state();
} // namespace trv_staging
