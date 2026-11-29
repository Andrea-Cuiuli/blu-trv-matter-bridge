# SPDX-License-Identifier: Apache-2.0
"""Discover physical TRVs from the bridge's Matter endpoint descriptions."""

PRODUCT = "BLU TRV Matter Bridge"
PAIR_ACTIONS = {
    "valve_only": (1, "Pair TRV (valve only)"),
    "regulated": (2, "Pair TRV (regulated)"),
}


def endpoint_uid(attrs, ep):
    value = attrs.get(f"{ep}/57/18")
    return (
        value
        if isinstance(value, str) and value.strip() and len(value.encode()) <= 32
        else None
    )


def physical(attrs, ep):
    if ep < 10:
        return False
    servers = attrs.get(f"{ep}/29/1")
    if isinstance(servers, list):
        return {57, 129, 513} <= set(servers)
    clusters = {int(path.split("/")[1]) for path in attrs if path.startswith(f"{ep}/")}
    return {57, 129, 513} <= clusters


def pairing_modes(rows):
    # The Actions cluster can expose other automations. Match only this
    # firmware's two named InstantActions and their aggregator endpoint list.
    if not isinstance(rows, list):
        return []
    modes = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        fields = {str(k): v for k, v in row.items()}
        if (
            fields.get("3") != 1
            or not isinstance(fields.get("4"), int)
            or not fields["4"] & 1
        ):
            continue
        for mode, pair in PAIR_ACTIONS.items():
            if (fields.get("0"), fields.get("1")) == pair:
                modes.append(mode)
    return modes


async def read_inventory(client, node):
    """Read live endpoint membership and identity; omit removed endpoints."""
    # Root membership also covers a dynamic endpoint before a controller has
    # refreshed the aggregator's copy of the topology.
    topology = await client.read_attribute(node.node_id, ["0/29/3", "1/29/3"])
    parts = set()
    for path in ("0/29/3", "1/29/3"):
        if path in topology:
            eps = topology[path]
            if not isinstance(eps, list) or any(
                type(ep) is not int or not 0 <= ep < 65535 for ep in eps
            ):
                raise ValueError("Invalid Matter endpoint list.")
            parts.update(eps)
    if not any(path in topology for path in ("0/29/3", "1/29/3")):
        raise ValueError("Could not read the bridge's TRV endpoint list.")
    endpoints = {ep for ep in parts if ep >= 10}
    paths = ["1/37/0"] if 37 in (node.node_data.attributes.get("1/29/1") or []) else []
    for ep in sorted(endpoints):
        paths.extend(
            f"{ep}/{suffix}"
            for suffix in ("29/1", "57/18", "57/5", "57/17", "129/6", "513/28")
        )
    data = await client.read_attribute(node.node_id, paths) if paths else {}
    return {"1/29/3": sorted(parts), **data}
