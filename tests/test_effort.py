"""Tests für die Wahl des Denkaufwands pro Anfrage (effort.py).

Ausführen:
    cd hermes/ha-integration
    uv run --with aiohttp --with pytest pytest -q tests
"""

import pytest

from effort import Kind, classify, effort_for


@pytest.mark.parametrize(
    "text",
    [
        "Setz Milch auf die Einkaufsliste",
        "Mach das Licht im Büro an",
        "Wie warm ist es im Schlafzimmer?",
        "Ist die Haustür zu?",
        "Wie spät ist es?",
        "Gute Nacht, Hermes",
    ],
)
def test_everyday_commands_are_simple(text):
    assert classify(text) is Kind.SIMPLE


@pytest.mark.parametrize(
    "text",
    [
        "Recherchier mal Wärmepumpen-Tarife",
        "Warum ist der Akku schon leer?",
        "Wann lief die Spülmaschine zuletzt?",
        "Vergleich die Strompreise von heute und morgen",
        "Was kostet ein Balkonkraftwerk?",
        "Lohnt sich ein zweiter Speicher?",
        "Wie war der Verbrauch letzte Woche?",
    ],
)
def test_questions_that_need_thinking_are_research(text):
    assert classify(text) is Kind.RESEARCH


@pytest.mark.parametrize(
    "text",
    [
        "Erzähl den Kindern eine Geschichte über einen Drachen",
        "Ein Märchen bitte",
        "Kannst du eine Gute-Nacht-Geschichte vorlesen?",
        "Gute Nacht Geschichte mit dem kleinen Fuchs",
        "Schreib ein Gedicht über den Herbst",
        "Lies uns bitte was vor",
    ],
)
def test_stories_are_stories(text):
    assert classify(text) is Kind.STORY


def test_story_beats_research_words():
    assert classify("Such dir eine Geschichte über Piraten aus") is Kind.STORY


@pytest.mark.parametrize(
    ("kind", "base", "expected"),
    [
        (Kind.SIMPLE, "low", "low"),
        (Kind.SIMPLE, "medium", "medium"),
        (Kind.RESEARCH, "low", "medium"),
        (Kind.RESEARCH, "high", "high"),
        (Kind.STORY, "low", "high"),
        (Kind.RESEARCH, "unsinn", "medium"),
    ],
)
def test_effort_for(kind, base, expected):
    assert effort_for(kind, base) == expected
