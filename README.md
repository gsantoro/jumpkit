# Jumpkit

Jumpkit (short alias: `jk`) starts pi or Claude Code with one profile. The profile gives the agent its only prompt and exact allowlists: skills, built-in tools, and for Claude Code, MCP servers and claude.ai connectors. No global or project `AGENTS.md`/`CLAUDE.md` files load. The rest of your agent setup stays as it is: credentials, extensions, hooks, permissions.

```sh
mise run setup && mise run install                                 # jumpkit and jk on PATH
JK_PROFILES=examples/profiles jk -H claude -p example --dry-run    # try the sample profile
jk new reviewer -H claude --provider anthropic -d 'Review PRs' -y  # make your own
jk -H claude -p reviewer                                           # start it
```

## Documentation

- [Getting started](docs/getting_started.md): install Jumpkit, try the sample profile, make your own, install the jumpkit skill
- [Commands](docs/commands.md): the whole CLI, handing work to another profile with `jk send`, costs in the list
- [Profiles](docs/profiles.md): where they live, the shared `profile.yaml` keys, inheritance, skills
- Per harness: [Claude Code](docs/harnesses/claude.md) (MCP servers, connectors, settings, what a session gets) and [pi](docs/harnesses/pi.md)
- [Configuration](docs/configuration.md): `~/.config/jk/config.yaml`, default harness and provider, allowed models
- [Architecture](docs/architecture.md): the adapters, and how to add a harness
- [Development](docs/development.md): the mise tasks ([one page each](docs/tasks/README.md)) and the tests

## License

[MIT](LICENSE)
