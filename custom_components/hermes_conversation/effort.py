"""Wählt den Denkaufwand pro Anfrage: einfache Befehle schnell, Recherchen gründlich, Geschichten mit voller Sorgfalt.

Bewusst nur Schlüsselwörter statt eines Modells, das vorher entscheidet: ein zusätzlicher LLM-Aufruf kostete genau
die Sekunden, die der niedrige Aufwand bei einfachen Befehlen spart. Ohne Home-Assistant-Importe, damit isoliert
testbar (tests/test_effort.py).
"""

from __future__ import annotations

import re
from enum import Enum

EFFORT_ORDER = ["low", "medium", "high"]


class Kind(Enum):
    SIMPLE = "simple"
    RESEARCH = "research"
    STORY = "story"


# Wortanfänge, kleingeschrieben. „Geschichte“ trifft auch „Geschichten“, „gutenacht“ auch „Gutenachtgeschichte“;
# ein bloßes „Gute Nacht“ ist ein Gruß, keine Geschichte.
_STORY = re.compile(
    r"\b(geschichte|märchen|maerchen|gedicht|reim|fabel|gutenacht|vorlesen|lies\b.*\bvor\b)"
)
_RESEARCH = re.compile(
    r"\b(recherch|such|find|vergleich|warum|wieso|weshalb|erklär|analys|zusammenfass|empfiehl|empfehl|lohnt"
    r"|kostet|preis|statistik|verbrauch|verlauf|seit wann|zuletzt|letzte[nms]? mal|wann war|wie oft|plan)"
)


def classify(text: str) -> Kind:
    lowered = text.lower()
    if _STORY.search(lowered):
        return Kind.STORY
    if _RESEARCH.search(lowered):
        return Kind.RESEARCH
    return Kind.SIMPLE


def effort_for(kind: Kind, base: str) -> str:
    """`base` ist der eingestellte Aufwand für einfache Anfragen; Recherchen bekommen mindestens medium."""
    if kind is Kind.STORY:
        return "high"
    if kind is Kind.RESEARCH:
        return _at_least(base, "medium")
    return base


def _at_least(effort: str, floor: str) -> str:
    if effort not in EFFORT_ORDER:
        return floor
    return EFFORT_ORDER[max(EFFORT_ORDER.index(effort), EFFORT_ORDER.index(floor))]
