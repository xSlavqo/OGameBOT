# OGameBOT

Bot OGame. Warstwa ogólna (przeglądarka / input / JSON / Discord) wzorowana na `plemiona.pl`.

## Start

```text
python main_ogamebot.py
```

Panel: `http://127.0.0.1:8766/` → Start / Stop.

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
- token bota i ID kanału: Ustawienia → Powiadomienia Discord (po zmianie restart panelu)
- na kanał idą wyłącznie kolorowe embedy (`notify` / `error` / `warning(user=True)`)
- kategorie: fala/łup/dzień, odkrycia FŻ, dosył/hub, system, ostrzeżenie, błąd; ATAK/FS zawsze
- filtry `discord_notify_*` w Ustawieniach; logi na dysku niezależne od Discorda

## Cursor My Machines (worker)

Dla tego folderu działa tylko **`ogamebot-pc`**. Drugi projekt: `plemiona-pc` (`plemiona.pl`).

```text
python scripts/install_startup.py
```

- skrypt: `~/.cursor/start-ogamebot-worker.ps1`
- wspólny ensure: `~/.cursor/ensure-bot-workers.ps1`
- Startup: tray + `Bot Cursor Workers.cmd`
- tray: start od razu + check co **1 min**
- check: czy `ogamebot-pc` jest online w Cursorze; jak nie — restart
- inne workery folderu OGameBOT są zamykane (zostaje tylko `ogamebot-pc`)
- osobne `--data-dir`: `~/.cursor/worker-data/ogamebot-pc` (i analogicznie plemiona)
- logi: `~/.cursor/logs/ogamebot-worker*.log`, `ensure-bot-workers.log`
- auth: `CURSOR_API_KEY` albo `~/.cursor/worker-api-key` (poza gitem)

## Pliki runtime

| Plik | Co trzyma |
|------|-----------|
| `runtime/fleet_trips.json` | czasy tras flot (przeżywają restart) |
| `runtime/expo_flights.json` | własne loty ekspo (ID, skład) |
| `runtime/expo_reports.json` | raporty ekspo (statystyki) |
| `runtime/lf_discovery_reports.json` | raporty odkryć Form Życia (statystyki) |
| `runtime/daily_summary.json` | dzień ostatniego podsumowania na Discord |
| `runtime/account.json` | obiekty planet (Origin + pasek; panel → Planety). Statki stojące: `ships` + `ships_at` |
| `runtime/planet_demand.json` | plan osi i linia dosyłu planet (właściciel: demand) |
| `runtime/expo_need.json` | cel fali ekspo: ładowność, statki, brak dla FS (właściciel: ekspedycje) |
| `runtime/expo_top1.json` | punkty gracza TOP1 z rankingu (odczyt raz na dobę) |
| `runtime/expo_found.json` | statki znalezione przez ekspo od ostatniego odlotu FS |
| `runtime/fs_registry.json` | rejestr lotów FS (wiodący i zbiórka) |
| `runtime/fs_gather_plan.json` | plan zbiórki FS |

## Ciągły FS

Ustawienia i karta w zakładce **FS** (domyślnie wyłączony). FS lata Stacjonuj 10% między księżycem ekspo a najbliższym własnym księżycem. Ekspo ruszają od razu po powrocie. Na księżycu ekspo FS zostawia brakującą ładowność do celu fali (DT, potem MT) oraz brakujących Pionierów i statków ×1; deuter na 4 fale zostaje. Hubem jest księżyc, na którym właśnie ląduje FS — stamtąd idzie dosył, potem kolejny lot. Alarmowy FS wtedy nie działa.

Bez zapisanego wiodącego bot najpierw patrzy na eventlistę (własny Stacjonuj na własny księżyc, droższy niż stojące floty). Gdy nic takiego nie leci, skanuje Flotę na wszystkich planetach i księżycach i bierze najcenniejszą kupkę. Z planety najpierw 100% na najbliższy księżyc. Gdy pojawi się cenniejszy lot albo flota, ona zostaje wiodącym.

Zbiórka auto (karta FS, domyślnie włączona) wysyła porzucone floty na zlot: z planety od razu na najbliższy księżyc, z księżyca o czasie z planu. Wyłączona = plan się liczy, nic nie leci.
