// SPDX-License-Identifier: Apache-2.0
#pragma once
#include <esp_matter.h>

void add_enrollment_actions(esp_matter::endpoint_t *aggregator);
void poll_trv_enrollment();
void notify_trv_actions_changed();
