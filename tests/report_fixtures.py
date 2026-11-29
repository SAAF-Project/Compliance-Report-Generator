"""Synthetic full-scope fixtures for tests of unrelated report behavior.

These empty-content assessments are not model-quality evidence. Independent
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
                "applicability_rationale": "Synthetic schema fixture only",
                "control_objectives": [], "key_gaps": [], "risk_rating": "Low",
            })
    return data
