# OGameBOT

Bot OGame. Warstwa ogólna (przeglądarka / input / JSON / Discord) wzorowana na `plemiona.pl`.

## Start

```text
python main_ogamebot.py
```

Panel: `http://127.0.0.1:8766/` → Start / Stop.

Jeden plik EXE (PyInstaller):

```text
python scripts/build_exe.py
```

Wynik: `dist/OGameBOT.exe`. Postaw go w folderze projektu (obok `config/`, `runtime/`, `chrome-ogame-profil/`). Przycisk Aktualizuj w EXE nie podmienia programu.

**Aktualizuj** (obok Reset): pobiera ZIP z GitHuba (`main`), podmienia kod, kasuje temp. Zostają `config/settings.json`, Discord, `runtime/`, logi, profil Chrome.

Ustaw w `config/settings.json`: `universe_name` (np. `West`), opcjonalnie `preferred_player`.

## Chrome OGame

| Klucz | Wartość |
|-------|---------|
| profil | `chrome-ogame-profil/` |
| lobby | `https://lobby.ogame.gameforge.com/pl_PL/` |
| CDP | `http://127.0.0.1:9223` |

## Discord

- `backend/integrations/discord/config.json` (poza gitem, wzór: `config.example.json`)
- na kanał idą `notify` / `error` / `warning(user=True)`
- `notify(kind=...)` → kolorowy embed: fala (niebieski), łup fali (zielony), podsumowanie dnia (złoty), ostrzeżenie (pomarańczowy), atak (czerwony)

## Cursor My Machines (worker)

Dwa workery: `ogamebot-pc` (ten projekt) + `plemiona-pc` (`plemiona.pl`).

```text
python scripts/install_startup.py
```

- skrypt: `~/.cursor/start-ogamebot-worker.ps1`
- wspólny ensure: `~/.cursor/ensure-bot-workers.ps1`
- Startup: tray + `Bot Cursor Workers.cmd`
- tray: start od razu + check co **15 min**
- osobne `--data-dir`: `~/.cursor/worker-data/ogamebot-pc` (i analogicznie plemiona)
- logi: `~/.cursor/logs/ogamebot-worker*.log`, `ensure-bot-workers.log`
- auth: `CURSOR_API_KEY` albo `~/.cursor/worker-api-key` (poza gitem)

## Pliki runtime

| Plik | Co trzyma |
|------|-----------|
| `runtime/fleet_trips.json` | czasy tras flot (przeżywają restart) |
| `runtime/expo_flights.json` | własne loty ekspo (ID, skład) |
| `runtime/expo_reports.json` | raporty ekspo (statystyki) |
| `runtime/daily_summary.json` | dzień ostatniego podsumowania na Discord |
| `runtime/account.json` | obiekty planet (Origin + pasek; panel → Planety) |
