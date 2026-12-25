"""Opt-in, topology-guarded placement-intent profiles.

Profiles are engineering intent bundles, not learned circuit parameters. They
only fill relations that a library leaves unset, so an explicit user decision
always wins. Applying a profile never mutates the input library.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Dict, Mapping


COMPARATOR_GUIDED_V1 = "comparator_guided_v1"

_PROFILES: Dict[str, Dict[str, Dict[str, Any]]] = {
    COMPARATOR_GUIDED_V1: {
        "diff_pair_pattern": {"decision": "common_centroid"},
        "mirror_pair_proximity": {
            "decision": "soft",
            "margin_active_spaces": 4.0,
        },
        "net_proximity": {
            "decision": "hpwl",
            "max_net_fanout": 6,
            "weight": 2,
            "subcircuit_weight": 2,
        },
    },
}

INTENT_PROFILE_NAMES = tuple(sorted(_PROFILES))


def profile_relations(name: str) -> Dict[str, Dict[str, Any]]:
    """Return an independent copy of one profile's relation defaults."""
    if name not in _PROFILES:
        raise ValueError(f"unknown intent profile {name!r}; expected one of {INTENT_PROFILE_NAMES}")
    return deepcopy(_PROFILES[name])


def _cross_coupled_mos_pairs(circuit) -> list[tuple[str, str]]:
    """Common-source MOS pairs with each drain driving the other's gate."""
    mos = sorted(
        (d for d in circuit.devices if d.cls == "mos" and d.net("s") != d.net("d")),
        key=lambda d: d.name,
    )
    pairs = []
    for i, left in enumerate(mos):
        for right in mos[i + 1:]:
            if left.kind != right.kind or left.net("s") != right.net("s"):
                continue
            if (left.net("g") == right.net("d")
                    and right.net("g") == left.net("d")
                    and left.net("g") != left.net("d")):
                pairs.append((left.name, right.name))
    return pairs


def _input_diff_pairs(circuit, excluded: set[str]) -> list[tuple[str, str]]:
    """Require a shared internal source, excluding rail-tied logic branches."""
    ports = set(getattr(circuit, "ports", ()))
    mos = sorted(
        (d for d in circuit.devices
         if d.cls == "mos" and d.name not in excluded
         and d.net("s") not in ports and d.net("s") != d.net("b")
         and d.net("s") != d.net("d")),
        key=lambda d: d.name,
    )
    pairs = []
    for i, left in enumerate(mos):
        for right in mos[i + 1:]:
            if left.kind != right.kind or left.net("s") != right.net("s"):
                continue
            if (left.net("g") != right.net("g")
                    and left.net("d") != right.net("d")
                    and left.net("g") in ports
                    and right.net("g") in ports):
                pairs.append((left.name, right.name))
    return pairs


def comparator_topology_evidence(circuit) -> Dict[str, Any]:
    """Name-free structural evidence required for the comparator profile.

    A dynamic latched comparator needs both a regenerative cross-coupled pair
    and a differential input pair. Either alone also occurs in unrelated
    circuits (an SR latch or a plain OTA), so the profile refuses those cases.
    """
    cross = _cross_coupled_mos_pairs(circuit)
    cross_members = {name for pair in cross for name in pair}
    inputs = _input_diff_pairs(circuit, cross_members)
    return {
        "eligible": bool(cross and inputs),
        "cross_coupled_pairs": [list(pair) for pair in cross],
        "differential_input_pairs": [list(pair) for pair in inputs],
        "rule": (
            "requires a common-source MOS pair with reciprocal drain-to-gate "
            "coupling plus a separate same-polarity MOS pair with a shared internal non-body source "
            "whose distinct gates are declared circuit ports"
        ),
    }


@dataclass(frozen=True)
class IntentProfilePlan:
    name: str
    library: Dict[str, Any]
    evidence: Dict[str, Any]
    applied_relations: tuple[str, ...]
    preserved_relations: tuple[str, ...]

    def report(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "applied_relations": list(self.applied_relations),
            "preserved_relations": list(self.preserved_relations),
            "evidence": self.evidence,
        }


def apply_intent_profile(
    library: Mapping[str, Any],
    circuit,
    name: str,
) -> IntentProfilePlan:
    """Guard, overlay defaults, and return a new library plus provenance.

    Relations already present in ``library["relations"]`` are preserved,
    including an explicit ``"off"``.
    """
    overrides = profile_relations(name)
    evidence = comparator_topology_evidence(circuit)
    if name == COMPARATOR_GUIDED_V1 and not evidence["eligible"]:
        raise ValueError(
            "intent profile comparator_guided_v1 requires cross-coupled MOS "
            "regeneration and a differential input pair; topology check failed"
        )
    patched = deepcopy(dict(library))
    relations = patched.setdefault("relations", {})
    applied = []
    preserved = []
    for key, value in overrides.items():
        if key in relations:
            preserved.append(key)
        else:
            relations[key] = deepcopy(value)
            applied.append(key)
    return IntentProfilePlan(
        name=name,
        library=patched,
        evidence=evidence,
        applied_relations=tuple(sorted(applied)),
        preserved_relations=tuple(sorted(preserved)),
    )


__all__ = [
    "COMPARATOR_GUIDED_V1",
    "INTENT_PROFILE_NAMES",
    "IntentProfilePlan",
    "apply_intent_profile",
    "comparator_topology_evidence",
    "profile_relations",
]
