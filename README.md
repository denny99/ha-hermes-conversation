# Hermes Conversation for Home Assistant

> ⚠️ **AI generated only** — This integration was written entirely by an AI assistant (Claude). It has not been manually reviewed line-by-line or extensively tested in the wild. Use at your own risk, expect rough edges, and please open issues / PRs if you hit problems.

A Home Assistant custom integration that plugs [Hermes Agent](https://github.com/NousResearch/hermes-agent) in as a **conversation agent for Assist**: whatever you say or type to Home Assistant is answered by Hermes, through its OpenAI-compatible Responses API, streamed.

## Features

- **Voice-friendly answers**: short spoken replies without Markdown, emojis, URLs or entity IDs. Stories and fairy tales are told in full and read aloud.
- **Reasoning effort per request**: simple commands run fast (default `low`), research gets at least `medium`, stories `high` (keyword based, see `effort.py`).
- **Long tasks go to your phone**: if Hermes stays silent longer than the handoff time (default 45 s), Assist says so and sends the final answer through the configured notify service to your phone, plus a Home Assistant notification. If Hermes is silent for more than 8 s at the start, the voice says a short bridging sentence.
- **Room awareness**: when a request comes from a voice satellite, Hermes is told which area the satellite is in.
- **Text requests** (automations via `conversation.process`, the chat in the HA frontend) get text rules instead of the voice rules, so they can follow an exact answer format.

> **Language:** the instructions sent to Hermes and the phrases the integration speaks itself (bridging sentence, handoff notice, error messages) are currently **German**, and so are the keywords that pick the reasoning effort. *Additional instructions* lets you steer Hermes, but expect German from the integration itself.

## Requirements

- Home Assistant ≥ 2025.10
- A running [Hermes Agent](https://github.com/NousResearch/hermes-agent) with its **API server enabled** (`API_SERVER_ENABLED=true`, `API_SERVER_KEY`, port `8642`), reachable from Home Assistant. See the [Hermes API server docs](https://hermes-agent.nousresearch.com/docs/user-guide/features/api-server).
- *(Optional, recommended)* so that Hermes can read and control your home itself: the `homeassistant` platform in Hermes, with its own HA user and long-lived token (see the Hermes Agent docs). Without it Hermes can talk, but not switch anything.
- *(Optional)* for the phone handoff, a notify service (`notify.<name>`), e.g. a notify group of your phones.

### Example: Hermes Agent with the API server enabled

A minimal `docker-compose.yml` sketch; take the volume for `~/.hermes`, the model provider keys and everything else from the `docker-compose.yml` in the Hermes Agent repo:

```yaml
services:
  hermes:
    build: https://github.com/NousResearch/hermes-agent.git
    container_name: hermes
    restart: unless-stopped
    ports:
      - "8642:8642"
    environment:
      - API_SERVER_ENABLED=true
      - API_SERVER_HOST=0.0.0.0
      - API_SERVER_KEY=${API_SERVER_KEY}   # a long random secret, also entered in Home Assistant
```

Do not expose port 8642 to the internet.

## Installation

### Via HACS (recommended)

1. HACS → **Integrations** → three-dot menu → **Custom repositories**
2. Repository: `https://github.com/denny99/ha-hermes-conversation`
3. Category: `Integration`
4. Add → search for **Hermes Conversation** → install
5. Restart Home Assistant

### Manual

```bash
cd /config/custom_components
git clone https://github.com/denny99/ha-hermes-conversation.git tmp
mv tmp/custom_components/hermes_conversation .
rm -rf tmp
```

Then restart Home Assistant.

## Setup

1. **Settings → Devices & Services → Add Integration → "Hermes Conversation"**
2. Enter the **URL** of the Hermes API (e.g. `http://hermes:8642`) and the **API key** (`API_SERVER_KEY`).
3. **Settings → Voice assistants → your assistant → Conversation agent**: pick **Hermes**.

## Configuration options

**Settings → Devices & Services → Hermes Conversation → Configure**

| Option | Default | Purpose |
|--------|---------|---------|
| Maximum run time | 600 s | also covers runs that continue in the background after the handoff |
| Hand off to the phone after | 45 s of silence | at most 120 s |
| Phone target | `notify` (all) | name of the notify service without `notify.`; also passed to Hermes in its instructions |
| Reasoning effort | `low` | for simple requests |
| Additional instructions | empty | appended to the voice rules |

## Development

The tests in `tests_ha/` run against Home Assistant (via `pytest-homeassistant-custom-component`); the plain unit tests in `tests/` (client and effort selection) run without it:

```bash
python3.13 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest tests_ha -v                         # with Home Assistant
python -m pytest tests -v -p no:homeassistant        # client only
```

Or without a venv, using [uv](https://docs.astral.sh/uv/):

```bash
uv run --no-project --python 3.13 --with-requirements requirements-dev.txt python -m pytest -q tests_ha
uv run --no-project --python 3.13 --with-requirements requirements-dev.txt python -m pytest -q tests -p no:homeassistant
```

The versions of `hassil` and `home-assistant-intents` in `requirements-dev.txt` must match the Home Assistant version that `pytest-homeassistant-custom-component` pulls in (listed in `homeassistant/components/conversation/manifest.json`). Bump them together.

### Releasing

Versions are managed automatically by [python-semantic-release](https://python-semantic-release.readthedocs.io/) on every push to `main`. Use [Conventional Commits](https://www.conventionalcommits.org/) to control the version bump:

| Prefix | Effect |
|--------|--------|
| `feat: …` | minor bump (new feature) |
| `fix: …` | patch bump (bug fix) |
| `perf: …` | patch bump |
| `docs:` / `chore:` / `refactor:` / `test:` / `ci:` | no version bump |
| `BREAKING CHANGE:` in body | major bump |

The CI runs both test sets first; only when they pass will a release be created.

## License

MIT — see [LICENSE](LICENSE)

## Credits

- [NousResearch/hermes-agent](https://github.com/NousResearch/hermes-agent) for Hermes Agent
- Anthropic for Claude
