"""Synthetic full-scope fixtures for tests of unrelated report behavior.

These explicitly synthetic controls are not model-quality evidence. Independent
completeness regressions construct their own explicit two-framework contract.
"""
from copy import deepcopy

from saaf.core.mapper import FrameworkMapper


def complete_framework_fixture(payload, audit_input):
    data = deepcopy(payload)
    names = {row["framework_name"] for row in data["framework_assessments"]}
    for match in FrameworkMapper(audit_input).map().framework_matches:
        if match.key not in names and match.full_name not in names:
            data["framework_assessments"].append({
                "framework_name": match.full_name,
                "applicability_rationale": "The synthetic profile requests review of this framework; no real entity facts are inferred.",
                "control_objectives": [{
                    "control_id": f"FIXTURE-{match.key}",
                    "description": f"Confirm the synthetic {match.key} evidence has a designated reviewer.",
                    "requirement_source": f"Synthetic fixture rule {match.key}-01; not a real standard citation.",
                    "testing_approach": "Inspect the synthetic review record and compare its reviewer with the synthetic assignment.",
                    "priority": "Low",
                }], "key_gaps": [], "risk_rating": "Low",
            })
    return data
