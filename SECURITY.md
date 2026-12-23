# Security

## Reporting

Please report vulnerabilities privately through GitHub's **Report a vulnerability** button on the Security tab, not in a public issue.

## Things to know

- **The gateway** listens on `127.0.0.1` by default. If you bind it to another address, it requires a bearer token (`<home>/logs/gateway_token`). Even then, only expose it on a private network (a firewall rule, Tailscale, a VPN), never to the internet.
- **Ollama has no authentication.** Keep it on localhost and let the gateway be the only thing you expose.
- **Cloud workers are read-only.** Claude runs with `Read`, `Grep` and `Glob` only, and Codex runs with `-s read-only`. Both can still *read* files in the working folder you point homerelay at, so don't point it at folders containing secrets you wouldn't share with those providers.
- **`/uncensored`** keeps every prompt on your machine.
