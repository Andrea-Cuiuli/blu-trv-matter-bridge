// SPDX-License-Identifier: Apache-2.0
#pragma once
#include <cstdint>
#include <optional>

// One bonded operation at a time, owned by the NimBLE host task.
void init_room_rpc();
void cancel_room_rpc();
int start_room_rpc(uint16_t connection, std::optional<int> deci_c, bool (*may_write)(), void (*done)(int));

// Read the identity fields needed for the vendor application update preflight.
int start_update_info_rpc(uint16_t connection, bool (*secure)(), void (*done)(int));
