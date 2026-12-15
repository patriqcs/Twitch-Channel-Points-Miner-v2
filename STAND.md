## Neu (2026-12-12 abends, „Badges“-Tab Ausbaustufe 2: Reiter, Zeitplan, Reihenfolge, Tageslimit, Sammlung, Streaks, Spielgegenstände)

- **Kisten öffnen live geprüft:** `EmoteLevelingOpenChests` funktioniert (8 Kisten → 8 neue Emotes, Account 9/20).
  Auto-Öffnen `QUEST_AUTO_OPEN_CHESTS` (Default an) läuft mit dem Badge-Abruf alle 30 min; nach Fehlschlag 6 h Pause.
- **Zeitplan** (`quest.forecast`): spielt den Planer in 5-min-Schritten vor (24-h-Fenster, Reihenfolge, Tageslimit,
  Ruhezeit, ein Kanal gleichzeitig; tracklose Kampagnen mit gleichen Kategorien zählen gemeinsam). Je Gruppe
  `eta`/`late`/`minutes_left`, Reiter „Zeitplan“, Warnung „Frist in Gefahr“. Höchstens einmal pro Minute gerechnet.
- **Reihenfolge von Hand:** `QUEST_ORDER` (Kampagnen-IDs), `PUT /api/quest/order`; Planer `campaign_rank`
  (gereihte zuerst, Rest nach Frist). UI: Ziehen oder Pfeile im Abschnitt „Wird gefarmt“.
- **Tageslimit/Ruhezeit:** `QUEST_DAILY_MINUTES` (300), `QUEST_QUIET` (Vorgabe „02:00-08:00“, lokale Zeit; eingestellt seit 2026-12-14 „00:00-09:15“). Zähler
  `QUEST_DAY_USAGE` zählt jede gemeldete Player-Minute pro Kalendertag (überlebt Neustarts). Ist das Tageslimit
  erreicht, wird nichts geschaut, der Stand aber weiter gepflegt. In der Ruhezeit fragt das Modul seit
  2026-12-14 auch nichts mehr bei Twitch ab (ein Klick im Tab lädt den Stand einmal). **Achtung:** Limit unter dem Tagesziel einer Belohnung
  (z. B. 30 bei 60 min/Fenster) heißt „nie fertig“ – rollierende Fenster verfallen; der Zeitplan zeigt das.
- **Sammlung:** `GET /api/quest/collection` (Besitz + Herkunft aus laufenden Kampagnen + Datum aus den
  Modul-Events, dazu „fehlt noch“). Klick legt ein Abzeichen im Chat an: `POST /api/quest/badge`
  (`ChatSettings_SelectGlobalBadge {badgeSetID, badgeSetVersion}` / `…DeselectGlobalBadge`). Auswählen live
  geprüft 12.12. (pikachu und zurück auf unicorn-tachanka); Ablegen ungetestet.
- **Watch-Streaks:** `batchGetWatchStreaks` alle 30 min, Reiter „Streaks“. `QUEST_STREAK_RESCUE` (an): ist ein Streak
  ausgesetzt und der Kanal live, schaut das Modul dort 12 min (eigene Watch-Sitzung `kind: rescue`, je Kanal
  höchstens alle 6 h). **Ungeprüft**, ob Twitch das als Rettung wertet (am 12.12. war kein Streak ausgesetzt;
  seit 14.12. sind es sechs, siehe Abschnitt 2026-12-15);
  der Web-Client kennt für die Rettung auch VOD-Nachschauen (`suspendedWatchStreaks.recoveryScope`).
- **Spielgegenstände:** `rewards.isAccountConnected` steht nur in `dropsCampaign(id:)`, nicht in der Liste.
  `_probe_links` lädt den Stand je Spiel nach (nur solange der Filter „Spielgegenstände“ offen ist oder eine solche
  Kampagne freigegeben wurde; 24 h gültig). Verknüpfte Gruppen werden farmbar (Auto-Art „Spielgegenstände“,
  Default aus) und bei Status `CLAIMABLE` eingelöst: `claimDropRewards {dropInstanceID: "<userID>#<campaignID>#<groupID>"}`.
  **Einlösen ungetestet** — der Account hat kein verknüpftes Spielkonto (3 Stichproben: nicht verknüpft).
- **Ausgerollt 12.12. 18:49** (509ad5a, enthält auch 050358e: kein Miner-Absturz mehr beim Start). WG/Env geprüft,
  Modul schaut wieder, alle neuen Endpunkte liefern, Seite ohne JS-Fehler.
- Offen: Streak-Rettung und Einlösen von Spielgegenständen an einem echten Fall beobachten; Pliprin-Start nach dem Poké Ball.
- Trockenläufe im Container nur noch mit abgeschalteten Schreibern (siehe scratch `dry2.py`-Muster: `_log`,
  `set_list`, `set_setting` ersetzt).

## Neu (2026-12-12, „Badges“-Tab: alle Kampagnen mit Belohnungen/Bedingungen, echter Stand vor dem Schauen, Auto-Freigabe, Legendäre Emotes)

- **Auslöser/Bug:** Die neuen Pokémon-Kampagnen („Pokémon Holiday Collection“, seit 10.12.) hingen bei 0 min.
  Das Modul schaute Entwicklungen, die der Account nicht verdienen kann (Alpollo ohne Nebulak, Pliprin ohne
  Plinfa, Entoron/Lahmus/Relaxo ohne die Sub-Pokémon), je 2× ~10 min, dann 6 h Pause, endlos.
  Ursache: `self` in der Kampagnenliste ist ein Platzhalter und meldet `hasPreconditionsMet: true`.
- **Echter Stand = `DropChannelCampaignsProgress` eines Live-Kanals** (live geprüft 12.12.):
  `self: null` = Vorbedingung fehlt; Gruppe/Kampagne fehlt ganz = für den Account nicht verfügbar
  (Vorstufe, Region, Kontingent — z. B. „D&D Red Dragon Badge“ auch auf Drops-Kanälen nicht da);
  fertige Gruppen stehen als `CLAIMED` drin (auch Emotes, die kein Abzeichen-Set haben).
  Twitch liefert kein Feld, WAS die Vorbedingung ist → Evolutionskette steht von Hand in `quest.EVOLVES_FROM`.
- **Umbau Backend:** `quest_manager._probe` prüft je Kategorie-Gruppe einen Live-Kanal (alle 6 h, nach neuer
  Kampagnenliste und sobald sich der Abzeichen-Besitz ändert; höchstens eine Prüfung je 20 s). Seed-Lanes
  bekommen den echten Stand (`quest.apply_availability`); ungeprüfte Seeds werden erst geprüft, dann geschaut.
  Verzeichnis-Suche für Spiele-Kampagnen nimmt zuerst Kanäle mit `systemFilters: [DROPS_ENABLED]`.
- **Kampagnenmodell:** `parse_discovery` listet jetzt ALLE Kampagnen; je Gruppe Bedingung (watch/sub/event,
  Minuten × Tage, Subs), Belohnungen mit Art (`badge|emote|chest|code|item`), Kategorien, `startable`.
  `group_view` → Zustand je Gruppe (done/running/waiting/ready/locked/sub/item/manual), `campaign_bucket` →
  Abschnitt (running/active/available/blocked/subs/items/done/upcoming). Neue API `GET /api/quest/campaigns`
  (`?items=1` nimmt die reinen Spielgegenstand-Kampagnen dazu, sonst ~100 KB statt ~700 KB);
  `status` führt keine Kampagnen mehr.
- **Auto-Freigabe neuer Kampagnen:** Settings `QUEST_AUTO_NEW` (Default an), `QUEST_AUTO_TYPES`
  (Default badge, emote, chest), `QUEST_AUTO_MAX_MINUTES` (Default 240, je Belohnung = Minuten × Tage).
  Regel `campaign_decision`: von Hand aus > von Hand an > Spiel-Dauerfreigabe > begonnen > automatisch.
  Nur Kampagnen, bei denen reines Zuschauen reicht. Stand 12.12.: neun Kampagnen automatisch
  (RuneScape ×2, Dragonwilds, Warframe, Tarkov, OSRS, Sea of Thieves-Emote, WoT-Emote, Poké Ball).
- **Legendäre Emotes** (Twitch-Funktion seit 09.12., intern „Emote Leveling“, keine Drops-Kampagne):
  `LegendaryEmoteSeason(channelID: null)` liefert Sammlung (20 Emotes, 4 Seltenheiten) und ungeöffnete
  Kisten (`FREE|PAID|FTUE`). Anzeige im Tab; Knopf „Kisten öffnen“ → Mutation `EmoteLevelingOpenChests`
  (`{channelID, freeCount, paidCount, shouldOpenFtue}`). **Die Mutation ist NICHT live getestet** (aus den
  Web-Bundles rekonstruiert; Ergebnis kommt bei Twitch asynchron per PubSub `user-emote-chest-events.<id>`).
  Watch-Streak-Fortschritt Richtung Kiste gibt die API nicht her (Vergabe serverseitig).
  Stand patriQcs 12.12.: 1/20 Emotes (LULRare), 8 ungeöffnete Kisten (7 Premium, 1 normal).
- **UI:** Abschnitte, Filter nach Belohnungsart und Bedingung, Suche, je Belohnung Bild/Bedingung/Fortschritt
  und Klartext-Grund, warum sie nicht läuft („Braucht zuerst Plinfa. Herkunft: Poké Ball …“).
- Sub-Belohnungen und Spielgegenstände werden nur angezeigt, nie gefarmt (das Modul kauft keine Subs).
- **Ausgerollt 12.12.** (a4ecb17 + 7ffb7ad, Container per `update_container` neu erstellt, WG/Env geprüft).
  Live verifiziert: 7 gesperrte Pokémon-Stufen + D&D-Badge werden nicht mehr geschaut; erster echter Anstoß
  einer fremden Kampagne: „Return to RuneScape“ zählt (12/60 min nach ~12 min auf feyhnix).
- **Befund beim Ausrollen:** Nicht jede zählende Kampagne erscheint in `viewerRewardDropCampaignsInProgress`
  (RuneScape zählte, stand nie im Inventar) → erster Versuch endete als falscher „Stillstand“. Seit 7ffb7ad
  kommt der laufende Stand solcher Seed-Lanes aus dem Kanal-Fortschritt des geschauten Kanals (jede Minute).
- Nebenbei (050358e, **noch nicht im laufenden Container**): Miner stürzte beim Start mit ZeroDivisionError ab,
  wenn ein klassischer Drop im Inventar 0 Pflichtminuten hat (patriQcs, heilte sich per Auto-Restart selbst).
- Offen: Kisten-Öffnen live testen (Knopf im Tab; 8 Kisten liegen bereit); prüfen, ob die Pokémon-Stufe
  Pliprin nach Abschluss des Poké Balls (voraussichtlich 13.12. abends) von allein startet.

## Neu (2026-11-22, „Badges“-Tab farmt auch GTA VI — Kampagnen ohne Lane; dazu Kampagnen-Erkennung mit Freigabe; beides ausgerollt 22.11.)

- Auslöser: „GTAVI Launch Celebration“ (Kampagne `b7669f9e-c69c-4a9b-a3b2-36266c1bdfc0`, 18.11.–01.12.2026
  07:59 UTC). Reward-Gruppe „GTA DVD Drops“: WATCH 60 min je rollierendem 24-h-Fenster, 6 Wiederholungen,
  Kategorie Grand Theft Auto VI (ID 1867279146), **kein track/lane**, `isAutoProgressable: true`,
  `shouldCompleteAllRepeatsToEarn: false` → jeder volle Tag bringt sofort ein Ketten-Badge aus dem Pool
  (purple/bronze/silver/gold/diamond/miami-chain).
- **Kein Abholen nötig** (geprüft am Account: grantCount 2 ↔ bronze-chain + purple-chain in `availableBadges`).
  `claimDropRewards` braucht die Seite nur für DIRECT_ENTITLEMENT, `selectDropsRewardOption` nur für
  CODE-Belohnungen (die verlosten Spielcodes; die farmt das Modul nicht).
- Umbau: `quest.py` nimmt tracklose WATCH-Gruppen an, wenn sie an Kategorien hängen (kanalgebundene
  Streamer-Badges bleiben draußen). `Lane.key` (Lane-ID, tracklos Gruppen-ID) für Sperren/Stall-Zähler,
  Planer: früheste Kampagnenfrist zuerst, tracklos nie `SetProgressionTrackSelection`. Deckel skaliert
  („fehlende Minuten + 15“, sonst hätte der 35-min-Deckel die 60-min-Tage abgebrochen). Fenster-Neustart
  (Zähler springt zurück) gilt nicht mehr als Stillstand.
- „Ultimate Reward“ (Golden Iguana: alle 6 Ketten + die 6 Sub-Belohnungen) steht nur in
  `DropChannelCampaignsProgress`, nicht im Inventar; wird vom zuletzt geschauten Kanal dazugeholt und
  bleibt „gesperrt“, bis Twitch `hasPreconditionsMet` meldet. **Ungeprüft**, ob dafür nach den 6 Ketten
  noch einmal 60 min nötig sind oder Twitch sie direkt vergibt — das Modul schaut sie, sobald sie offen ist.
- Stand patriQcs am 22.11.: 2/6 Tage (von Hand geschaut), alle 6 Sub-Belohnungen vorhanden; heutiges
  Fenster voll bis 23.11. 12:04 UTC. Es fehlen 4 Tage → fertig ca. 26.11.
- UI: Kampagnen-Karte (Tage, Minuten, Pool-Badges mit Besitz), Mobile-Nav läuft nicht mehr aus der Seite.
- Ausgerollt 22.11.: Commit 4948fd5, Container per `update_container` neu erstellt, `QUEST_ENABLED=1`.
  Status live: GTA DVD Drops 2/6, Pause bis 23.11. 12:04 UTC.
- Offen: am 23.11. ab 13:04 im Verlauf prüfen, dass die GTA-Minuten zählen (heute nicht prüfbar, Tag war voll).
- Kampagnen-Erkennung (22.11., auf Wunsch „neue Kampagnen anzeigen, per Klick freigeben“):
  - Alle 6 h `NewAllCampaignsPage { dropsCampaigns(includeUpcoming: true) }` (~590 KB, 147 Kampagnen).
    Fast alles sind Spielgegenstände (`DIRECT_ENTITLEMENT`); gelistet werden nur Kampagnen mit
    Schau-Gruppe + Kategorie + Belohnung bei Twitch (BADGE/POOL). Am 22.11. waren das fünf:
    GTA VI, Pokémon Evolutions, Pokémon Night Out, Payday 3, OSRS.
  - `self` in dieser Liste ist ein Platzhalter (immer 0 min, Vorbedingung „erfüllt“), auch bei GTA mit
    echtem Stand 2/6. Also nur zum Entdecken/Anstoßen; Fortschritt kommt weiter aus dem Inventar.
  - Regel `quest.campaign_state`: von Hand aus > von Hand an > Dauerfreigabe Spiel/Marke > schon im
    Inventar; sonst „neu“ (wird nicht gefarmt). Settings `QUEST_CAMPAIGNS_ON/OFF`, `QUEST_AUTO_KEYS`,
    `QUEST_CAMPAIGNS_SEEN` (JSON-Listen). API `POST /api/quest/campaign`, `POST /api/quest/auto`.
  - Freigegebene, noch nicht begonnene Kampagnen werden als „Seed“-Lanes angestoßen, bis Twitch sie im
    Inventar führt. Nicht angestoßen: künftige, Spielgegenstände, tracklose Gruppen ohne Auto-Fortschritt
    (Abschluss-Belohnungen), Kampagnen, deren Abzeichen schon alle im Besitz sind.
  - Live 22.11.: gelistet GTA VI (an), Payday 3, OSRS, Pokémon Evolutions (alle „neu“). Pokémon Night Out
    (Gastly) steht als „von Hand beginnen“ in der Liste (`startable: false`): Track ohne Lane, nicht anstoßbar, endet 23.11.
    So werden auch künftige Kampagnen in unbekannter Form angezeigt statt weggefiltert. Dem Account fehlen deshalb
    Nebulak/Alpollo/Gengar; fertige Kampagnen fallen aus dem Inventar (Pokémon Evolutions steht nicht mehr drin).
  - Ungeprüft: ein echter Anstoß einer fremden Kampagne (noch keine freigegeben).

## Neu (2026-11-04, „Badges“-Tab: Pokémon-Reward-Drops für den Hauptaccount — implementiert, Tests grün)

- Twitchs Pokémon-Chat-Badges laufen über das neue Reward-Drops-System (`DropsCampaign.rewardGroups`,
  Track/Lane, 20 min × 3 Tage je Stufe), nicht über die alten `timeBasedDrops`. Recherche + Mechanik:
  `PLAN-POKEMON-BADGES.md`.
- `backend/quest.py` (Parsen/Planen/Kanalwahl/Payload, reine Logik, `tests/test_quest.py`),
  `backend/quest_manager.py` (Thread: Fortschritt pollen, Lane per `SetProgressionTrackSelection` wechseln,
  eigene Watch-Beacons für einen Live-Kanal aus dem Tarn-Pool in zählender Kategorie, Lane-Rotation,
  Stall-Fallback, Pause bis Fensterablauf), `backend/routers/quest.py` (`/api/quest/config|status|select|refresh`).
- UI: Tab „Badges“ mit Evolutionslinien (Badge-Bilder von Twitch), Tages-Punkte, Minutenbalken, manueller
  Lane-Wahl, Einstellungen (Account, Reihenfolge, Kanal-Pool, Deckel) und Verlauf.
- Default AUS (`QUEST_ENABLED` in den AppSettings); Thread-Flag `QUEST_MANAGER_ENABLED` (Env, Default an).
- Deployed + live verifiziert 2026-11-04 22:16 (f57c6e4): Zählung nur über Player-Events an die Edge-Tracking-URL
  aus dem Master-Manifest (Spade-Beacon zählt für Reward-Drops nicht, siehe PLAN-POKEMON-BADGES.md Abschnitt 3);
  Glutexo abgeschlossen, Glurak läuft. Stufen einer Linie teilen die Lane-ID → Sitzung = group_id.
- Lane-Rotation live bestätigt 22:36: Glurak Tag 1 voll → automatischer Wechsel auf Pikachu, zählt sofort weiter
  (bis zu 4 Lanes × 20 min pro Tag). Stall-Schwelle wieder auf 10 min (AppSetting QUEST_STALL_MINUTES).
- Tests lokal: `.venv/bin/python -m pytest tests` (pytest nur in der lokalen venv, nicht im Image).

# STAND — Web-Redeem (Stand: 2026-07-04)

## Neu (2026-07-09, „Wetten"-Tab: All-in auf Kanalwetten — implementiert + lokal getestet)

Neuer Manager-Tab **Wetten** (`frontend/src/pages/Predictions.tsx`, Route
`/wetten`): Der Operator wählt EIN Ergebnis der aktiven Kanalwette (Prediction)
eines Kanals; dann setzen **alle aktivierten Accounts außer einer
Ausschlussliste (Default: `patriqcs`)** ALLE ihre Kanalpunkte auf genau dieses
Ergebnis — direkt aus dem Backend per OAuth-Token + Proxy je Account (Muster
redeem/heist), die Miner-Prozesse bleiben unberührt (`make_predictions` bleibt
aus).

- **Backend:** `backend/prediction.py` (GQL: Volltext-Query
  `activePredictionEvents` — live gegen Twitch verifiziert; Mutation
  `MakePrediction` über den bewährten Persisted-Hash des Miners mit
  Volltext-Fallback; All-in-Runde als Hintergrund-Thread mit
  Zufalls-Reihenfolge + Jitter 1–4 s zwischen Accounts, Limits 10 / 250 000
  Punkte, Stopp bei Sperre/Abbruch) + Router `backend/routers/predictions.py`
  (`/api/predictions/{config,active,balances,bet,run,cancel}`).
- **UI:** Wette laden (pollt alle 7 s), Outcome-Karten (Pool/Anteil/Quote),
  Punktestände aller wettberechtigten Accounts auf Knopfdruck (parallel),
  Bestätigungsdialog, Live-Fortschritt pro Account, Abbrechen-Button,
  Einstellungen (Ausschlussliste, Jitter). Jede Wette landet als
  Event-Typ `prediction` in den Account-Logs.
- Es läuft max. EINE Wett-Runde gleichzeitig; vor dem Start wird live
  verifiziert, dass die Wette noch offen ist und das Ergebnis dazugehört.
- **Wett-AGB (`MUST_ACCEPT_TOS`) — automatisch gelöst:** Frische Accounts geben
  beim ersten Einsatz `MUST_ACCEPT_TOS` (Wett-AGB nie akzeptiert). Die echte
  Twitch-Web-Mutation dafür wurde per Playwright aus dem Prediction-Chunk
  extrahiert und live verifiziert: `updateUserPredictionSettings(input:
  {hasAcceptedTOS:true, isTemporaryChatBadgeEnabled:true})` (Operation
  `AcceptPredictionTermsMutation`), account-global und dauerhaft. `make_prediction`
  akzeptiert bei `MUST_ACCEPT_TOS` jetzt automatisch die AGB und wiederholt den
  Einsatz einmal — **kein manueller Website-Login mehr nötig**. Live bestätigt
  (Account fieserknut): nach Auto-Accept ging der 10-Punkte-Testeinsatz durch
  (`error=None`). Der Rest-Fehlerfall (Token abgelaufen) wird im UI als „🔒 …"
  markiert. Achtung: `MakePredictionInput` hat KEIN Zustimmungs-Feld — die
  Zustimmung ist zwingend die separate Mutation.
- **Anti-Detection der Wett-Requests:** (1) **TV-Fingerprint** — die Requests
  tragen die TV-Miner-Signatur des Accounts (TV-Client-Id + `ua_app` als
  User-Agent + `X-Device-Id` + Client-Version + Client-Session-Id) statt
  Web-Client-Id ohne UA; der Token ist für den TV-Client ausgestellt, damit sind
  die Wetten von normalem Miner-GQL nicht unterscheidbar (live verifiziert).
  (2) **Einsatz-Streuung** pro Account (Default 70–100 % statt 100 %).
  (3) **Breiteres Zeitfenster** (Default 3–15 s, lock-sicher gestaucht).
- **Audit-Fixes (2026-07-09, deployed):** Die Fingerprint-Unstimmigkeit wurde
  auf ALLE Backend-Twitch-Requests ausgeweitet — manuelles + Master-Einlösen,
  Chat-Einlösen, Web-Redeem und der Heist-Live-Check tragen jetzt die TV-Signatur
  (zentraler `redeem.fp_headers()`). Zusätzlich: Heist/Chat/Web-IRC von Klartext
  6667 auf **TLS 6697** umgestellt (direkt + socks-Proxy live getestet), und der
  stream_gate-Live-Check nutzt die volle TV-Signatur. Details:
  Memory `project-backend-gql-fingerprint-audit`.
- **Tarn-Streamer (Anti-Bot):** Jeder Account beobachtet zusätzlich zu den
  Farm-Streamern eine stabile, pro Account unterschiedliche Auswahl großer
  deutscher Kanäle (Default 3 aus einem Pool von 22; `backend/cover.py`). Der
  Miner folgt/abonniert sie automatisch → diverse Follows/Abos/Watch-Minuten
  statt „schaut nur j4nkttv"-Muster. Farm-Streamer bleiben priorisiert; das
  Stream-Gate triggert weiterhin nur auf die Farm-Streamer. Konfigurierbar unter
  Einstellungen → „Tarn-Kanäle". Details: Memory `project-cover-streamers`.
- **Offline-Präsenz:** Bei Farm-Offline bleibt eine kleine, rotierende Minderheit
  (Default 2, nur etablierte Accounts) für ein zufälliges Fenster (~1,5–3 h)
  online und schaut die Tarn-Kanäle, danach gehen auch die letzten aus (kein
  24/7). Im `stream_gate` (`_offline_presence_loop`), konfigurierbar
  (Offline-Präsenz + Offline-Fenster); 0 = altes Verhalten (alle stoppen).
- **Ausschluss von der Tarn-Mechanik:** Accounts in `COVER_EXCLUDE` (Default
  `patriqcs`, kommasepariert) bekommen KEINE Tarn-Kanäle und werden nie als
  Offline-Präsenz genutzt — der echte Hauptaccount bleibt sauber/real. UI-Feld
  „Ausgeschlossene Accounts" in der Tarn-Kanäle-Karte. Verifiziert:
  patriqcs → nur `['j4nkttv']`.
- **Frühwarn-Auto-Pull (Ban-Signale):** Bei einem Ban-Signal wird der Account
  sofort gezogen, statt endlos zu reconnecten. Engine loggt den PubSub-Close-Grund
  → `miner_runner.BanSignalReporter` meldet `security`-Close (Sperre) bzw.
  `ERR_BADAUTH` als `ban_signal`-Event; Backend deaktiviert (security) bzw.
  stoppt + needs_login (badauth). `config.AUTO_PULL_ENABLED` (Default an).
- **Tag/Nacht-Rhythmus:** Jeder Account hat ein stabiles, pro Account versetztes
  Schlaf-Fenster in der tiefen Nacht (~23–02 Uhr Europe/Berlin, Default 7 h;
  `backend/diurnal.py`) — schläft → wird nicht hochgefahren, keine Offline-Präsenz,
  wird beim Einschlafen gestoppt. Abend-Streams unberührt. Ausgenommen sind alle
  Accounts der Tarn-Ausnahmeliste (`COVER_EXCLUDE`, eingestellt „patriqcs"): der Miner des
  Hauptaccounts läuft, solange der Kanal live ist, auch nachts.
  Konfigurierbar unter Einstellungen → „Tag/Nacht-Rhythmus".
- **Farm-Slot-Schutz:** j4nkttv behält im Watch-Loop (max. 2 Kanäle) immer einen
  Slot — Tarn-Kanäle mit frischer Watch-Streak können ihn nicht mehr verdrängen
  (`Twitch.protected_streamers`, aus internal `farm_streamers`).
- **Watch-Monitor-Ausnahme:** cover-excludierte Accounts (patriqcs) werden nicht
  mehr wegen „earned 0 vs. Kohorte" neugestartet (patriqcs' Kontostand schwankt
  durch Wetten/Heist → False-Positive; er schaut+verdient nachweislich).
- **Dashboard-Punkte = nur Farm-Streamer:** Der gemeldete Kontostand zählt nur
  noch j4nkttv (nicht die Summe inkl. Tarn-Kanäle). Live verifiziert.
- Recherche-Ergebnis (Ban-Vermeidung): größter offener Hebel ist die **IP**
  (Datacenter/Mullvad → Residential, eine feste IP pro Account) + entzerrte
  Account-Erstellung + Telefon-Verify — operativ, nicht Code. Chat-Aktivität als
  Anti-Bot-Maßnahme wurde bewusst NICHT umgesetzt (koordinierter Bot-Chat ist
  selbst ein Viewbot-Signal/Chat-Ban-Risiko).

## Neu (2026-07-08, „Account anlegen"-Tab — implementiert + lokal getestet)

Neuer Manager-Tab **Account anlegen** (`frontend/src/pages/CreateAccount.tsx`,
Route `/account-anlegen`) zum sauberen Erfassen neuer Twitch-Accounts:
Username / E-Mail (optional) / Passwort + feste **DE-Relay-Zuweisung** (belegt/5)
+ Rollen-Checkboxen + Erstellungs-Checkliste (Anti-Detect-Profil, IPv6 aus,
E-Mail-Verify statt Telefon). Nutzt den bestehenden `POST /api/accounts` — neu
ist nur das optionale Feld **`signup_email`** (Account-Model + `_ensure_columns`
+ `AccountCreate.email`/`AccountRead.signup_email`), rein zur Übersicht.
Verworfen: die Signup-Bridge (Mullvad-SOCKS5 an den Browser) — Accounts werden
über den heimischen DS-Lite-Anschluss (Residential-IP, bessere Signup-Reputation)
erstellt, nicht über Datacenter-Mullvad. Details siehe Memory.

## Neu (2026-07-08, Anti-Detection Teil 2 — deployed + live getestet)

Nach der ersten Anti-Detection-Runde (unten) zwei weitere Maßnahmen:

- **Geo-Matching (DE-Relays):** Der geminte Streamer ist deutsch → Zuschauer-Exit-IPs
  sollen zur Stream-Region passen. Die 30 vorhandenen Mullvad-Relays sind bereits
  ALLE DE (Frankfurt/Berlin/Düsseldorf); der Import-Default (`MullvadImport.country_code`)
  ist jetzt zusätzlich fest auf `"de"` (Frontend-Default war schon "de"), damit
  versehentlich keine Nicht-DE-Relays dazukommen. Hinweis: Mullvad bleibt Datacenter-IP
  — Geo passt, aber Residential-IPs wären der nächste (teure) Schritt.
- **Variable Session-Anwesenheit** (`backend/stream_gate.py`, Churn-Loop): Während ein
  Streamer live ist, wird gelegentlich EIN Account für eine zufällige Weile pausiert
  und wieder gestartet, damit nicht alle exakt dieselbe Start-bis-Ende-Watchdauer
  haben (ein Bot-Tell). Konservativ: nie unter `SESSION_CHURN_MIN_PRESENT` (1) laufend,
  max. `SESSION_CHURN_MAX_CONCURRENT` (1) gleichzeitig pausiert. **Raid-Bonus bleibt
  sicher:** JoinRaid feuert bei stream-down sofort (1–5s), das Gate stoppt aber erst
  nach ~3 Min Offline-Hysterese — der Raid wird also immer geclaimt. ENV:
  `SESSION_CHURN_ENABLED/INTERVAL(300s)/PROB(0.2)/MIN_PRESENT(1)/MAX_CONCURRENT(1)`,
  `SESSION_PAUSE_MIN/MAX` (300/1500s).
- **Beobachtbarkeit:** Backend-/Gate-Logs gehen jetzt auf stdout (`docker logs`),
  inkl. „Stream gate started", „detected LIVE → ramping up", „session pause/resume".

## Neu (2026-07-08, Anti-Detection Teil 1 — deployed + live getestet)

Drei Ebenen gegen Bot-Erkennung (Kontext: Ban-Welle 08.07., alle Alts gesperrt).
Live verifiziert: voller online↔offline-Zyklus (shlorox-Test), Accounts fahren
gestaffelt hoch/runter, Raid-Hysterese greift.

- **Stream-Live-Gate** (`backend/stream_gate.py`, ersetzt den blinden Boot-
  Autostart): Accounts laufen NUR NOCH, wenn ein konfigurierter Streamer wirklich
  live ist. Zentraler Live-Poll (EIN Request, nicht pro Account) via GQL; geht der
  Stream live → Accounts **gestaffelt** hochfahren, geht er offline → gestaffelt
  runterfahren. Asymmetrische Hysterese: online sofort, offline erst nach 3 Checks
  (~3 Min, gegen kurze Stream-Drops), Poll-Fehler → fail-open (Mining läuft
  weiter). **Wichtig für Betrieb:** Wenn der Kanal offline ist, sind die Accounts
  jetzt bewusst gestoppt — das ist gewollt, kein Fehler.
  ENV: `STREAM_GATE_ENABLED` (Default true), `STREAM_GATE_CHECK_INTERVAL` (60s),
  `STREAM_GATE_OFFLINE_CONFIRM` (3), `STREAM_GATE_FAILOPEN_AFTER` (3),
  `STREAM_GATE_RAMP_STEP_MIN/MAX` (20/90s), `STREAM_GATE_DRAIN_STEP_MIN/MAX` (10/45s).
- **Timing-Jitter** (Engine): Bonus-Claim (bisher sofort/ms → 2–12s, größter Tell),
  Raid-Join (1–5s), Moment-Claim (1–6s) laufen jetzt verzögert über daemon-Timer
  (blockieren den WS-Handler nicht); Watch-Kadenz ±15% statt fixem 20/N-Raster;
  Bet-Zeitpunkt leicht früher-jittered. Jeder Account würfelt unabhängig →
  De-Synchronisierung. ENV: `MINER_JITTER_CLAIM/RAID/MOMENT/BET` je als „lo,hi".
- **Warm-up für neue Accounts** (`created_at` → `internal.py` →
  `MINER_ACCOUNT_AGE_DAYS`): frische Accounts wetten die ersten Tage NICHT
  (`MINER_WARMUP_BET_DAYS`, Default 7) und kommen im Stream-Gate-Ramp später dran
  (ältere zuerst). Unbekanntes Alter → als etabliert behandelt (kein Effekt).

## Neu (2026-07-04, implementiert, noch NICHT committet/deployed)

- **Offener Zugang (ohne Login)**: Checkbox auf der Manager-Seite
  „Webseite-Einlösen" (`WEBREDEEM_PUBLIC`, Standard aus). Wenn an, sieht jeder
  mit der URL die Belohnungen und kann **ohne Anmeldung einlösen**; anonyme
  Einlösungen erscheinen als „Gast" (Trigger-Log + Chat-Ansage). Login bleibt
  parallel möglich. Rate-Limits/Cooldowns unverändert.
- Betroffen sind BEIDE Images: Manager (Backend + Manager-UI) und
  `:webredeem` (statisches JS) — nach dem Push also beide Container updaten.

## Kurzfassung

**Alles LIVE und verifiziert.** Die öffentliche Redeem-Webseite läuft unter
**https://redeem.patriq.de** (eigener Container `twitch-miner-webredeem` auf
Unraid, Host-Port **8822**, hinter Cloudflare Tunnel, OHNE Zero-Trust — die
Seite hat eigenen Login). Gesteuert wird alles im Manager unter
**https://miner.patriq.de/web-redeem** („Webseite-Einlösen").

Working tree ist sauber, alles auf `master` gepusht (HEAD `bdb340d`), beide
CI-Workflows grün, beide Container auf Unraid laufen mit den aktuellen Images.

## Was heute gebaut + deployed wurde (6 Commits)

1. `9111401` **Backend-Modul**: `web_redeem{,_manager}.py` — Koordinator ohne
   IRC (Balance/Katalog-Cache alle 45 s), synchroner `trigger()` mit
   richest-free-Rotation über Accounts mit neuem Flag `web_redeemer`; teilt
   die Cooldowns mit Chat-Redeem über `redeem.py` (kein Doppel-Feuern).
   Token-geschützte öffentliche API `/api/public-redeem/*`
   (Token: `/data/webredeem_token` bzw. Env `WEBREDEEM_TOKEN`).
2. `6f4019e` **Webseiten-Benutzer + Chat-Ansage + Manager-UI**: `WebUser`
   (scrypt-Hashes, In-Memory-Sessions 7 Tage gleitend — Manager-Neustart
   loggt alle aus; Login-Throttle 5 Fehlversuche → 60 s). Admin: anlegen /
   Passwort-Reset (erzwingt Änderung) / löschen. Abschaltbare **Chat-Ansage**
   „{user} hat {reward} eingelöst" über eigenen Ansage-Account (HeistIRC).
   Neue Manager-Seite `/web-redeem` mit Status, Items, Branding, Accounts,
   Benutzern, Token.
3. `c746a6e` **Öffentlicher Container** (`webredeem/`, `Dockerfile.webredeem`):
   FastAPI-Proxy (einziges internetfähiges Stück, Token bleibt serverseitig,
   Per-IP- + globale Rate-Limits, läuft als non-root) + statische Seite
   (vanilla JS, Twitch-Dark, j4nkttv-Branding, Punkte-Anzeige,
   Cooldown-Countdowns, Passwort-Selbstservice).
4. `ea13b9f` **Deployment**: CI `deploy-webredeem-ghcr.yml` (Image-Tag
   `:webredeem` im selben GHCR-Package), `unraid-template-webredeem.xml`,
   Setup-Doku `WEBREDEEM.md`.
5. `5a9e1a2` **Selbstregistrierung mit Freischaltung**: „Konto erstellen" auf
   der Seite → `WebUser.approved=false` → Login erst nach Freischaltung im
   Manager (Badge „X Anfrage(n) offen", Freischalten-/Ablehnen-Buttons,
   10-s-Auto-Refresh). Limits: 3 Registrierungen/h/IP, max. 50 offene
   Anfragen. Migration: Bestandsbenutzer bleiben approved (DDL-Default 1).
6. `bdb340d` **Cache-Fix**: Cloudflare cached .js/.css ~4 h am Edge → nach
   Deploys lief altes JS („Konto erstellen tat nichts"). Jetzt Content-Hash
   in den Asset-URLs (`?v=<hash>`, automatisch beim Container-Start
   berechnet) + `immutable` für Assets + `no-cache` fürs HTML → jeder
   zukünftige Deploy erreicht Browser + Edge sofort, kein Purge nötig.

## Live-Zustand (heute Abend verifiziert)

- Modul **aktiv**: Channel `j4nkttv`, 10 Items (SHOOT 25 P … High voice 300 P),
  16 Web-Einlöser-Accounts, ~530k Punkte gesamt.
- Benutzer: `derletztemachtslichtaus`, `jay_be_94`, `patriQ`, `11MinutenGames`
  (alle freigeschaltet; Test-Accounts von mir wieder gelöscht).
- E2E öffentlich getestet: Registrierung → Login-Sperre → Freischaltung →
  Login → Katalog mit Items/Punkten. **Echte Einlösung bewusst NICHT
  getestet** (würde live im Stream auslösen) — erster echter Klick steht aus.
- Chat-Ansage: implementiert, aber noch **aus** (Haken + Ansage-Account auf
  der Manager-Seite setzen, wenn gewünscht).

## Betrieb / Wartung

- **Update-Prozedur Manager (seit 2026-12-13):** push auf `master` → CI baut →
  `bin/rollout.sh` (rollt nur aus, wenn kein Account läuft, und prüft danach Tunnel,
  Ports und Startlog). Nur Quest-Modul oder Frontend geändert: `bin/quest-hot.sh`
  (kein Neustart der Accounts). Ohne Zutun erstellt Unraids Auto-Update den Container
  täglich um 06:45 Uhr aus dem neuesten Image neu. Details im Abschnitt vom 13.12. mittags.
- **Update-Prozedur Webseite:** push auf `master` → CI baut → auf Unraid `docker pull` +
  Container neu erstellen. Image `…:webredeem`, Env `MANAGER_URL=http://192.168.178.60:8844`,
  `REDEEM_TOKEN` (liegt in `/mnt/user/appdata/twitch-miner-manager/webredeem_token`),
  `-p 8822:8080`. dockerMan-Template `my-twitch-miner-webredeem.xml` +
  Autostart sind eingerichtet.
- Manager-Neustart = alle Webseiten-Sessions abgemeldet (gewollt simpel);
  Benutzer loggen sich einfach neu ein.
- Cloudflare: Public Hostname `redeem.patriq.de → http://192.168.178.60:8822`
  ist im Zero-Trust-Dashboard angelegt (Tunnel token-basiert; der API-Token in
  `~/.cf_token` hat KEINE Tunnel-Rechte — Tunnel-Änderungen übers Dashboard).

## Offene Punkte

1. Ersten **echten Redeem-Klick** auf der Seite machen (z. B. SHOOT, 25 P) und
   im Manager unter „Letzte Auslösungen" gegenprüfen.
2. Optional **Chat-Ansage** aktivieren (Ansage-Account wählen; „Chat-Verbindung
   testen" gibt es auf der Chat-Einlösen-Seite).
3. Optional: Items/Cooldowns nach den ersten Live-Erfahrungen nachjustieren
   (zusätzlich gelten die Cooldowns der Seite „Einlösen" pro Account/global).

## 2026-12-13 nachts: Ausbaustufe 3 (913c3c3, Korrektur danach) – ausgerollt 01:09 Uhr

Zehn Punkte, alle per Schalter im Reiter „Einstellungen“ (Karte „Automatik“), Standard an:

1. **Natürliches Schauverhalten** (`QUEST_HUMANIZE`): Sitzung läuft nach dem Tagesziel 1,5–8 min
   aus (`watch["free"]`, `_keep_free`), danach 30–240 s Pause (`_rest_until`).
2. **Kanal-Vorabprüfung** (`QUEST_PRECHECK`, `_precheck`): `DropChannelCampaignsProgress` des
   Kanals muss die Gruppe führen; nach 3 Ablehnungen in Folge für die Belohnung ausgesetzt.
3. **Bündeln** (`QUEST_BUNDLE`): `bundle_score`/`rank_categories` wählen Kanal/Kategorie, in der
   am meisten mitzählt; nach einem Tagesziel wird die Sitzung umgehängt (`_retarget`).
4. **Mehrtages-Belohnungen zuerst** (`QUEST_FRESH_FIRST`, `campaign_rank`): vor einmaligen,
   außer Frist < 48 h; Reihenfolge von Hand geht vor.
5. **Sub-Ratgeber** (`GET /api/quest/subs`, `sub_advice`): Kategorien nach Zahl offener
   Sub-Belohnungen. Ob ein Sub mehrfach zählt, misst das Modul seit 13.12. mittags selbst mit.
6. **Zustand dauerhaft** (`QUEST_STATE`): Sperren, schlechte Kanäle, Stillstände. Das Laden
   funktionierte erst ab dem Fix vom 13.12. mittags (siehe unten).
7. **Linien-Reihenfolge** (`track_lines`, `PUT /api/quest/lines`, Karte im Reiter Kampagnen):
   automatisch begonnene zuerst, dann kürzeste; von Hand per Pfeil.
8. **Streak-Kanäle bevorzugen** (`QUEST_STREAK_CHANNELS`): live Streak-Kanäle kommen in den Pool.
9. **Sammlungs-Historie** (`QUEST_HISTORY`, `_remember`): Datum/Kampagne für alles ab jetzt.
10. **Störungs-Banner** (`status.alerts`): Fehler > 10 min, Stillstands-Pausen, 30 min ohne
    gezählte Minute, Frist in Gefahr.

Messungen zu den Great Balls (drei gleiche Belohnungen einer Kampagne):
- Ein Ball anderer Kampagne/Linie zählt gleichzeitig mit (Poké Ball, Pliprin).
- Der zweite Great Ball zählt NICHT, solange der erste läuft (18 min auf zwei Kanälen bei 0,
  während Pliprin dort zählte) -> `twin_queued`: unberührte Zwillinge warten, bis der laufende
  ganz fertig ist. Rechnerisch 3 x gut 2 Tage. Zählt Twitch doch früher, öffnet die Regel
  von selbst (Fortschritt > 0).
- Bälle werden nicht „geöffnet“; Hype-Truhe ist nur eine Animation.
- Emote-Kisten aus Subs wurden im Regelbetrieb automatisch geöffnet (3 Stück).
- Pliprin-Linie hat der Nutzer selbst im Chat gewählt; die Linienwahl durchs Modul wurde am
  13.12. mittags live geprüft (siehe unten).

Geprüft: 77 Tests, Ablauf-Simulation (Scratch), tsc/vite, Live-Seite Desktop+Mobil ohne
JS-Fehler, Tunnel nach Recreate. Ungeprüft im Echtbetrieb: Auslaufen/Pause über mehrere
Sitzungen, Vorab-Prüfung bei Kanälen ohne Drops, Streak-Kanal-Wahl, Banner im Fehlerfall.

Nachtrag 01:47 Uhr (Fix nach Ausrollen): Das Inventar führt bei einer begonnenen Kampagne
nur die gewählte Linie. Entoron/Lahmus/Relaxo/Impoleon tauchten nur auf, solange der zuletzt
geschaute Kanal ein Just-Chatting-Kanal war – nach einem Spiele-Kanal fehlten sie und wären
nie gewählt worden. `parse_campaigns` nimmt Linien-Gruppen (mit `track`) jetzt immer aus der
Kampagnenliste dazu. Live geprüft: alle fünf Linien stehen in der Karte.
Die Ablauf-Simulation ist seit 13.12. mittags ein fester Test (siehe unten).

## 2026-12-13 mittags: Nachbesserung (Simulation als Test, Einzel-Neuladen, Sub-Messung, Linien-Test)

**Ausgerollt:** 13:14 Uhr `08a75b0` mit `bin/rollout.sh` (kein Account lief, alle Prüfungen
grün). 13:16 Uhr `e7d1431` (Punkt 5) mit `bin/quest-hot.sh` nachgeladen: Container und der
inzwischen gestartete Miner-Prozess liefen weiter (Startzeit und Prozess-ID unverändert).
Beide Image-Builds sind grün; Unraids Auto-Update erstellt den Container am 14.12. um
06:45 Uhr aus `e7d1431` neu, damit ist die Abweichung zwischen Image und laufendem Code weg.

**1. Ablauf-Simulation als fester Test.** `tests/questsim.py` stellt Twitch auf GQL- und
HTTP-Ebene nach (Inventar, Kanal-Fortschritt, Kampagnenliste, Verzeichnis, Linien-Auswahl,
Player-Events) und fälscht die Uhr; Manager, Parser, Planer und Datenbank laufen echt
(`tests/conftest.py` legt die DB in ein Wegwerf-Verzeichnis, nie in `data/`).
`tests/test_quest_flow.py` spielt damit ganze Tage: Holiday-Kampagne über 10 Tage, Linien-
Wechsel nach Freischaltung, Bündeln/Auslaufen/Pause, Vorab-Prüfung, Stillstand mit Neustart,
Neustart mitten in der Sitzung, Sub-Messung. Aufruf: `.venv/bin/python -m pytest tests`
(gut 30 s; `tests/test_bin_scripts.py` prüft die beiden Skripte aus Punkt 2 gegen Attrappen
für ssh, curl und gh). Die Zählregeln des nachgestellten Twitch sind die Messungen aus diesem Dokument;
eine GQL-Operation, die das Fake nicht kennt, lässt den Test absichtlich scheitern.
Gegenprobe: Mit zurückgedrehtem Fix von 01:47 Uhr wird der Linien-Test rot.

Was die Simulation gleich gefunden hat:
- **Zustand überstand Neustarts nie** (seit 913c3c3): `_state_dump` schrieb `isoformat()`,
  `_load_state` las mit `quest._parse_dt` (nur Twitchs Schreibweise) und verwarf jeden
  Eintrag still. Sperren, schlechte Kanäle und Stillstands-Pausen waren nach jedem Recreate
  weg. Behoben (`quest.from_iso`).
- **Leere Kanal-Antwort als „nicht verfügbar" gewertet:** Kanäle ohne aktivierte Drops
  liefern einen leeren Kanal-Fortschritt (live nachgemessen). `_probe` sperrte die
  Belohnung dann 6 h. Behoben in `e7d1431` (Punkt 5).

Nebenbei: `quest.get_config` liest alle Einstellungen in einer Abfrage statt in gut 30
(lief in jedem 5-Sekunden-Tick); die Tarn-Kanäle werden nur noch geladen, wenn der eigene
Pool leer ist. Uhr-Zugriffe des Managers laufen über `_now()`/`_local_now()`, eine
Schleifenrunde ist `_cycle()`.

**2. Weniger Neustarts.** Entscheidung des Nutzers (13.12.): Regel + Einzel-Neuladen.
- `bin/rollout.sh`: volles Ausrollen (wartet auf den Image-Build, `update_container`,
  danach Pflicht-Prüfungen: Image-Stand, NET_ADMIN/tun, Ports, Startlog, WireGuard-Handshake,
  Mullvad-Gateway). Rollt nur aus, wenn kein Account läuft; `--wait` wartet darauf, `--force`
  übergeht es, `--check` macht nur die Prüfungen. Meidet Unraids Auto-Update (täglich
  06:45 Uhr) und das Appdata-Backup (montags 07:30 Uhr und solange dessen Prozess läuft);
  beide Zeiten liest das Skript vom Host (berichtigt am 14.12., siehe dort).
- `bin/quest-hot.sh`: tauscht `backend/quest.py`, `backend/quest_manager.py` und das gebaute
  Frontend im laufenden Container und lädt das Quest-Modul neu; die Miner-Prozesse laufen
  weiter. Nur für gepushte Stände und nur, wenn sich seit dem laufenden Stand nichts anderes
  geändert hat (sonst Abbruch mit Verweis auf `rollout.sh`). Übersetzt den Code vorher mit
  dem Python des Containers; lädt er nicht, kommen die im Speicher laufenden Dateien
  (`*.good`) zurück. Der Stand wird erst nach geglücktem Laden vermerkt; ein abgebrochener
  Lauf wird vom nächsten nachgeholt. Das Frontend wird erst danach kopiert.
- Mechanik: `backend/quest_reload.py` (`reload()` hält den Manager an, lädt beide Module
  neu, startet einen frischen Manager; bei Fehlern läuft der alte Code weiter),
  `POST /api/quest/reload`, `GET /api/quest/runtime`. Router und `main.py` holen den Manager
  bei jedem Aufruf frisch (`qm.quest_manager`). Der laufende Stand steht im Reiter
  Einstellungen ganz unten (Image-Commit aus `IMAGE_REV`, nachgeladener Commit aus
  `/app/HOT_REV`).
- Grenzen: Router, Modelle, andere Module und Abhängigkeiten brauchen weiter ein volles
  Ausrollen. Bis zum nächsten Neuerstellen weicht der laufende Code vom Image ab.
- Falle: `self._stop = threading.Event()` verdeckt `threading.Thread._stop`; `join()` und
  `is_alive()` werfen dann `TypeError`. In allen vier Manager-Threads (Quest, Heist,
  Chat-Einlösen, Webseite-Einlösen) heißt das Event seit `cf0ebb2` `_halt`. Die übrigen
  Manager (Proxy-, Watch-, Stream-Gate-Monitor, MinerManager) sind keine Threads und
  nicht betroffen.

**3. Linien-Wahl live geprüft (13.12., 12:12 Uhr).** Über `POST /api/quest/select` auf
Entorons Linie und zurück auf Pliprin. Twitch nimmt die Auswahl auch für eine gesperrte
Linie an; Pliprins Stand (20 min, Tag 1/3, Fenster bis 23:34 UTC) blieb in Inventar und
Kanal-Fortschritt unverändert. Alle Linien (auch Alpollo/Gengar aus „Pokemon Evolutions")
hängen am selben Track `pokemon#aebee668-…`. Offen bleibt nur, ob auf einer frisch
freigeschalteten Linie die Minuten zählen; das zeigt sich, wenn der erste Great Ball fertig
ist (Entoron, Lahmus und Relaxo brauchen Enton, Flegmon und Mampfaxo aus den Truhen).
Den Planer-Teil (Freischaltung erkennen, Linie wählen, täglich rotieren) deckt die Simulation.

**4. Sub-Messung.** Das Modul kauft weiter keine Subs. Es merkt sich die Sub-Zähler, die
Twitch im Inventar und im Kanal-Fortschritt mitliefert (`currentSubs`, je Kampagne ein
Zähler für alle Stufen, `null` statt 0, fertige Stufen stehen als `CLAIMABLE`), und wertet
aus, was sich nach einem Sub bewegt (`quest.sub_observe`, Zustand in `QUEST_SUB_MEASURE`):
- zwei Kampagnen derselben Kategorie steigen zugleich: „mehrfach" – aber nur, wenn ihr alter
  Stand höchstens 15 Minuten alt war (nach einer Beobachtungslücke: „nicht eindeutig"),
- eine vergleichbare Kampagne bleibt stehen: „einfach" (oder der Kanal nimmt dort nicht teil) –
  erst nach einem zweiten Blick ab fünf Minuten nach dem Sub; zieht ihr Zähler binnen zehn
  Minuten nach, wird daraus „mehrfach",
- steht die Vergleichs-Kampagne nicht im Inventar, sieht das Modul über einen Kanal ihrer
  Kategorie nach (`_sub_check`: fünf Minuten Abstand, jedes Mal ein anderer Kanal, bis zu
  sechs Antworten; eine erfolglose Kanalsuche zählt nicht),
- eine offene Nachprüfung wird nur 24 Stunden lang aufgelöst; ein späterer Sub ist eine neue
  Messung. Ein Zähler ohne bekannten Vorstand gilt nie als „mitgezählt".
Verglichen wird nur mit Kampagnen, deren Kategorien die der zählenden Kampagne umfassen und
die noch nicht fertig sind; kanalgebundene Sub-Belohnungen und Spielgegenstände ohne
verknüpftes Spielkonto bleiben außen vor. Eine Probe mit echten Twitch-Antworten (13.12.)
ergab ohne Sub keine Meldung und für beide gedachten Fälle den richtigen Text. Ergebnis in `GET /api/quest/subs` (`measure`) und im Sub-Ratgeber
statt „nicht gemessen". Grenze: Zwei Subs zwischen zwei Abfragen (1 bis 5 min) lassen sich
von einem doppelt gezählten nicht unterscheiden. Im Zweifel sagt die Anzeige „nicht eindeutig".

**5. Zwei Fehler aus der Simulation (`e7d1431`, per Einzel-Neuladen ausgerollt).**
- Linien begonnener Kampagnen: `_refresh` nahm eine Kampagne nur als Vorlage aus der
  Kampagnenliste, wenn sie von Hand, per Spiel oder per Auto-Freigabe freigegeben war. Lief
  sie nur, weil sie begonnen wurde, fehlten ihre nicht gewählten Linien und wurden nie gewählt.
  Jetzt zählt „steht im Inventar" mit.
- Leere Kanal-Antwort: gilt in `_probe` nicht mehr als „nicht verfügbar"; die Probe wird nach
  30 Minuten wiederholt.

**Offen nach diesem Stand:**
- Sub-Messung: ein Ergebnis gibt es erst mit dem nächsten Sub in einer Kategorie mit zwei
  Kampagnen (z. B. Fallout 76).
- Linien: Zählen die Minuten auf einer frisch freigeschalteten Linie? Zeigt sich, wenn der
  erste Great Ball fertig ist (rechnerisch 15.12.).
- Probe über nur einen Kanal, Platzhalter „weiter in 59 min" und `_stop` in den anderen
  Manager-Threads: behoben am 13.12. um 15:25 Uhr (`cf0ebb2`, siehe unten).

## 2026-12-13 nachmittags: Optimierung für Bälle und Entwicklungen, Befunde der Prüfung

**Hochrechnung** (echter Stand in die Ablauf-Simulation gesteckt): Die Great Balls öffnen
sich bei Twitch strikt nacheinander und laufen schon am Optimum: 15.12. 00:40 Uhr,
17.12. 01:02 Uhr, 19.12. 01:26 Uhr. Die letzte Entwicklung hängt am dritten Ball und wird
um den 21.12. 02:00 Uhr fertig. Welche Linie zuerst frei wird, hängt davon ab, welches
Pokémon ein Ball liefert.

Geprüft und verworfen: Die Bälle hängen an einem eigenen Track (`balls#9ff135eb-…`, ohne
Lane). `trackSelections` liefert dafür keine Auswahl, der Web-Client bietet keine an
(`null==n.lane → continue`), und per Sub verdiente Bälle zeigt er als „claimed" (der
Claim-Knopf erscheint nur bei Spielgegenständen). Einen Versuch, eine Auswahl für den
Ball-Track zu setzen, gibt es bewusst nicht: nimmt Twitch sie an, ist kein Weg zurück bekannt.

**Geändert (Entscheidung des Nutzers, 13.12.):**
- Ruhezeit 03:00–09:00 Uhr statt 02:00–08:00 Uhr (am 14.12. abends durch 00:00–09:15 Uhr
  ersetzt, siehe dort). Die nächtliche Sitzung beginnt um 00:18 Uhr
  und dauert an manchen Tagen bis kurz nach 02:00 Uhr; die alte Ruhezeit schnitt dann ein
  Tagesziel ab (Impoleon und Lahmus je rund 6 Stunden später).
- Reihenfolge von Hand: Great Balls (Platz 1), Entwicklungs-Linien (Platz 2). So verschiebt
  kein Spiele-Drop mit knapper Frist die Fenster der Linien.
- Mitzählen (`6ce1e6b`, `quest.line_to_ride_along`, `_ride_along`): Läuft eine Sitzung für
  einen Great Ball, zählt Twitch daneben die gewählte Linie. Ist die für heute voll, wählt
  das Modul sofort eine freie Linie. Hochrechnung: rund 60 Schauminuten weniger bis zum
  21.12., Impoleon 17.12. 01:16 Uhr statt 08:06 Uhr, Lahmus 19.12. 01:37 Uhr statt 08:28 Uhr,
  die letzte Entwicklung etwa 10 Minuten später. Im Echtbetrieb ungeprüft: ob eine mitten
  in der Sitzung gewählte Linie sofort mitzählt (erste Gelegenheit: 15.12. nach 00:40 Uhr).

**Unabhängige Prüfung** der Änderungen vom Mittag (zehn Befunde, alle behoben):
- Sub-Messung konnte in Sonderfällen fälschlich „mehrfach" melden (späterer Sub schrieb eine
  alte Messung um; unbekannter alter Zähler galt als mitgezählt; Beobachtungslücke; ein
  einzelner Blick reichte für „einfach"). Regeln siehe Punkt 4 oben; `6ce1e6b`.
- Nachprüfung verbrauchte ihre Versuche binnen einer Minute am selben Kanal; `6ce1e6b`.
- `quest-hot.sh` vermerkte den Stand vor dem Laden, ein Abbruch ging beim nächsten Lauf als
  „läuft schon" durch; `rollout.sh` prüfte die Sperrfenster nach `--wait` nicht mehr und
  rollte bei unbekannten Argumenten aus; `quest_reload` konnte nach geglücktem Laden noch
  als Fehlschlag enden. Behoben in `8619dbc` (Image-Build grün, kommt mit dem Auto-Update
  am 14.12. um 06:45 Uhr in den Container; die Skripte gelten sofort).
- `tests/test_bin_scripts.py` führt die Fernbefehle jetzt wirklich aus (Wegwerf-Verzeichnis
  statt Container); zehn gezielte Mutationen der Skripte machen je einen Test rot.

## 2026-12-13, 15:25 Uhr: drei Restpunkte behoben (`cf0ebb2`, voll ausgerollt, kein Account lief)

- **„Nicht verfügbar" fragt mehrere Kanäle** (`_probe`, `_probe_unresolved`): Fehlt eine
  Schau-Gruppe in der Antwort eines Kanals, entscheidet, ob der Kanal ihre Kampagne führt.
  Führt er sie und die Gruppe fehlt trotzdem, bietet Twitch sie dem Account nicht an
  (`absent`, 6 h). Führt er die Kampagne gar nicht, ist das keine Auskunft: das Modul fragt
  bis zu drei verschiedene Kanäle je Runde (`PROBE_CHANNELS`). Führt keiner sie, heißt es
  „gerade kein Kanal" (`nochannel`, eigener Hinweis im Tab); die Suche geht nach 30 Minuten
  mit weiteren Kanälen weiter und wird nach vier erfolglosen Runden auf alle sechs Stunden
  gestreckt (`PROBE_PATIENCE`). Erster echter Fall gleich nach dem Ausrollen: „D&D Red
  Dragon Badge" zählt laut Kampagnentext nur auf dem Kanal /dnd; bisher stand dort
  „für den Account nicht verfügbar", und gefragt wurde immer derselbe größte Kanal.
- **Kopfzeile:** Great Balls, die auf den laufenden warten, tragen keine eigene Wartezeit
  mehr in `plan` ein. Live geprüft: „weiter in 8 h 51 min (14.12., 00:18)" statt „59 min".
- **Manager-Threads:** `_stop` heißt in Heist-, Chat-Einlösen- und Webseite-Einlösen-Manager
  jetzt `_halt` (`tests/test_manager_threads.py`).

Mit diesem Ausrollen ist auch `8619dbc` (Neulade-Modul, Skripte) im Container; die
Abweichung zwischen Image und laufendem Code ist weg.

Stand: 169 Tests, gut 50 Sekunden. Laufend: Image `cf0ebb2`, nichts nachgeladen.

## 2026-12-14: erste Nacht nach den Änderungen; Backup-Fenster im Ausroll-Skript berichtigt; Ruhezeit 00:00–09:15 Uhr, jetzt ohne Abfragen

**Nacht 13./14.12. (aus dem Container-Log):** Start 00:18:10 Uhr, wie die Kopfzeile es
angekündigt hatte. Great Ball Tag 2/3 voll um 00:39 Uhr, Pliprin Tag 2/3 um 00:54 Uhr auf
demselben Kanal (Pliprins Fenster öffnete erst 00:35 Uhr und zählte ab da mit): eine Sitzung,
38 Minuten. Um 02:03 Uhr begann das Modul von selbst die neue Kampagne „Merlies" und schaltete
das Abzeichen um 02:34 Uhr frei. 70 von 300 Minuten, keine Fehler. Der Linien-Test vom 13.12.
hatte keine Nachwirkung: Pliprin zählte normal weiter. Nächster Start war für 15.12., 00:19 Uhr
angekündigt; mit der Ruhezeit vom Abend (unten) wird es 09:15 Uhr.

**Erster echter Neustart seit `cf0ebb2`:** Das Appdata-Backup hielt den Container am Montag um
07:30:02 Uhr an und startete ihn um 07:30:03 Uhr wieder (3,2 MB, eine Sekunde). Das
Herunterfahren dauerte 0,1 s, alle Manager-Threads ließen sich also beenden. Danach waren
Tunnel, Ports und Startlog in Ordnung, und das Modul kam mit richtigem Stand hoch (verbrauchte
Minuten, Fenster, Weiter-Zeit).

**Fehler gefunden und behoben:** `bin/rollout.sh` sperrte montags 04:00–05:00 Uhr. Das Backup
läuft aber seit 12.11. montags um 07:30 Uhr (am 14.12. bis 08:24 Uhr); die alte Zeit stammte
aus dem Text des Skills `unraid-container-recreate`, nicht vom Host. Jetzt liest das Skript
Zeit und Wochentag aus der Cron-Datei des Plugins (`MINER_BACKUP_CRON`; Listen, Bereiche,
Sonntag als 0 oder 7), sperrt von 10 Minuten davor bis 15 Minuten danach und außerdem, solange
`backup.php` läuft. Zwölf zusätzliche Testfälle (einer startet einen echten Prozess mit der
Befehlszeile des Plugins); neun Verfälschungen des Skripts lassen je einen Test rot werden.
Gegen den echten Host mit gestellter Uhrzeit geprüft: Mo 07:25 und 07:44 Uhr gesperrt,
Di 07:25 und Mo 04:10 Uhr frei.

**Verlauf übersteht Neustarts (`1e850d6`, vom Nutzer am 14.12. gewählt):** Der Verlauf im Tab
lag nur im Speicher und war nach jedem Neustart leer, also jeden Montag ab 07:30 Uhr und nach
jedem Ausrollen. Jetzt steht er in der Datenbank (`QUEST_LOG`, 60 Zeilen), wird beim Start
gelesen und je Runde bei Änderung sowie beim Anhalten gesichert. Scheitert das Lesen, wird
nichts überschrieben. Zeilen tragen intern ihr Datum; die Anzeige zeigt heutige nur mit
Uhrzeit, ältere mit Tag und Monat (Frontend unverändert). Dazu die Log-Zeile bei eintägigen
Belohnungen: „Tag 1/1 voll" statt „Tag 0/1 voll". `tests/test_quest_history.py` (13 Fälle,
zwölf Verfälschungen des Codes erkannt). Ausgerollt um 14:10 Uhr per `bin/quest-hot.sh`, um
14:11 Uhr voll per `bin/rollout.sh` (kein Account lief; erster Einsatz der berichtigten
Sperre). Live geprüft: Die beiden Zeilen des Verlaufs standen nach dem Neuerstellen des
Containers wieder im Tab, auch die eine noch ohne Datum aus dem alten Code.

**Beobachtet, nicht geändert:** In der ersten Minute nach einem Start steht die Entscheidung
kurz auf „watch" („Kampagne ohne Lane-Auswahl braucht heute noch Minuten"). Vermutlich
erscheinen erledigte Belohnungen aus der Kampagnenliste zunächst mit Platzhalter-Stand
(WoTSteve stand kurz mit 0/15 da). Geschaut wurde beide Male nichts; nach rund 50 Sekunden
hieß es wieder „alle Lanes für heute voll".

**Ruhezeit 00:00–09:15 Uhr (Entscheidung des Nutzers, 14.12. 19:22 Uhr; nur Einstellung):** Die
Ruhezeit des Badge-Moduls (`QUEST_QUIET`) ist für den Hauptaccount die einzige Nachtregel (am
15.12. eingeschränkt: das gilt nur innerhalb von `twitch-miner-multi`, siehe Abschnitt
2026-12-15). Mit
der am 13.12. auf 03:00–09:00 Uhr verschobenen Ruhezeit schaute das Modul am 14.12. von 02:03
bis 02:37 Uhr „Merlies". Der Nutzer hat danach 00:00–09:15 Uhr gewählt: nachts schaut das Modul
gar nicht. Gesetzt per `PUT /api/quest/config` (nur das Feld `quiet` hat sich geändert; wirkt
ohne Neustart). Geprüft: Der Zeitplan des laufenden Moduls rechnet den ersten Great Ball jetzt
für 15.12., 09:37 Uhr (vorher 00:40 Uhr). Die Ablauf-Simulation mit dem Stand vom 14.12. meldet
keine Schauminute zwischen 00:00 und 09:15 Uhr, die erste um 09:16 Uhr. Hochrechnung: Great
Balls 15.12. 09:35 | 17.12. 09:58 | 19.12. 10:21 Uhr, alles fertig am 21.12. um 11:04 Uhr (mit
03:00–09:00 Uhr wäre es 02:03 Uhr gewesen, also rund neun Stunden später). Die Sitzungen liegen
täglich zwischen 09:15 und etwa 11:10 Uhr. Welches Pokémon ein Ball liefert, ist dabei
angenommen. Die Ruhezeit nicht von selbst wieder lockern.

**Berichtigt am 14.12. abends (Fehler in der Auskunft vom Nachmittag):** Hier stand zuerst, es
gebe zwei Nachtregeln, der Hauptaccount schlafe nach dem Tag/Nacht-Rhythmus ab 01:03–01:53 Uhr
und habe am 14.12. seit 01:11 Uhr geschlafen; die neue Ruhezeit decke „jedes mögliche
Schlaf-Fenster". Das war aus der Formel in `backend/diurnal.py` gerechnet und nicht beobachtet.
Der Rhythmus gilt für den Hauptaccount nicht: das Stream-Gate nimmt alle Accounts der
Tarn-Ausnahmeliste aus (`cover.is_excluded` in `backend/stream_gate.py`, beim Einschlafen und
beim Hochfahren; eingestellt ist „patriqcs"). Sein Miner läuft, solange der Kanal live ist,
auch nachts, mit den kurzen Zufallspausen des Session-Churn. In der Nacht zum 14.12. stand er
seit 00:48:54 Uhr, weil der Stream zu Ende war (Ereignis `stream_offline`). Die Entscheidung
des Nutzers bleibt davon unberührt; die Begründung mit dem Schlaf-Fenster war falsch.

**Ruhezeit ist Funkstille (14.12. abends, `7aeda16` und `5ec4b8d`, Entscheidung des Nutzers):** In
der Ruhezeit stellt das Modul von sich aus keine Anfrage mehr an Twitch. Vorher hielt sie nur
das Schauen und die Streak-Rettung an; Inventar und Linien-Auswahl (alle 5 Minuten), Abzeichen,
Kisten und Streaks (alle 30 Minuten) und die Kampagnenliste (alle 6 Stunden) liefen weiter: 285
Anfragen in einer Ruhezeit von 9 h 15 min in der Simulation, jetzt 0.
- Die Ruhezeit wird am Anfang von `_tick` geprüft (`_pause_now`, `_hold`), vor den
  Zugangsdaten und vor jeder Anfrage. Der Stand im Tab bleibt stehen, bis sie endet. Mit dem
  Ende kommt in derselben Runde zuerst der frische Stand, dann plant das Modul und schaut.
- Das Tageslimit bleibt, wie es war: nicht schauen, Stand weiter pflegen.
- Ein Klick im Tab gilt auch in der Ruhezeit: alles, was `poke()` ruft („Jetzt
  aktualisieren", jeder Schalter, jede gespeicherte Einstellung, Kampagne freigeben,
  Reihenfolge, Linie von Hand), lädt den Stand genau einmal und vollständig (eine ganze
  Pflegerunde, rund zehn Anfragen, samt selbsttätigem Einlösen und Kistenöffnen); geschaut
  wird auch dann nicht. Das gilt ebenso für eine Einstellung per API. Abzeichen anlegen,
  Kisten öffnen und Linie wählen sind eigene Befehle des Nutzers und laufen wie bisher. Grund
  für die Lösung über `poke()`: `backend/routers/quest.py` lässt sich nicht nachladen.
  `poke()` setzt nur noch eine Marke; `last_refresh` schreibt allein der Manager-Thread.
- Neustart in der Ruhezeit (Auto-Update 06:45 Uhr, Backup am Montag): das Modul bleibt still.
  Der Tab ist dann bis zum Ende der Ruhezeit leer („noch kein Stand geladen"), der Verlauf
  bleibt lesbar; ein Klick auf „Jetzt aktualisieren" füllt ihn in einer Runde (die
  Kampagnenliste lädt das Inventar dafür in derselben Runde nach).
- Fehler: Was vor der Ruhezeit schiefging („kein Live-Kanal"), wird mit ihrem Beginn
  verworfen. Ein Fehler aus einer Klick-Runde bleibt lesbar, wächst aber nicht zum Alarm
  „Seit … min", weil nichts wiederholt wird. Endet die Ruhezeit oder wird das Modul
  ausgeschaltet, fällt ihre Anzeige weg, auch wenn die erste Runde danach scheitert.
- Später bemerkt werden dadurch: neue Kampagnen, neue Abzeichen und Kisten, ausgesetzte
  Watch-Streaks, einlösbare Belohnungen (alles erst mit dem Ende der Ruhezeit). Ein Sub, der
  in der Ruhezeit abgeschlossen wird, lässt sich nicht messen („nicht eindeutig"): dafür
  bräuchte es einen Blick kurz davor und kurz danach.
- Sub-Messung berichtigt (`5ec4b8d`): Stieg der Zähler einer Vergleichs-Kampagne erst nach
  einer Lücke ohne Abfragen, galt sie bisher als „nicht gezählt", und der späte Anstieg wurde
  zusätzlich als eigener Sub gewertet. Jetzt gibt es dafür kein Urteil (`quest.sub_observe`).
- Anzeige: `status.refreshed_at` (Zeit des letzten gelesenen Stands) und `pause.quiet`. Die
  Statuszeile nennt in der Ruhezeit „Stand von … · in der Ruhezeit keine Abfragen bei Twitch"
  statt des Alters in Sekunden.
- Tests: zehn Ablauf-Tests in `tests/test_quest_flow.py` (Abschnitt „Ruhezeit") und einer in
  `tests/test_quest_subs.py`. Das nachgestellte Twitch führt dafür ein Protokoll aller
  Anfragen, GQL und Player (`FakeTwitch.wire`, `contacts()`), und kann ausfallen
  (`Sim.outage`). 20 Gegenproben am Code wurden alle erkannt.
- Unabhängige Prüfung vor dem Ausrollen (Subagent, eigene Läufe in einer Kopie): kein Weg
  gefunden, auf dem das Modul in der Ruhezeit ohne Klick anfragt, auch nicht über die
  Ansichten des offenen Tabs. Vier Nacharbeiten aus der Prüfung sind eingearbeitet: der
  Fehlalarm über Nacht, der unvollständig ladende Klick nach einem Neustart, die stehen
  bleibende Ruhezeit-Anzeige und der Fehlschluss der Sub-Messung.
- Live: Am 14.12. von 21:36 bis 21:44 Uhr die Ruhezeit zur Probe auf „21:00-09:15“ gestellt (das
  Speichern lädt den Stand einmal, 21:36:13 Uhr). In den folgenden 7,5 Minuten (15 Proben im
  30-Sekunden-Takt) meldete der Status durchgehend `pause.quiet`, `refreshed_at` blieb bei
  21:36:13 Uhr stehen (im normalen Leerlauf wäre um 21:41 Uhr die nächste Inventar-Abfrage
  gekommen), keine Sitzung, kein Fehler. Der Tab zeigte „⏸ Ruhezeit – weiter in 11 h 38 min
  (15.12., 09:15)“ und „Stand von 14.12., 21:36 · in der Ruhezeit keine Abfragen bei Twitch“.
  Danach wieder „00:00-09:15“ (alle Einstellungen mit dem Stand von 19:22 Uhr verglichen:
  gleich); seitdem lädt der Stand wieder. Abzeichen, Kisten und Kampagnenliste (30 Minuten bzw.
  6 Stunden) lassen sich in so kurzer Zeit nicht einzeln beobachten; sie hängen im Code hinter
  derselben Prüfung. Die erste echte Nacht ist die zum 15.12. (Zwischenstand im Abschnitt
  2026-12-15).

**Durchsicht der anderen Hintergrunddienste im Container `twitch-miner-multi` (14.12., nur
gelesen):** Von ihnen fragt derzeit keiner von selbst mit dem Token des Hauptaccounts bei
Twitch an (außerhalb des Containers schon, siehe Abschnitt 2026-12-15). Stream-Gate und Proxy-Prüfung fragen ohne
Account an. Heist, Chat-Einlösen und Web-Einlösen sind ausgeschaltet, und kein Account trägt
eine ihrer Rollen. Eingeschaltet kennen sie weder Ruhezeit noch Schlaf-Fenster: Heist prüft
jede Minute rund um die Uhr mit dem Token des ersten Joiner-Accounts, ob der Kanal live ist
(`heist_manager._check_online`); Chat- und Web-Einlösen fragen alle 45 Sekunden die
Punktestände ihrer Einlöse-Accounts ab (laut Durchsicht, von mir nicht nachgelesen).

**Bekannt, nicht behoben:**
- Mit dem Ende der Ruhezeit setzen die Abfragen jeden Tag zur selben Sekunde wieder ein (kein
  Zufallsversatz). Dem Nutzer am 14.12. genannt.
- Nach einem Ban-Signal stoppt das Auto-Pull nur den Miner. Das Badge-Modul prüft weder
  `enabled` noch den Status des Accounts und nutzt den Token weiter; für Heist gilt dasselbe
  (`heist.load_heist_accounts` filtert nur nach den Rollen).
- Der Planer kennt die Ruhezeit nicht. Liegt das nächste Fensterende in der Ruhezeit, nennt
  die Kopfzeile bis zu deren Beginn das Fensterende als Weiter-Zeit (14.12. abends „weiter
  00:19 Uhr", tatsächlich 09:15 Uhr). Ab Beginn der Ruhezeit stimmt die Anzeige. Bei
  gleichbleibender Ruhezeit selten, weil Fenster nur außerhalb beginnen und 24 Stunden später
  enden.
- „D&D Red Dragon Badge" zählt laut Kampagnentext nur auf dem Kanal /dnd. Die Suche fragt nur
  Kanäle aus dem Verzeichnis der Kategorie, nicht den im Text genannten (am 14.12. angeboten,
  vom Nutzer nicht gewählt).

**Skill berichtigt:** `unraid-container-recreate` nennt keine Uhrzeiten mehr, sondern verweist
auf das Memory `infra-zeitplan-stolperfallen` und nennt die Befehle zum Nachlesen am Host.

Stand: 205 Tests, rund 90 Sekunden. Laufend: Image `1e850d6`, Quest-Modul und Frontend seit
14.12. 21:34 Uhr nachgeladen auf `5ec4b8d`; das Auto-Update am 15.12. um 06:45 Uhr bringt das
Image `5ec4b8d` (Build grün). Ruhezeit 00:00–09:15 Uhr (Einstellung in der Datenbank), seit
`5ec4b8d` ohne Abfragen.

## 2026-12-15: erste Nacht mit Funkstille (Zwischenstand 05:00 Uhr, nur gelesen)

**Beobachtet um 04:58 Uhr** (`GET /api/quest/status` und Container-Log; der Lesezugriff löst
keine Abfrage bei Twitch aus): Der letzte Stand ist von 23:59:26 Uhr (`refreshed_at`). Seither
hat das Modul nichts geladen, 4 h 59 min lang; im Leerlauf lädt es das Inventar alle
5 Minuten, das wären rund 60 Abfragen gewesen. Status „Ruhezeit“ mit `pause.quiet`, weiter um
09:15 Uhr, keine Sitzung, kein Fehler, kein Alarm, 0 von 300 Minuten. Seit Mitternacht steht
keine Zeile des Moduls im Container-Log und keine neue im Verlauf (letzter Eintrag 14.12.,
23:04:50 Uhr). Der Tab zeigt den Stand von kurz vor Mitternacht: Great Ball und Pliprin stehen
noch mit ihren um 00:19 und 00:35 Uhr abgelaufenen Fenstern da. Der Container läuft
unverändert seit 14.12., 14:11 Uhr (Image `1e850d6`, nachgeladen `5ec4b8d`).

**Noch nicht beobachtet** (Nachkontrolle ab etwa 10:30 Uhr; auf Wunsch des Nutzers nicht
eingeplant):
- 06:45 Uhr: Das Auto-Update erstellt den Container aus dem Image `5ec4b8d` neu. Erwartet: Das
  Modul bleibt still, der Tab ist bis 09:15 Uhr leer („noch kein Stand geladen“), der Verlauf
  bleibt lesbar.
- 09:15 Uhr: erst der frische Stand, dann die Sitzung. Great Ball und Pliprin Tag 3/3
  (Hochrechnung: gegen 09:36 Uhr), danach der nächste Great Ball und eine frei gewordene
  Linie. Ob eine mitten in der Sitzung gewählte Linie sofort mitzählt, ist weiter ungeprüft.

**Sechs Watch-Streaks sind ausgesetzt** (vom Modul am 14.12. zwischen 14:00 und 23:04 Uhr
bemerkt, Werte 21 bis 113). Laut Twitch (`expires_at`) verfallen sie am 15.12. zwischen 13:57
und 22:36 Uhr. Eine Rettungs-Sitzung gab es noch nicht (kein Eintrag im Verlauf); beim letzten
Stand war keiner der sechs Kanäle live. Das ist die erste echte Gelegenheit, die
Streak-Rettung zu beobachten; ob Twitch das Reinschauen als Rettung wertet, ist weiter
ungeprüft. Aus dem Code gelesen, nicht beobachtet: Die Rettung geht der geplanten Sitzung vor
und unterbricht auch eine laufende (`_start_rescue`), je Kanal 12 Minuten und höchstens alle
6 Stunden; die Minuten zählen zum Tageslimit. Ist nach 09:15 Uhr einer der Kanäle live,
kommen die hochgerechneten Zeiten je Rettung rund 12 Minuten später. In der Ruhezeit rettet
das Modul nicht; das galt schon vor der Funkstille. Ursache (am 15.12. geprüft): Alle sechs
Kanäle stehen in der Streamer-Liste des alten Einzelkonto-Miners (nächster Absatz), der am
14.12. ausgefallen war. Seit 15.12., 01:46 Uhr läuft er wieder und schaut die Kanäle selbst,
sobald sie live sind; eine Rettung kann also auch von ihm kommen, und Modul und alter Miner
können denselben Kanal gleichzeitig schauen (nicht untersucht).

**Berichtigt am 15.12. (zweiter Fehler in derselben Auskunft): Der Hauptaccount ist nachts
nicht still.** Auf demselben Host läuft außerhalb dieses Projekts ein alter Einzelkonto-Miner
mit dem Hauptaccount (Container `Twitch-Channel-Points-Miner-v2`, Upstream-Image, eigene
Streamer-Liste). Er kennt weder Stream-Gate noch Ruhezeit und schaut rund um die Uhr; am
15.12. buchte er zwischen 02:01 und 05:03 Uhr 49 Punkte-Gutschriften. Die Sätze vom 14.12.
„einzige Nachtregel des Hauptaccounts“ und „kein anderer Dienst fragt mit seinem Token an“
gelten deshalb nur für den Container `twitch-miner-multi`; nur dessen Dienste hatte die
Durchsicht erfasst. Die Funkstille nimmt die Abfragen des Badge-Moduls weg (in der Simulation
285 je Nacht), nicht die Nacht-Aktivität des Kontos. Ob der alte Miner so bleibt, nachts
pausiert oder das Konto ganz ins Multi-System wandert, entscheidet der Nutzer; hier ist
nichts geändert.

**Derselbe Null-Minuten-Fehler in beiden Minern:** Der alte Miner hing von 14.12., 07:50 Uhr
bis 15.12., 01:46 Uhr in einer Neustart-Schleife: `ZeroDivisionError` in `utils.percentage`,
wenn ein Drop im Inventar 0 Pflichtminuten hat. Der eigene Fork hat diesen Fehler seit 12.12.
nicht mehr (`050358e`, am 15.12. im Code nachgelesen); im alten Container ist er nur umgangen
(dort keine Drop-Verfolgung mehr). Vermutlich stammt das Drop aus einer Kampagne, die das
Badge-Modul seit 12.12. für dasselbe Konto farmt (zeitlich passend, das einzelne Drop ist
nicht bestimmt); dann kann es mit einer neuen Kampagne wiederkommen.

Stand 15.12., 05:00 Uhr: keine Code-Änderung seit `5ec4b8d` (205 Tests). Laufend: Image
`1e850d6`, Quest-Modul und Frontend nachgeladen auf `5ec4b8d`. Ruhezeit 00:00–09:15 Uhr.
