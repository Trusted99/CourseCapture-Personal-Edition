import json
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]

CONFIG_FILE = ROOT_DIR / "config" / "settings.json"


def load_config():
    """Load application settings."""

    if not CONFIG_FILE.exists():
        raise FileNotFoundError(
            f"Configuration file not found: {CONFIG_FILE}"
        )

    with open(CONFIG_FILE, "r", encoding="utf-8") as file:
        return json.load(file)


def get_project_path(*paths):
    """Return an absolute path inside the project."""

    return ROOT_DIR.joinpath(*paths)