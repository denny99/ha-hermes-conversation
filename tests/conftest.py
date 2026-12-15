"""hermes_client.py direkt importierbar machen, ohne das HA-Paket (__init__.py braucht homeassistant)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components" / "hermes_conversation"))
