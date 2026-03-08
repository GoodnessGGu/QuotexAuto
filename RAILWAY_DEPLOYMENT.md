# Deploying Quotex Auto Bot to Railway

This guide covers how to deploy the Telegram Bot to [Railway](https://railway.app/), a platform that runs your code in the cloud 24/7.

## Important Note: Persistent Storage
Railway uses an "ephemeral" file system. This means that every time your bot restarts or you deploy an update, all local files are wiped. 
Because this bot relies on `.session` files (Telegram login) and `session.json` (Quotex cookies), **you must set up a Persistent Volume** on Railway so you don't have to log in every time it restarts.

## Step-by-Step Deployment

### 1. Upload to GitHub
1. Make sure your local changes are committed and pushed to a GitHub repository.
2. If this folder is not linked to GitHub yet, create a private repo on GitHub and push this code there.

### 2. Create the Railway Project
1. Log in to your [Railway Dashboard](https://railway.app/dashboard).
2. Click **New Project** -> **Deploy from GitHub repo**.
3. Select your repository.
4. **Don't deploy yet!** Wait for the initial build to fail or pause it, because we need to add Environment Variables and a Volume first.

### 3. Setup Environment Variables
1. Click on your newly created service in Railway.
2. Go to the **Variables** tab.
3. Add all the variables from your local `.env` file. You can click **Raw Editor** and paste everything at once.
   - `API_ID`
   - `API_HASH`
   - `BOT_TOKEN`
   - `ADMIN_ID`
   - `CHANNEL_ID`
   - `QUOTEX_EMAIL`
   - `QUOTEX_PASSWORD`
   - `SIGNAL_TIMEZONE`

### 4. Setup the Persistent Volume 💾 (CRITICAL)
1. Go to the **Volumes** tab in your Railway service settings.
2. Click **Create Volume** (give it a name like `quotex-data`).
3. Click on the volume and set the **Mount Path** to `/app/data`.
4. Now, go back to the **Variables** tab and add one more variable:
   - Variable Name: `DATA_DIR`
   - Value: `/app/data`

*This tells the bot to save all session files inside the external volume, keeping them safe across restarts!*

### 5. Deploy!
1. Go to the **Deployments** tab and wait for the build to finish (or click Deploy if it was paused). 
2. Railway will automatically detect the `Procfile` and `requirements.txt`.
3. Check the **Deploy Logs**. You should see the Terminal Output starting up and it might ask you for your Telegram Phone Number/Code the very first time.

### 6. First-Time Telegram Login on Railway
Since the volume is empty on the first run, the bot will need your Telegram login code again. 
1. Use Railway's built-in Web Terminal (or check the logs to see if it's asking for a code).
2. If it asks for a code in the logs, you might have to temporarily use the **Railway CLI** to attach to the process and enter it, or run it locally *first* with `DATA_DIR` set to a local folder, copy those `.session` files to the repository (not recommended for security), or securely transfer them using Railway volumes.

**Pro Tip:** To avoid doing the Telegram Login via the Railway logs, you can:
1. Copy your local `quotex_bot_session.session`, `interactive_bot_ui_session.session`, `bot_state.json`, and `session.json` into a folder named `data` on your computer.
2. Upload them directly to the Railway volume using the Railway CLI or Dashboard (if supported).
