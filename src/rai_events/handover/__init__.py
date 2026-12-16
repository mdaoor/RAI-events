"""A class for every handover input.

    from rai_events.handover import Handover, InputPath

    h = Handover.from_yaml("credit.handover.yaml")
    h.regulatory.risk_tier                     # RegulatoryRiskTier.HIGH
    h.problems(gate="G1")                      # same answers as ai-handover validate (needs ai-handover)
    h.covering("AIA 27")                       # every input path that gives evidence for Art. 27
    h.get(InputPath("model.artifact_sha256"))  # read by path

``Handover`` is the class of the newest design (``rai_events.handover.current``); older designs keep their own
package, such as ``rai_events.handover.v3_10``.
"""
from ._runtime import (FieldSpec, HandoverBase, HandoverError, InputPath, JsonText, Markdown, OptionEnum, Problem,
                       SectionSpec, SystemId, Url, diff)


def __getattr__(name: str):
    # loaded on first use, so the generator can run before the classes exist
    if name in ("Handover", "DESIGN_VERSION", "DESIGN"):
        from . import current
        return getattr(current, name)
    raise AttributeError(name)


__all__ = ["DESIGN_VERSION", "FieldSpec", "Handover", "HandoverBase", "HandoverError", "InputPath", "JsonText", "Markdown",
           "OptionEnum", "Problem", "SectionSpec", "SystemId", "Url", "diff"]
