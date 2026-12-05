# nudge

One call, many notification backends. Python 3.11+, standard library only.

```python
import nudge

nudge.send("s8 done", "valA 3.71e-3 @135k", priority=1, data={"step": 135_000})
```

Every configured backend gets the same message. Backends with no credentials
are skipped. `send` never raises: it logs a warning and returns a dict
mapping each backend to `None` on success or an error string on failure.

```python
results = nudge.send("s8 done", "valA 3.71e-3 @135k")
if not results.ok:
    ...  # results["webhook"] is an error string
```

## Config

A TOML file, environment variables, or both (env wins):

```toml
# secrets.toml — the [pushover] section matches lpap's existing layout
[pushover]
token = "app-token"
user  = "user-key"

[webhook]
url    = "https://example.com/hooks/nudge"
secret = "signing-secret"
```

| Setting | Environment |
| --- | --- |
| Pushover token | `PUSHOVER_TOKEN` |
| Pushover user | `PUSHOVER_USER` |
| Webhook URL | `NUDGE_WEBHOOK_URL` |
| Webhook secret | `NUDGE_WEBHOOK_SECRET` |
| Config path | `NUDGE_CONFIG` |
| Default `source` | `NUDGE_SOURCE` |

`nudge.send()` looks for `NUDGE_CONFIG`, then `./secrets.toml`, then
`~/.config/nudge.toml`, and overlays the environment.

For tests or a second set of credentials:

```python
n = nudge.Nudge.from_toml("secrets.toml")
n = nudge.Nudge.from_env()
n.send("title", "message")

n = nudge.Nudge(
    nudge.pushover(token, user),
    nudge.webhook(url, secret),
    source="lpap",
)
```

Optional `url` and `url_title` arguments are passed through as a Pushover
supplementary link. Priority `2` (emergency) gets Pushover's required
`retry` / `expire` defaults.

## CLI

```bash
python -m nudge "s8 done" "valA 3.71e-3 @135k"
python -m nudge "s8 done" "valA 3.71e-3 @135k" -p 1 -c secrets.toml
```

Exit status is `0` on success, `1` if a backend failed, `2` if nothing was
configured.

## Verifying a webhook

The webhook is a JSON POST of `{title, message, priority, data, source, ts}`
with `X-Signature: sha256=<hex>` over the raw body (HMAC-SHA256):

```python
import json
import nudge

def handle(body: bytes, signature: str, secret: str) -> dict:
    if not nudge.verify(body, signature, secret):
        raise PermissionError("bad signature")
    return json.loads(body)
```

## Install

```bash
pip install git+https://github.com/USER/nudge.git
# or, from a local checkout:
pip install .
```
