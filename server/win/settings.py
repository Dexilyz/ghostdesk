"""GhostDesk's own settings, kept in its data folder so updates do not reset them."""
import json
import os
import sys

DATA = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(sys.executable))))
PATH = os.path.join(DATA, "settings.json")


def load():
    try:
        with open(PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def get(key, default=None):
    return load().get(key, default)


def put(key, value):
    s = load()
    s[key] = value
    with open(PATH, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=1)
