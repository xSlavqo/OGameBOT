# OGameBOT — co już jest

Źródło wzorca: `C:\Users\panko\Desktop\plemiona.pl` (warstwa ogólna).

## Start

```text
python main_ogamebot.py
```

Panel: `http://127.0.0.1:8766/` → Start / Stop.

Ustaw w `config/settings.json`: `universe_name` (np. `West`), opcjonalnie `preferred_player`.

## Działa teraz

| Element | Uwagi |
|---------|--------|
| `main_ogamebot.py` | panel + runner |
| `frontend/` | Start/Stop, Logi (popup), wersja, Reset |
| Chrome CDP | `chrome-ogame-profil`, port **9223** |
| Lobby → login | czeka na `.accountNavButton` „Moje konto” |
| Lista kont → Graj | wybór `universe_name`, przy remisie **lepsza ranga** (niższy numer) |
| Karta gry | zamyka lobby; `universe_host` (np. `s278-pl`) z URL |
| Po wejściu | fleet / planet / ekspo |
| Sesja / wylogowanie | po ruchu bez nicka → lobby → login → Graj; bez lobby → nowa karta + zamknięcie starych; fail → kill Chrome i start od zera |
| Eventbox | `getAjaxEventbox()` co 10–15 min (przy ataku 1–3 min + pingi Discord); po powrocie ekspo → eventbox → przerwa resend; F5 tylko przy niezgodności slotów |

## Chrome OGame

| Klucz | Wartość |
|-------|---------|
| profil | `chrome-ogame-profil/` |
| lobby | `https://lobby.ogame.gameforge.com/pl_PL/` |
| CDP | `http://127.0.0.1:9223` |

## Discord

- `backend/integrations/discord/` — włączony lokalnie (`config.json`, poza gitem)
- kanał logów OGame: `1580247656763236403`
- ten sam bot token co Plemiona; na kanale lecą `notify` / `error` / `warning(user=True)`

## fleet_watch

- `backend/bot/game/fleet_watch/` — odczyt `#eventContent tr.eventFleet`
- live gdy karta gry; inaczej **pamięć** (ETA z `data-arrival-time`)
- czasy tras (wylot/dolot/powrót): `runtime/fleet_trips.json` — przeżywają restart, czyszczone gdy flota znika
- panel: `/api/fleets` + sekcja „Ruch floty” (jedna linia: punkty + odcinki „dolot → B” / „powrót → A”)

## planet_watch

- `backend/bot/game/planet_watch/` — `#planetList` / `#countColonies`
- limit, nazwa, coords, ikona, kolejność jak w grze (+ budowa)
- panel: prawa szyna `/api/planets`

## Ekspedycje

- `backend/bot/game/expeditions/` — powrót → eventbox → przerwa resend → Flota → Wyślij; po każdej wysyłce eventbox
- skład: wszystkie typy; tryb `off` / `×1` / `równo` (stock÷sloty); MT lub DT wymagane
- loty: własne ID (`E-….`), skład przy wysyłce (podgląd w ruchu floty)
- po hold→return całej fali: Wiadomości → Floty → Ekspedycje → skan raportów po `msg_id`
- statystyki: `runtime/expo_reports.json` + panel Statystyki (podsumowanie z okresem + historia)
- ustawienia WWW: lista statków + tryby, prędkość, długość, planeta ekspo, eventbox / ping ataku

## Stuby / później

- pełny scroll kółkiem, popupy OGame, antibot selektory
- osobny kanał mail (opcjonalnie)
- auto-login hasłem (`account_user` / `account_password`) zamiast ręcznego „Moje konto”
- dłuższe przerwy ekspo / wylogowania celowe
