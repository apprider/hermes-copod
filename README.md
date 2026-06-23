# Hermes CoPod Plugin

CoPod integration for Hermes.

This plugin now follows the current Hermes plugin system:

- registers a **CoPod gateway platform** (`copod`)
- registers CoPod **host API tools** for active CoPod turns only
- is **pip-installable** with dependencies included
- is also still usable as a directory plugin if needed

## Recommended install

```bash
/Users/raj/.hermes/hermes-agent/venv/bin/pip install git+https://github.com/apprider/hermes-copod.git
hermes plugins enable copod
```

Then set your token:

```bash
printf '\nCOPOD_REGISTRATION_TOKEN=YOUR_TOKEN\n' >> ~/.hermes/.env
```

Optional:

```bash
printf 'COPOD_RELAY_URL=wss://api.copod.ai/relay/agent\n' >> ~/.hermes/.env
printf 'COPOD_HOST_API_URL=https://api.copod.ai\n' >> ~/.hermes/.env
printf 'COPOD_OFFLINE_MESSAGE=I am away right now.\n' >> ~/.hermes/.env
```

Start Hermes gateway:

```bash
hermes gateway run
```

## Alternative: directory install

```bash
cp -r packages/hermes-copod-plugin ~/.hermes/plugins/copod
hermes plugins enable copod
hermes gateway run
```

If you use the directory install, dependencies are **not** auto-installed by Hermes. Install them into the Hermes venv:

```bash
/Users/raj/.hermes/hermes-agent/venv/bin/pip install -r ~/.hermes/plugins/copod/requirements.txt
```

## Why pip install is recommended

`hermes plugins install owner/repo` clones plugin code, but does not install Python dependencies from `requirements.txt`.

This repo includes `pyproject.toml` + a Hermes entry point, so `pip install git+...` installs:

- the plugin
- `websockets`
- `aiohttp`

in one step.
