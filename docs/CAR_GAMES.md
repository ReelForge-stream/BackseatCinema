# Car games

Turn-based family games the kids play on the car's touch screen with no internet, passing the screen around.
The games come from the family's game site (the Family Game Launcher) and finished games go back to it when the
car is online, where they count for XP, badges and history (never ranks).

## For grown-ups

1. On the game site, open **Family → Car screens → Add a car**. It shows a 6-character code for 10 minutes.
2. In the car, hold the 🔒 for 3 seconds → **Car games → Connect to the game site**. Type the site's address
   and the code. The car downloads the games the next time it syncs on home Wi-Fi.
3. **Car games** in Grown-ups shows the paired site, the games on the car, games waiting to be sent, and
   *Disconnect*. The site's Family page lists the car too and can disconnect it from there.

Until the car is connected, the Games tab says *No games yet* and tells a grown-up where to connect it.

## On the screen

- **Games tab** (🎲, and *Play a game together* on the Who's picking? screen): the games on the car, and any
  unfinished games under *Keep playing*.
- **Who's playing?** Tap the kids in the order they'll go, then add robots (Easy, Normal or Hard) for empty seats.
- **Turns:** between kids, the screen is covered in the next kid's colour, *It's Milo's turn!*, until Milo taps
  *I'm Milo · start my turn*, so nobody sees someone else's cards. Robots play on their own.
- **Saving:** every move is saved on the show drive. When the car comes back on, it asks *Keep playing Pipstorm?*
  (the newest of an unfinished show or game). The corner button has *Save for later* and *End the game*.
- **The end:** a result card with places, then *Play again* or *Back to games*. The result waits in the outbox
  (`<media>/games/outbox/`) and is sent at the next sync with internet. Sending twice is safe: the site keys
  results by car and game id.

## How it fits together

```
game repo car/ ──(launcher fetches every 6 h)──▶ launcher /api/car/catalog + /api/car/files
                                                      │  (car token, from pairing)
BackseatCinema sync ──downloads──▶ <media>/games/<game>/<version>/  (sha256-checked, old versions kept while a save uses them)
Games tab ─▶ /games/<game>/<version>/index.html?match=<id> ─▶ car-sdk.js ─▶ /api/games/match/<id>/(save|finish|quit)
finish ─▶ <media>/games/outbox/<id>.json ──(next online sync)──▶ launcher POST /api/car/results
```

Files under `<media>/games/`: `pairing.json` (the car's token, mode 600), `catalog.json`, one folder per game
version with a `.complete` marker, `saves/` (games in progress), `outbox/`, `sent.json` (results already sent)
and `status.json` (last sync).

Kids are matched to site players by their Family Hub id (`hubUserId`), then by name. A site player who isn't on
the car's roster can still be picked; their games count on the site.

## For game builders: the car SDK

A car game is a static folder (`car/` in the game's repo) with `car.json`, `index.html` and its scripts. The page
loads `/ui/car-sdk.js`, which gives `window.BackseatGames`:

| Call | What it does |
|---|---|
| `await start()` | `{ matchId, seats, options, state }`. `seats[i]`: `{ seat, name, color, bot, level?, kid? }` in turn order. `state` is the last save, or null for a new game. |
| `save(state, turnText)` | Save after every move. Only the newest waiting save is sent; `turnText` ("Milo's turn · round 3") shows under *Keep playing*. |
| `await cover(seat, note?)` | The turn cover for a kid's seat. Skipped for robots and when the same kid goes again. |
| `resetCover()` | Forget who was covered last (so the same kid gets the cover again). |
| `await finish({ places, stats?, endReason?, rounds? })` | `places[i]` is seat i's place (1 = won, ties share). Shows the result card. |
| `menu()`, `exit()` | The corner menu, and back to the Games tab. |
| `wait(ms)`, `toast(text)`, `esc(text)` | Small helpers. |

`car.json`:

```json
{ "id": "pipstorm", "name": "Pipstorm", "blurb": "Roll five dice, fill the card.", "color": "#6b4bff",
  "icon": "icon.svg", "minPlayers": 1, "maxPlayers": 4, "bots": true, "minutes": 20 }
```

`id` must be the game's launcher id. The screen is 1366×768 (a 15.6" touch screen), so buttons should be big and
nothing should need a hover. Keep secrets (cards in hand) off the screen except on the player's own turn, after
the cover.

### Trying a game

Opened without `?match=` (any browser), `car-sdk.js` plays locally: two players and a robot, saved in
localStorage. To try it in the real car player on a laptop:

```bash
python3 -m backseat.web --config my.toml          # [player] media_dir = "/tmp/bs-media", [playback] web_port = 8771
mkdir -p /tmp/bs-media/games/my-game/v1 && cp -r <repo>/car/* /tmp/bs-media/games/my-game/v1/
touch /tmp/bs-media/games/my-game/v1/.complete
# then add {"id": "my-game", "version": "v1", ...car.json} to /tmp/bs-media/games/catalog.json "games"
```

and open `http://127.0.0.1:8771/?view=games`.

## The game site's side

See the launcher's `docs/CAR_GAMES.md`: pairing codes, `car-games.json` (which repo each car build comes from),
and the car API.
