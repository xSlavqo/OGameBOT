"""state/ — JSON I/O, store, settings."""

from .json_io import load_file, mutate_file, save_file_atomic
from .settings import BUNDLE_DIR, PROJECT_DIR, resolve_path, settings
from .store import delete_data, get_data, save_data

__all__ = [
    "BUNDLE_DIR",
    "PROJECT_DIR",
    "delete_data",
    "get_data",
    "load_file",
    "mutate_file",
    "resolve_path",
    "save_data",
    "save_file_atomic",
    "settings",
]
