"""Probe-only relay B. Real Reticulum transport on two loopback TCP server legs. Never opens a radio.

Usage: python -I probe_relay.py CONFIGDIR
One stdin line "snap [DEST_HEX]" prints per-leg byte counters. Exits when stdin closes.
"""
import json
import sys

import RNS

instance = RNS.Reticulum(configdir=sys.argv[1], loglevel=RNS.LOG_CRITICAL, logdest=lambda *_: None)
legs = {interface.name: interface for interface in RNS.Transport.interfaces}
print(json.dumps({
    "ready": True, "rns": RNS.__version__, "standalone": bool(instance.is_standalone_instance),
    "transport": bool(RNS.Reticulum.transport_enabled()),
    "legs": {name: {"kind": type(leg).__name__, "host": leg.server.server_address[0],
                    "port": leg.server.server_address[1], "mode": leg.mode} for name, leg in legs.items()},
    # Effective announce, path-request and link-request proof-of-work in this instance.
    "stamps": {"enforced": bool(RNS.Transport.STAMPS_ENABLED and RNS.Transport.STAMPS_ENFORCED),
               "destination_cost": RNS.Transport.DESTINATION_COST, "destination_value": RNS.Transport.DESTINATION_VALUE,
               "pr_cost": RNS.Transport.PR_COST, "lr_cost": RNS.Transport.LR_COST},
}), flush=True)
for line in sys.stdin:
    words = line.split()
    state = {name: {"clients": len(leg.spawned_interfaces), "rx": leg.rxb, "tx": leg.txb} for name, leg in legs.items()}
    if len(words) > 1:
        state["has_path"] = bool(RNS.Transport.has_path(bytes.fromhex(words[1])))  # read-only, never requests
    print(json.dumps(state), flush=True)
RNS.Reticulum.exit_handler()
