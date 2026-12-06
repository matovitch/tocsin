# tocsin

One call, many notification backends. Python 3.11+, standard library only.

```python
import tocsin

tocsin.send("s8 done", "valA 3.71e-3 @135k", priority=1, data={"step": 135_000})
```

Every configured backend gets the same message. Backends with no credentials
are skipped. `send` never raises: it logs a warning and returns a dict
mapping each backend to `None` on success or an error string on failure.

```python
results = tocsin.send("s8 done", "valA 3.71e-3 @135k")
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
url    = "https://example.com/hooks/tocsin"
secret = "signing-secret"
```

| Setting | Environment |
| --- | --- |
| Pushover token | `PUSHOVER_TOKEN` |
| Pushover user | `PUSHOVER_USER` |
| Webhook URL | `TOCSIN_WEBHOOK_URL` |
| Webhook secret | `TOCSIN_WEBHOOK_SECRET` |
| Config path | `TOCSIN_CONFIG` |
| Default `source` | `TOCSIN_SOURCE` |

`tocsin.send()` looks for `TOCSIN_CONFIG`, then `./secrets.toml`, then
`~/.config/tocsin.toml`, and overlays the environment.

For tests or a second set of credentials:

```python
n = tocsin.Tocsin.from_toml("secrets.toml")
n = tocsin.Tocsin.from_env()
n.send("title", "message")

n = tocsin.Tocsin(
    tocsin.pushover(token, user),
    tocsin.webhook(url, secret),
    source="lpap",
)
```

Optional `url` and `url_title` arguments are passed through as a Pushover
supplementary link. Priority `2` (emergency) gets Pushover's required
`retry` / `expire` defaults.

## CLI

```bash
python -m tocsin "s8 done" "valA 3.71e-3 @135k"
python -m tocsin "s8 done" "valA 3.71e-3 @135k" -p 1 -c secrets.toml
```

Exit status is `0` on success, `1` if a backend failed, `2` if nothing was
configured.

## Verifying a webhook

The webhook is a JSON POST of `{title, message, priority, data, source, ts}`
with `X-Hub-Signature-256: sha256=<hex>` over the raw body (HMAC-SHA256):

```python
import json
import tocsin

def handle(body: bytes, signature: str, secret: str) -> dict:
    if not tocsin.verify(body, signature, secret):
        raise PermissionError("bad signature")
    return json.loads(body)
```

## Install

```bash
# from a local checkout
pip install .
# or, once the GitHub repo exists:
pip install git+https://github.com/matovitch/tocsin.git
```

A conda package is built with `rattler-build` (`pixi run test` builds and tests
it). After the `tocsin` channel exists on prefix.dev:

```bash
pixi workspace channel add https://prefix.dev/matovitch/tocsin
pixi add tocsin
```
