"""One profile per store. Persist only explicitly selected fields."""
import json
from pathlib import Path

from langgraph.store.memory import InMemoryStore
from pydantic import BaseModel, ConfigDict

from .models import Currency, WorkMode

NAMESPACE = ("scout", "local")
KEY = "preferences"


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    currency: Currency | None = None
    work_mode: WorkMode | None = None


class LocalStore(InMemoryStore):
    """Snapshot a single LangGraph Store entry so it survives process restarts."""

    def __init__(self, path=None):
        super().__init__()
        self.path = Path(path) if path else None
        self.unavailable = False
        if self.path:
            try:
                value = Preferences.model_validate_json(self.path.read_bytes())
                self.put(NAMESPACE, KEY, value.model_dump())
            except FileNotFoundError:
                pass
            except (OSError, ValueError):
                self.unavailable = True

    def read(self):
        item = self.get(NAMESPACE, KEY)
        return item.value if item else {}

    def save(self, preferences):
        value = Preferences.model_validate(preferences).model_dump()
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps(value), encoding="utf-8")
            temp.replace(self.path)
        self.put(NAMESPACE, KEY, value)
        self.unavailable = False

    def forget(self):
        if self.path:
            self.path.unlink(missing_ok=True)
        self.delete(NAMESPACE, KEY)
        self.unavailable = False
