# Optional gateway / organizer review

The compiler, runtime, auto test, and `qwan-studio organize` are fully local. They do
not make network requests.

`qwan-studio organize` already produces a safe machine-readable plan:

```sh
qwan-studio organize --plan-json
cat organize-plan.json
```

That file contains only relative paths, proposed destinations, and a short
reason. It does **not** contain file contents.

If you later want an external reviewer (for example a KiloCode-compatible
gateway) to look at the structure, the contract is deliberately small:

1. Run `qwan-studio organize --plan-json`.
2. Send `organize-plan.json` plus a project summary if you choose.
3. Keep the response limited to move suggestions; apply them through
   `qwan-studio organize --apply` or by hand.

A disabled example config lives at `config/gateway.example.json`:

```json
{
  "enabled": false,
  "provider": "kilocode",
  "mode": "anonymous",
  "base_url": "",
  "api_key_env": "KILOCODE_API_KEY",
  "send_file_contents": false
}
```

Recommended privacy defaults:

- `enabled: false`
- never send file contents for a structure review
- keep the API key in an environment variable, never in the repo
- review the generated plan before `--apply`

No gateway call is implemented yet on purpose. The local organizer is useful
without one, and adding a provider later should be an explicit opt-in.
