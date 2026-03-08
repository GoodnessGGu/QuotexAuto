# Session Maintenance & Recovery Guide

## How the Connection Works
The bot uses a combination of **SSID (Token)** and **Browser Cookies** to bypass Cloudflare security.
- **SSID**: Required for the WebSocket connection (trades).
- **Cookies**: Required for the HTTP connection (login/authentication).

## When Sessions Expire
If your credentials expire:
1. The bot will detect the disconnection.
2. It will attempt to re-login using your email and password.
3. If the **Cookies** in `session.json` are stale, Cloudflare will return a `403 Forbidden` error.
4. The bot will print an error and shut down safely.

## Recovery Steps
If you see a `403 Forbidden` error or `Login failed`:

1. **Open your browser** and log into your Quotex account.
2. **Open DevTools** (F12) and go to the **Application** (or Storage) tab.
3. Select **Cookies** -> `https://qxbroker.com`.
4. Copy the entire cookie string (or the specific key values if using a script).
5. Open [`session.json`](file:///c:/Users/GushEx/Documents/QuotexAuto/session.json) in your editor.
6. Paste the new cookies into the `"cookies"` field.
7. Restart the bot:
   ```bash
   python telegram_bot.py
   ```

> [!TIP]
> To avoid interruptions, check your session once a day by running `python get_balance.py`. If it works, your session is still healthy!
