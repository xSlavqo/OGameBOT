"""Ostatni plan autobudowy: runtime/autobuild/plan.json + dopisek w dzienniku."""

from __future__ import annotations

import json
import time
from typing import Any

from backend.bot.core.state.json_io import load_file, save_file_atomic
from backend.bot.core.state.settings import PROJECT_DIR

PLAN_PATH = PROJECT_DIR / "runtime" / "autobuild" / "plan.json"
STAN_PATH = PROJECT_DIR / "runtime" / "autobuild" / "stan.json"
JOURNAL_PATH = PROJECT_DIR / "runtime" / "autobuild" / "dziennik.jsonl"


def load_stan() -> dict[str, Any]:
    data = load_file(STAN_PATH)
    if not isinstance(data, dict):
        return {"planets": {}}
    planets = data.get("planets")
    if not isinstance(planets, dict):
        data["planets"] = {}
    return data


def save_stan(data: dict[str, Any]) -> None:
    save_file_atomic(STAN_PATH, data)


def save_plan(plan: dict[str, Any]) -> None:
    save_file_atomic(PLAN_PATH, plan)
    JOURNAL_PATH.parent.mkdir(parents=True, exist_ok=True)
    line = {
        "at": time.time(),
        "event": "plan",
        "planets": len(plan.get("planets") or []),
    }
    with JOURNAL_PATH.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line, ensure_ascii=False) + "\n")
