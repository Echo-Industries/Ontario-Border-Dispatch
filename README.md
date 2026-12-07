# Ontario-Border-Dispatch

## Railway diagnostics

Application logs include dispatch routing, webhook events, voice playback, RTO verification decisions, and callsign synchronization. Set `LOG_LEVEL=DEBUG` in Railway to include cache and periodic-scan details; the default is `INFO`. Errors include tracebacks for diagnosis.

## Department CAD

Open `/cad` and sign in with Discord. The portal then lists only the departments your Discord account is authorized for, and you choose which one to view. The portal requires:

- A Discord OAuth application with `/auth/discord/callback` configured as its redirect URI.
- `CAD_GUILD_ID` set to the Ontario Border Dispatch Discord guild ID.
- `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET`, and `DISCORD_REDIRECT_URI` set for that OAuth application.
- `CAD_SESSION_SECRET` set to a random secret of at least 32 characters.
- `CAD_CBSA_ROLE_ID`, `CAD_OPP_ROLE_ID`, `CAD_FIRE_ROLE_ID`, and `CAD_DOT_ROLE_ID` set to the matching Discord role IDs on the API bot service.
- `CAD_STAFF_ROLE_ID` set to the staff Discord role ID on the API bot service.
- `ERLC_SERVER_KEY` and at least one linked Roblox account through `/link`.

Run the API bot normally and run the separate CAD website with `python cad_server.py` on a second Railway service or process. Set `CAD_API_URL` to the API website, `DISCORD_REDIRECT_URI` to `https://cad-domain.example/auth/discord/callback`, and keep `CAD_API_KEY` identical on both services. The callback must use the same public host as the CAD page so the browser can return the sign-in cookies.

Copy `.env.example` to `.env` for local development. Set `CAD_API_URL=http://127.0.0.1:8080`, `CAD_PORT=8081`, and `CAD_COOKIE_SECURE=false` for local HTTP. Production HTTPS should keep the cookie secure setting enabled.

Each department is checked with a department-role check, an ER:LC link check, and a current-team check. The API bot service owns the role configuration; the CAD website does not need its own copy of the role IDs. The chooser lists only departments that pass, and the selected department is checked again when it is chosen. If a role ID is missing or invalid on the API service, the chooser identifies the unconfigured department; set its role ID and restart the API service. The live feed re-runs these checks on every refresh; role results are cached for up to 30 seconds. CBSA can also see OPP units; other department feeds remain separate.

The separate **Staff** CAD requires `CAD_STAFF_ROLE_ID`, a linked Roblox account, and the Sheriff's team in ER:LC. It displays all players with positions, colored by team, all live calls, and paginated logs across record and report types. Positions unavailable from ER:LC cannot be shown. Staff can send game commands using the suggestions and player selector or enter a custom `:` command; review the confirmation carefully. The API checks the staff role again before commands and logs, and commands are logged by the API service. Commands use the server key's permissions and are not restricted to the suggested commands. A timeout may leave their result unknown; do not blindly retry.

The Home button returns to department selection without signing out. Unit markers and the follow camera glide between reported positions over one second; movement is interpolated and is not an exact live trajectory. Unit vehicle details show spawned vehicles matched to their owner; the ER:LC API does not identify which vehicle a player is currently driving.

When you click **Enroute** on a Discord dispatch call, your department CAD displays a yellow route for your most recent active response. The route updates with your reported position and ends with an arrival animation and notification within 100 API units (200 studs) of the call, matching the dispatch bot's on-scene radius. Calls without a location, missing unit positions, unavailable call data, or roads that cannot be connected show a GPS error rather than a straight-line route. A route is cleared if the call closes or the feed or authorization is lost; if you responded to multiple calls, the most recent remaining active response takes precedence.

### Enroute from the CAD, unit status rings and panics

Select a call and press **Enroute** to respond from the CAD. It runs the same checks as the Discord button (linked account, department role and team, callsign set, call assigned to your department) and starts your yellow GPS route. Unit rings on the map: solid green = available, slowly pulsing green = enroute (CAD or Discord response, or the in-game MDT attaching the unit to a call), blue = on scene (within 100 API units of the call), yellow = unavailable, flashing red = panic. The follow panel shows the matching status and call. The call queue updates rows in place, so rows no longer slide or reset every second.

Calls can be responded to as soon as they appear in the live feed, even before a Discord dispatch is posted. Calls fading off the map indicate they are no longer in the feed, not necessarily that they were completed.

ER:LC's API does **not** expose the MDT availability status or a panic button. These are reported through in-game custom commands received by the configured event webhook (`/erlc-webhook`): `;panic`, `;clearpanic` (or `;unpanic`), `;unavailable` (or `;busy`), `;available` (or `;avail`). Panic raises a banner, toast and map flash for that unit's department; any CAD user in the department can **Clear** it, and it expires after one hour or when the player leaves. Status is held in memory, so it resets on a bot restart. The webhook payload format for custom commands was not verified against a live server; check the logs for `ER:LC CAD status command handled` after testing.

Street data is the bundled summer road network made by [ER:LC Tools](https://erlc-tools.com/map-api), used with its permission notice included in the data. Routing is calculated in the browser; live unit and call coordinates are not sent to ER:LC Tools. Roads and lane changes are approximations, may not cover all areas or reflect current game changes, and endpoints are snapped to roads within 100 API units (200 studs), so verify the route and destination in game. Route and markers use the same automatic map alignment. This has not been validated against a live server.

## CAD records and Railway volume

Attach a new Railway volume to the **CAD website service** at **`/data/cad`**. Set `CAD_DATA_DIR=/data/cad` on that service (this is also the default). The SQLite database, including mugshots, is stored at `/data/cad/records.sqlite3`. Railway deployments reject record storage outside their attached volume; mount it before creating records. Use one CAD service replica with this volume. Back up the database using SQLite's backup API or while the service is stopped, and restrict access to the volume because it contains records and images.

For local development, set `CAD_DATA_DIR=./data/cad` in `.env`; the repository ignores `data/`. Install the dependencies in `requirements.txt` on both services. Keep the volume and database when redeploying; deleting or replacing them permanently removes the records and ID counters.

The CAD's **NCIC lookup** is an in-game roleplay feature, not a connection to a real NCIC database. It searches players currently in ER:LC and shows their available game data and saved arrest, citation, warrant and BOLO history by Roblox ID. The profile includes Roblox headshot and full-body thumbnails when available; the full-body image is static, not an interactive 3D model. **Look up log** finds a saved log by its complete ID even if its subject is offline. Arrests, citations, warrants and BOLOs are shared across authorized CAD departments; fire and DOT reports are available to their own department and staff. Every read, write, close and mugshot request rechecks department access and the linked in-game account. A record stores the logging officer, UTC date and a snapshot of the suspect's available in-game details.

NCIC does not show a player's live position or saved position snapshots. ER:LC does not expose a documented residence field, so the profile reports residence as unavailable rather than treating a current location as a home address.

Use **Create log** to create a record (fire and DOT members use the same button for their department reports). Log suspects are limited to civilians; department members cannot be logged. Citations and BOLOs require confirmation of the entered vehicle; the API lists spawned vehicles by owner and cannot confirm the driver. Arrests accept one optional PNG, JPEG or WebP mugshot, up to 2 MB and 4096 × 4096 pixels. Warrant and BOLO risk levels are keyword suggestions only and can be overridden. IDs are sequential per category (`CITN`, `BOLO`, `WRNT`, or `ARST` followed by seven digits). Warrants and BOLOs remain open until an authorized user closes them in lookup; closure is retained in history.

The lookup reports **not clear** for wanted stars above zero or an open CAD warrant or BOLO, **clear** only when wanted stars are known to be zero and neither is open, and **unknown** when wanted stars are unavailable and no open record exists. It does not represent an official background check or other external records.

Fire CAD provides fire and medical reports; DOT CAD provides assistance and maintenance reports. Open **Department reports** to file a report with a location and details or review the latest 100. Reports record the reporting member and UTC timestamp automatically, are stored on the same CAD volume, and are visible only to authorized members of the reporting department. IDs use `FIRE`, `MEDR`, `ASST`, or `MNTN` and a seven-digit sequence. They do not appear in NCIC player histories.

There is no manual calibration control; the alignment above is applied automatically. The on-map road-data credit was removed from the CAD page at the maintainers request; the credit above and the attribution field in the bundled road data remain.

## Map alignment

The included image is the 5355 × 5355 ER:LC summer postal map. The CAD automatically uses approximately one image pixel per ER:LC API unit, starting at the image's top-left. This alignment was estimated by comparing the bundled image to [ER:LC Tools' summer map](https://erlc-tools.com/map-api), whose 29,700-pixel image uses 5.5 pixels per API unit and a top-left origin. The [official ER:LC documentation](https://apidocs.erlc.gg/how-do-i-interpret-the-xyz) describes a different, centered origin, so verify locations in game before relying on markers; the automatic alignment has not been validated against a live server.

Use **Calibrate** above the map to override the automatic alignment. At two known, well-separated in-game locations, note the unit's X and Z in its CAD detail panel. Enter those coordinates, click **Pick point 1 on map** and click the corresponding location on the image; repeat for point 2, then save. Points must be at least 100 game units apart in both X and Z. The resulting axis-aligned transform is shared through the CAD volume and other open CAD clients refresh it within a minute. **Use automatic calibration** deletes the shared override and restores the default. Verify several landmarks in game; map images and game layouts can change.

## CAD Discord OAuth setup

You can use the OAuth2 credentials of the existing main announcer bot's Discord application. OAuth is separate from the bot token: the application Client ID and Client Secret authorize the CAD login, while `MAIN_BOT_TOKEN` remains the announcer bot token.

Generate a session/API secret locally with:

```sh
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Use one value for `CAD_SESSION_SECRET` and a separate value for `CAD_API_KEY`.

## CAD variables

- `CAD_GUILD_ID`: Discord server/guild ID containing the department roles.
- `DISCORD_CLIENT_ID`: OAuth application client ID. This may be the main announcer application's client ID.
- `DISCORD_CLIENT_SECRET`: OAuth application client secret.
- `DISCORD_REDIRECT_URI`: public callback URL, for example `https://cad.example.com/auth/discord/callback`.
- `CAD_SESSION_SECRET`: random secret of at least 32 characters.
- `CAD_API_URL`: announcer/API service base URL, for example `https://api.example.com`.
- `CAD_API_KEY`: identical random secret in both the CAD and announcer/API services.
- `CAD_PORT`: CAD service port, such as `8081` locally.
- `CAD_DATA_DIR`: directory on the CAD service's Railway volume, normally `/data/cad`.
- `CAD_COOKIE_SECURE`: `true` for HTTPS; `false` only for local HTTP.
- `CAD_DISCORD_INVITE_URL`: permanent Discord server invite displayed at the CAD footer.
- `CAD_CBSA_ROLE_ID`: Canada Border Services Agency role ID.
- `CAD_OPP_ROLE_ID`: Ontario Provincial Patrol role ID.
- `CAD_FIRE_ROLE_ID`: Ontario Border Fire Service role ID.
- `CAD_DOT_ROLE_ID`: Ontario Border Department of Transportation role ID.
- `CAD_STAFF_ROLE_ID`: staff role ID required for the separate staff CAD.

## CAD image files

Upload these files to the CAD service root:

- `Ontario Border Dispatch Logo.jpg`
- `Canada Border Services Agency.png`
- `Ontario Provincial Patrol.png`
- `Ontario Border Fire Service.png`
- `Ontario Border Department of Transportation.png`

The matching variables `CAD_DISPATCH_LOGO`, `CAD_CBSA_LOGO`, `CAD_OPP_LOGO`, `CAD_FIRE_LOGO`, and `CAD_DOT_LOGO` can change the filenames. Until a department image is uploaded, that department route uses the dispatch logo fallback.

## CAD background photos

The CAD sign-in page rotates through photos from `assets/cad/backgrounds/`. Add `.jpg`, `.jpeg`, `.png`, `.webp`, or `.gif` files to that folder. Photos are listed alphabetically, change every 5 seconds, and are shown with a 25% blur. With no photos, the sign-in page keeps the plain dark background.