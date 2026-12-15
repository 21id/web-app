# Telegram key rotation

The portal verifies Telegram with two keys derived from the bot token: `MINI_KEY` (Mini App) and `WIDGET_KEY` (login widget). The token and the derived keys are production secrets and are never stored in GitHub or given to CI.

1. After revoking or changing the token in BotFather, run `uv run python -m web21.keys` on a trusted machine and enter the token interactively. It writes `.telegram.env` with mode 0600 and refuses to overwrite an existing file, so remove the old file first.
2. Store `MINI_KEY` and `WIDGET_KEY` in the production secret manager only.
3. Redeploy every replica with the new file, then delete `.telegram.env` from the operator machine.
4. Confirm with a real Telegram sign-in from both the Mini App and the login widget.

Rotate both keys whenever the bot token changes or may have leaked.
