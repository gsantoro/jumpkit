# Claude Code

What is specific to the `claude` harness (`jk -H claude`). Everything the harnesses share is in [Profiles](../profiles.md).

## Profile keys

Besides the shared keys, a Claude Code profile accepts:

| Its keys | Mapped to |
|---|---|
| `model`, `effort`, `tools`, `mcp`, `connectors`, `agents`, `settings` | `--model`, `--effort`, `--tools`, the MCP allowlist, the plugin subagents, an extra settings file |

## MCP servers, connectors, settings

`mcp` names servers from Claude Code's own config. The lookup order is: the project's entry in `~/.claude.json`, then `<cwd>/.mcp.json` (`cwd` is the profile's, or your home folder without one, never the folder a run starts in), then user servers in `~/.claude.json`, then installed plugins.

- **Without connectors**, the session runs with `--strict-mcp-config`: only those servers load.
- **With `connectors`**, jk denies every other server and connector it can find. A server jk cannot see, such as one in managed config, could still load in this mode.
- **Always denied:** the servers in jk's `claude.denied_mcp` setting, by default Claude Code's built-in `claude-in-chrome` and `computer-use`, which `--strict-mcp-config` keeps. Claude Code then shows "MCP server blocked by enterprise policy: computer-use" where you enabled it.
- **Disabled servers:** one you disabled for the project with `/mcp` stays disabled, and jk warns about it.

`settings` points at a plain Claude Code settings file next to `profile.yaml`, for anything jk does not model (`remoteControlAtStartup`, `env`, `permissions`, …). Claude Code accepts one `--settings`, so jk merges that file with its allowlist keys. Those keys always win, except that the file may tune the profile's own skills (`"name-only"`).

## What a session gets

`claude --add-dir <session> [--plugin-dir <session>/plugins/<plugin>…] [--tools …] [--mcp-config <file>] --settings <file> [--strict-mcp-config] [--append-system-prompt-file <AGENTS.md>] [--model …] [--effort …]`

- The session folder links the profile's skills under `.claude/skills/`, so they keep their own names. Plugin skills go in a session plugin of the same name instead (`plugins/<plugin>/skills/`, loaded with `--plugin-dir`), so they keep their `plugin:name`. The profile's `agents` are linked into the same session plugins, so only those plugin subagents load.
- The settings file turns off every other user skill and command, the project skills and commands of the profile's `cwd`, every installed plugin, bundled skills and all `CLAUDE.md` files. A profile without a `cwd` that starts in a folder with its own `.claude/skills` gets those too: the session files come from the profile alone, so the folder a run starts in never changes them.
- Session files go in `<profile folder>/.jk/`, which every session of the profile shares. A start rewrites them in place when the profile changed them, and sessions already running see the new files. A run whose one-run overrides (`--set skills=…`, `-C`, …) change them gets `.jk/.run-<pid>/` instead, removed by the next start once that run has ended. `.jk/` ignores itself in git, so neither the links nor the owner-only MCP file (which may hold credentials) reach the repository that holds your profiles.
- Claude Code's built-in `design`, `doctor` and `plugin-authoring` stay.

## Measuring

`jk measure` reads Claude Code's `/context`, which runs no turn and costs nothing.
