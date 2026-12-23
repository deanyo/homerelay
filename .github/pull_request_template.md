## Summary

<!-- Why first, then anything non-obvious. Link the issue: Fixes #123. -->

## Testing

<!-- What you ran, and on what: OS, GPU, which subscriptions were logged in.
     Paste the output of the real command your change affects
     (homerig doctor --json, homerig status, homerig benchmark). -->

## Checklist

- [ ] Inside the scope in CONTRIBUTING.md, and linked to an issue if it adds a feature
- [ ] `ruff check .` and `pytest` pass
- [ ] I've read and run this change myself, whoever or whatever wrote it
- [ ] Hardware-dependent changes say what they were and weren't tested on (docs/hardware.md)
- [ ] No paid-API paths, personal defaults or calls without a timeout (AGENTS.md)
