# Ontario-Border-Dispatch

## Railway diagnostics

Application logs include dispatch routing, webhook events, voice playback, RTO verification decisions, and callsign synchronization. Set `LOG_LEVEL=DEBUG` in Railway to include cache and periodic-scan details; the default is `INFO`. Errors include tracebacks for diagnosis.

## Department CAD

Open `/cad` and sign in with Discord. The portal then lists only the departments your Discord account is authorized for, and you choose which one to view. The portal requires:

- A Discord OAuth application with `/auth/discord/callback` configured as its redirect URI.
- `CAD_GUILD_ID` set to the Ontario Border Dispatch Discord guild ID.
- `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET`, and `DISCORD_REDIRECT_URI` set for that OAuth application.
- `CAD_SESSION_SECRET` set to a random secret of at least 32 characters.
- `CAD_POLICE_ROLE_ID`, `CAD_FIRE_ROLE_ID`, and `CAD_DOT_ROLE_ID` set to the matching Discord role IDs.
- `ERLC_SERVER_KEY` and at least one linked Roblox account through `/link`.

Run the API bot normally and run the separate CAD website with `python cad_server.py` on a second Railway service or process. Set `CAD_API_URL` to the API website, `DISCORD_REDIRECT_URI` to `https://cad-domain.example/auth/discord/callback`, and keep `CAD_API_KEY` identical on both services. The callback must use the same public host as the CAD page so the browser can return the sign-in cookies.

Copy `.env.example` to `.env` for local development. Set `CAD_API_URL=http://127.0.0.1:8080`, `CAD_PORT=8081`, and `CAD_COOKIE_SECURE=false` for local HTTP. Production HTTPS should keep the cookie secure setting enabled.

Each department is checked with a department-role check, an ER:LC link check, and a current-team check. The chooser lists only departments that pass, and the selected department is checked again when it is chosen. The live feed re-runs these checks on every refresh, so a removed role ends access on the next refresh. The API returns only units and calls belonging to the selected department.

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
- `CAD_COOKIE_SECURE`: `true` for HTTPS; `false` only for local HTTP.
- `CAD_DISCORD_INVITE_URL`: permanent Discord server invite displayed at the CAD footer.
- `CAD_CBSA_ROLE_ID`: Canada Border Services Agency role ID.
- `CAD_OPP_ROLE_ID`: Ontario Provincial Patrol role ID.
- `CAD_FIRE_ROLE_ID`: Ontario Border Fire Service role ID.
- `CAD_DOT_ROLE_ID`: Ontario Border Department of Transportation role ID.

## CAD image files

Upload these files to the CAD service root:

- `Ontario Border Dispatch Logo.jpg`
- `Canada Border Services Agency.png`
- `Ontario Provincial Patrol.png`
- `Ontario Border Fire Service.png`
- `Ontario Border Department of Transportation.png`

The matching variables `CAD_DISPATCH_LOGO`, `CAD_CBSA_LOGO`, `CAD_OPP_LOGO`, `CAD_FIRE_LOGO`, and `CAD_DOT_LOGO` can change the filenames. Until a department image is uploaded, that department route uses the dispatch logo fallback.

## CAD background photos

The CAD sign-in page rotates through photos from `assets/cad/backgrounds/`. Add `.jpg`, `.jpeg`, `.png`, `.webp`, or `.gif` files to that folder. Photos are listed alphabetically, change every 5 seconds, and are shown with a 50% blur. With no photos, the sign-in page keeps the plain dark background.