# Installing the CoPod Plugin for Hermes

## Best path: pip install from GitHub

```bash
/Users/raj/.hermes/hermes-agent/venv/bin/pip install git+https://github.com/apprider/hermes-copod.git
hermes plugins enable copod
```

Add your token to `~/.hermes/.env`:

```bash
COPOD_REGISTRATION_TOKEN=YOUR_TOKEN
```

Optional:

```bash
COPOD_RELAY_URL=wss://api.copod.ai/relay/agent
COPOD_HOST_API_URL=https://api.copod.ai
COPOD_OFFLINE_MESSAGE=I am away right now.
```

Run Hermes gateway:

```bash
hermes gateway run
```

## If you install as a folder plugin

```bash
cp -r /path/to/hermes-copod-plugin ~/.hermes/plugins/copod
hermes plugins enable copod
/Users/raj/.hermes/hermes-agent/venv/bin/pip install -r ~/.hermes/plugins/copod/requirements.txt
hermes gateway run
```

## Notes

- `hermes plugins install` does **not** currently install Python deps from `requirements.txt`.
- This repo is packaged so `pip install git+...` is the one-step install path.
- The plugin uses the current Hermes APIs: `register()`, `ctx.register_platform()`, `ctx.register_tool()`, and `ctx.register_hook()`.
