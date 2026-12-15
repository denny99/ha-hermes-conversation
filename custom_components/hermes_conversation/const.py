"""Konstanten der Hermes-Conversation-Integration."""

import logging

DOMAIN = "hermes_conversation"
LOGGER = logging.getLogger(__package__)

CONF_TIMEOUT = "timeout"
CONF_HANDOFF = "handoff_seconds"
CONF_NOTIFY_SERVICE = "notify_service"
CONF_EXTRA_INSTRUCTIONS = "extra_instructions"
CONF_REASONING_EFFORT = "reasoning_effort"

DEFAULT_URL = "http://hermes:8642"
# Maximale Laufzeit eines Hermes-Laufs insgesamt (auch im Hintergrund nach der Übergabe).
DEFAULT_TIMEOUT = 600
# Schweigt Hermes so lange (stille Werkzeugarbeit, typisch für Recherchen), geht das Ergebnis aufs Handy.
# Bis 2026-10-21 waren es 15 s — zu knapp: Nachdenken plus ein, zwei Tool-Aufrufe reichten schon dafür.
DEFAULT_HANDOFF = 45
HANDOFF_MAX = 120
# Schweigt Hermes zu Beginn so lange, sagt die Sprache einen Überbrückungssatz.
FILLER_SECONDS = 8
# Spätestens dann geht es aufs Handy, auch wenn Hermes noch Text liefert. Zählt die Erzeugung, nicht das
# Vorlesen — eine lange Gute-Nacht-Geschichte (~900 Wörter) braucht mit Haiku deutlich unter einer Minute.
VOICE_MAX_SECONDS = 120
# Legacy-Notify-Dienst (`notify.<name>`), keine Entity: eine Notify-Gruppe mehrerer Telefone ist nur als Dienst
# ansprechbar. Vorgabe `notify` (alle Ziele); in den Optionen auf die eigene Gruppe stellen.
DEFAULT_NOTIFY_SERVICE = "notify"
# Denkaufwand für einfache Anfragen (Einkaufsliste, Licht, Zustände). Recherchen bekommen mindestens "medium",
# Geschichten "high" — siehe effort.py. Hermes läuft global auf "high"; das gilt hier nie.
DEFAULT_REASONING_EFFORT = "low"
# Geschichten denken auf "high" vor dem ersten Wort länger und erzählen 600–900 Wörter: Sie dürfen länger schweigen
# und länger erzeugen, bevor die Sprache aufs Handy übergibt — eine Geschichte soll vorgelesen werden.
STORY_HANDOFF_SECONDS = 120
STORY_MAX_SECONDS = 240
REASONING_EFFORTS = ["low", "medium", "high"]

HANDOFF_SPEECH = "Das dauert etwas länger. Ich schicke dir das Ergebnis aufs Handy."
# Muss länger als 60 Zeichen sein: Erst ab so viel Text fängt die Assist-Pipeline an, gestreamt vorzulesen
# (STREAM_RESPONSE_CHARS) — ein kurzes „Moment“ bliebe sonst bis zur Antwort im Puffer.
FILLER_SPEECH = "Einen Moment, ich schaue kurz nach. Gleich habe ich die Antwort für dich."
STORY_FILLER_SPEECH = "Einen Moment, ich denke mir gerade eine schöne Geschichte für dich aus. Gleich geht es los."

# Für Anfragen ohne Sprachgerät: Automationen (`conversation.process`, z. B. cookidoo_keep_sync),
# der Text-Chat im HA-Frontend. Dort darf die Antwort Listen haben und muss Formatvorgaben exakt treffen.
TEXT_INSTRUCTIONS = """\
Diese Anfrage kommt aus Home Assistant als Text (Automation, Skript oder Text-Chat), nicht per Sprache.
- Verlangt die Anfrage ein bestimmtes Antwortformat, halte es exakt ein: keine Einleitung, keine
  Erklärung, nichts zusätzlich.
- Sonst antworte knapp auf Deutsch, ohne Markdown.\
"""

VOICE_INSTRUCTIONS = """\
Diese Anfrage kommt per Sprache über Home Assistant Voice, deine Antwort wird laut vorgelesen.
Sprechregeln (haben Vorrang vor jeder Formatierung):
- Antworte auf Deutsch in ein bis drei kurzen Sätzen gesprochenem Fließtext.
- Ausnahme Geschichten: Wünscht sich jemand eine Geschichte, ein Märchen, ein Gedicht oder etwas zum Vorlesen,
  erzähle ausführlich – etwa 600 bis 900 Wörter, mit Spannungsbogen und ruhigem Schluss. Das wird vorgelesen,
  also nichts aufs Handy und keine Zusammenfassung.
- Kein Markdown, keine Aufzählungszeichen, keine Emojis, keine URLs, keine Entity-IDs.
- Einheiten ausschreiben („21 Grad“, „3 Kilowattstunden“), höchstens eine Nachkommastelle.
- Ist das Ergebnis länger (Listen, Links), schick die Details als Push an notify.<NOTIFY> und
  sprich nur die Kernaussage plus den Hinweis aufs Handy.
- Brauchst du eine Angabe, stell genau eine Frage und ende mit einem Fragezeichen – dann bleibt
  das Mikrofon offen. Ohne Rückfrage endest du nicht mit einem Fragezeichen.
- Recherchen und andere lange Aufgaben: arbeite in Ruhe zu Ende. Brauchst du länger, sagt Home Assistant
  dem Nutzer Bescheid und schickt deine Schlussantwort automatisch aufs Handy. Schick ausführliche
  Ergebnisse trotzdem selbst als Push und antworte zum Schluss mit der Kernaussage in einem Satz.\
"""
