# SPDX-License-Identifier: Apache-2.0
"""Manage a temperature binding and the CASE View grant it needs."""

import json
from collections import Counter

TEMP = 1026
ACL = "0/31/0"
FABRIC = "0/62/5"
BINDING = {"1": "node", "2": "group", "3": "endpoint", "4": "cluster"}
ENTRY = {"1": "privilege", "2": "auth_mode", "3": "subjects", "4": "targets"}
TARGET = {"0": "cluster", "1": "endpoint", "2": "device_type"}


def decode(item, names):
    if not isinstance(item, dict) or set(item) - names.keys():
        raise ValueError("Unsupported Matter list entry. No changes made.")
    return {name: item.get(tag) for tag, name in names.items()}


async def read_list(client, node, ep=None):
    path = ACL if ep is None else f"{ep}/30/0"
    data = await client.send_command(
        "read_attribute",
        node_id=node,
        attribute_path=[path, FABRIC],
        fabric_filtered=True,
    )
    if (
        not isinstance(data.get(path), list)
        or type(data.get(FABRIC)) is not int
        or not 1 <= data[FABRIC] <= 254
    ):
        raise ValueError("Could not read the device's current fabric and list.")
    rows = []
    for item in data[path]:
        raw = {str(k): v for k, v in item.items()}
        if type(raw.get("254")) is not int:
            raise ValueError("Missing fabric index in Matter response.")
        if raw.pop("254") != data[FABRIC]:
            continue
        row = decode(raw, ENTRY if ep is None else BINDING)
        if ep is None:
            if (
                not row["privilege"]
                or not row["auth_mode"]
                or not {"3", "4"} <= raw.keys()
            ):
                raise ValueError("Incomplete access rule.")
            if row["targets"] is not None:
                row["targets"] = [
                    decode({str(k): v for k, v in t.items()}, TARGET)
                    for t in row["targets"]
                ]
        rows.append(row)
    return rows


async def replace(client, node, ep, rows, previous):
    if await read_list(client, node, ep) != previous:
        raise ValueError("Another controller changed the list. Refresh and retry.")
    if ep is None:
        result = await client.send_command("set_acl_entry", node_id=node, entry=rows)
    else:
        result = await client.send_command(
            "set_node_binding", node_id=node, endpoint=ep, bindings=rows
        )
    if (
        not isinstance(result, list)
        or not result
        or any(r.get("status") != 0 for r in result)
    ):
        raise ValueError("Device rejected the Matter list write.")
    observed = await read_list(client, node, ep)

    def signatures(items):
        return Counter(json.dumps(r, sort_keys=True) for r in items)

    if signatures(rows) != signatures(observed):
        raise ValueError(
            "Device readback differs from requested list. Refresh and retry."
        )


def grant(bridge, endpoint):
    return {
        "privilege": 1,
        "auth_mode": 2,
        "subjects": [bridge],
        "targets": [{"cluster": TEMP, "endpoint": endpoint, "device_type": None}],
    }


def allowed(row, bridge, ep):
    return (
        row["auth_mode"] == 2
        and row["privilege"] >= 1
        and (row["subjects"] is None or bridge in row["subjects"])
        and (
            row["targets"] is None
            or any(
                t["device_type"] is None
                and t["endpoint"] in (ep, None)
                and t["cluster"] in (TEMP, None)
                for t in row["targets"]
            )
        )
    )


def room_target(row):
    return (
        row["cluster"] == TEMP
        and row["node"] is not None
        and row["endpoint"] is not None
        and row["group"] is None
    )


class Sources:
    """The caller serializes mutations. Persist only rules created by this controller."""

    def __init__(self, client, owned, save):
        self.client = client
        self.owned = owned
        self.save = save

    async def assign(self, bridge, ep, sensor):
        rows = await read_list(self.client, bridge, ep)
        desired = [r for r in rows if not room_target(r)]
        if sensor is not None:
            node, remote = sensor
            path = f"{remote}/{TEMP}/0"
            sample = await self.client.read_attribute(node, path)
            if type(sample.get(path)) is not int or not -27315 <= sample[path] <= 32767:
                raise ValueError("The selected room sensor has no current temperature.")
            rules = await read_list(self.client, node)
            if not any(allowed(r, bridge, remote) for r in rules):
                key = [bridge, node, remote]
                if key not in self.owned:
                    self.owned.append(key)
                    await self.save()
                await replace(
                    self.client, node, None, rules + [grant(bridge, remote)], rules
                )
            desired.append(
                {"node": node, "group": None, "endpoint": remote, "cluster": TEMP}
            )
        if desired != rows:
            await replace(self.client, bridge, ep, desired, rows)

    async def cleanup(self, bridge):
        """Require fresh binding reads, including SDK endpoints outside the manager."""
        if not any(k[0] == bridge for k in self.owned):
            return
        used = set()
        parts = (await self.client.read_attribute(bridge, "0/29/3")).get("0/29/3")
        if not isinstance(parts, list) or not all(type(e) is int for e in parts):
            raise ValueError(
                "Cannot check all bridge endpoints before releasing a sensor permission."
            )
        paths = [f"{ep}/29/1" for ep in {0, *parts}]
        servers = await self.client.read_attribute(bridge, paths)
        for path in paths:
            if path not in servers or not isinstance(servers[path], list):
                raise ValueError(
                    "An endpoint's server list is unavailable. Permission cleanup will retry."
                )
            if 30 not in servers[path]:
                continue
            ep = int(path.split("/")[0])
            for row in await read_list(self.client, bridge, ep):
                if row["node"] is not None:
                    used.add((row["node"], row["endpoint"], row["cluster"]))
        for key in self.owned.copy():
            owner, node, remote = key
            if owner != bridge or any(
                n == node and e in (remote, None) and c in (TEMP, None)
                for n, e, c in used
            ):
                continue
            rules = await read_list(self.client, node)
            match = grant(bridge, remote)
            if rules.count(match) == 1:
                retained = [r for r in rules if r != match]
                await replace(self.client, node, None, retained, rules)
            self.owned.remove(key)
            await self.save()
