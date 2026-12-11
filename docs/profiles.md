# Profiles

A launchable profile lives at `~/.config/jk/profiles/<harness>/<provider>/<name>/` (root: `$JK_PROFILES`). Pi profiles default to `openai`; use `--provider openrouter` to select the OpenRouter variant. If your user config still sets `default_provider.pi: openai-codex`, remove that override or change it to `openai`. The folder holds `profile.yaml`, an optional `AGENTS.md` or `AGENTS.md.j2`, and any harness file the YAML points at. This repo installs no profiles. [`examples/profiles/claude/anthropic/example/`](../examples/profiles/claude/anthropic/example/) is a small one to read or copy, and `JK_PROFILES=examples/profiles jk -H claude -p example --dry-run` shows what it starts. Create your own with `jk new`, or keep yours in a repo of their own under the same layout (`profiles/<harness>/<provider>/<name>/`) and link them into the root with `jk install profiles --from DIR`. Reusable definitions in that folder's `shared/` are never launchable.

A child YAML can set `extends: ../../../shared/code/profile.yaml` (relative to its own file). Fields inherit from the parent; an explicitly set scalar replaces its parent, lists such as `skills` replace the entire list, and declared `variables` merge by key. Relative paths in inherited `cwd`, `settings`, and `skills` resolve from the file that declared them. A missing parent, cycle, invalid field, or path escaping the profile's source tree stops the launch. A provider-specific prompt replaces an inherited prompt; otherwise the closest ancestor's plain `AGENTS.md` or `AGENTS.md.j2` is used. Templates have only declared `variables`, with no environment, secrets, imports, or attribute access; an undefined variable fails before launch. Plain prompts need no template. Rendered prompts are cached with owner-only permissions, leaving source files unchanged.

`profile.yaml` holds the shared keys, plus the keys of its agent:

```yaml
# profiles/claude/anthropic/notes-writer/profile.yaml
name: notes-writer                  # the folder's name; jk refuses a mismatch
description: Example notes
cwd: ~/workspace/notes                 # optional: where the agent starts; relative = from this folder
skills:                                # names, origin:name or paths
  - example-plugin
model: claude-haiku-5-5                # must belong to allowed_models.claude.anthropic
effort: medium                         # --effort
tools: [Bash, Edit, Read, Skill, Write]   # --tools: 37k -> 6.5k tokens of context here
mcp: [context7]                        # MCP servers from Claude Code's own config
connectors: [Gmail]                    # claude.ai connectors
agents: [adarga-dev:pr-reviewer]       # plugin subagents, as plugin:agent; no other plugin agent loads
settings: claude.json                  # plain Claude Code settings in this folder (optional)
context:                               # written by jk measure; jk shows only the number
  tokens: 6500                         # measured 2026-11-28 14:31 UTC
```

| Agent | Its keys | Mapped to |
|---|---|---|
| `pi` | `model`, `effort`, `tools` | `--model`, `--thinking`, `--tools` (`[]` = `--no-tools`) |
| `claude` | `model`, `effort`, `tools`, `mcp`, `connectors`, `agents`, `settings` | `--model`, `--effort`, `--tools`, the MCP allowlist, the plugin subagents, an extra settings file |

A key another agent has is an error (`mcp` in a pi profile). Profile names can be anything a folder can be called, command names included, because sessions always start with `-p`.

## Skills

The same skill entries work for both agents. jk looks for skills in this order:

1. user folders `~/.claude/skills`, `~/.agents/skills`, `~/.pi/agent/skills` (`JK_SKILL_ROOTS`, colon-separated, replaces this list);
2. project folders in the profile's `cwd`: `.claude/skills`, `.agents/skills`, `.pi/skills`;
3. installed Claude Code plugins (`~/.claude/plugins/installed_plugins.json`);
4. pi packages in `~/.pi/agent/settings.json` (git and local sources).

- **A name** (`example-plugin`) takes the first match.
- **`origin:name`** (`gsantoro:example-plugin`, `skills:tdd`) picks a Claude Code plugin by name, or a pi package by the last part of its source.
- **A path** (containing `/` or starting with `~`) points at a skill folder. Relative paths start at the YAML file that declared them.
- A skill that cannot be found stops the launch. `jk skills` shows what jk can find.

## Claude Code: MCP servers, connectors, settings

`mcp` names servers from Claude Code's own config. The lookup order is: the project's entry in `~/.claude.json`, then `<cwd>/.mcp.json` (`cwd` is the profile's, or your home folder without one, never the folder a run starts in), then user servers in `~/.claude.json`, then installed plugins.

- **Without connectors**, the session runs with `--strict-mcp-config`: only those servers load.
- **With `connectors`**, jk denies every other server and connector it can find. A server jk cannot see, such as one in managed config, could still load in this mode.
- **Always denied:** the servers in jk's `claude.denied_mcp` setting, by default Claude Code's built-in `claude-in-chrome` and `computer-use`, which `--strict-mcp-config` keeps. Claude Code then shows "MCP server blocked by enterprise policy: computer-use" where you enabled it.
- **Disabled servers:** one you disabled for the project with `/mcp` stays disabled, and jk warns about it.

`settings` points at a plain Claude Code settings file next to `profile.yaml`, for anything jk does not model (`remoteControlAtStartup`, `env`, `permissions`, …). Claude Code accepts one `--settings`, so jk merges that file with its allowlist keys. Those keys always win, except that the file may tune the profile's own skills (`"name-only"`).

pi runs with `--no-mcp`.

## What each agent gets

- **pi**: `pi --no-skills --skill <path>… --no-context-files --no-mcp [--append-system-prompt <AGENTS.md>] [--model …] [--thinking …] [--tools …]`.
- **Claude Code**: `claude --add-dir <session> [--plugin-dir <session>/plugins/<plugin>…] [--tools …] [--mcp-config <file>] --settings <file> [--strict-mcp-config] [--append-system-prompt-file <AGENTS.md>] [--model …] [--effort …]`.
  - The session folder links the profile's skills under `.claude/skills/`, so they keep their own names. Plugin skills go in a session plugin of the same name instead (`plugins/<plugin>/skills/`, loaded with `--plugin-dir`), so they keep their `plugin:name`. The profile's `agents` are linked into the same session plugins, so only those plugin subagents load.
  - The settings file turns off every other user skill and command, the project skills and commands of the profile's `cwd`, every installed plugin, bundled skills and all `CLAUDE.md` files. A profile without a `cwd` that starts in a folder with its own `.claude/skills` gets those too: the session files come from the profile alone, so the folder a run starts in never changes them.
  - Session files go in `<profile folder>/.jk/`, which every session of the profile shares. A start rewrites them in place when the profile changed them, and sessions already running see the new files. A run whose one-run overrides (`--set skills=…`, `-C`, …) change them gets `.jk/.run-<pid>/` instead, removed by the next start once that run has ended. `.jk/` ignores itself in git, so neither the links nor the owner-only MCP file (which may hold credentials) reach the repository that holds your profiles.
  - Claude Code's built-in `design`, `doctor` and `plugin-authoring` stay.
- **Measuring** (`jk measure`): Claude Code reports `/context`, which runs no turn and costs nothing. pi has to run one minimal turn, which costs about $0.0001. `jk` only reads the stored numbers.
