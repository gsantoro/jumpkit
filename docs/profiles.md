# Profiles

A launchable profile lives at `~/.config/jk/profiles/<harness>/<provider>/<name>/` (root: `$JK_PROFILES`). Pi profiles default to `openai`; use `--provider openrouter` to select the OpenRouter variant. If your user config still sets `default_provider.pi: openai-codex`, remove that override or change it to `openai`. The folder holds `profile.yaml`, an optional `AGENTS.md` or `AGENTS.md.j2`, and any harness file the YAML points at. This repo installs no profiles. [`examples/profiles/claude/anthropic/example/`](../examples/profiles/claude/anthropic/example/) is a small one to read or copy, and `JK_PROFILES=examples/profiles jk -H claude -p example --dry-run` shows what it starts. Create your own with `jk new`, or keep yours in a repo of their own under the same layout (`profiles/<harness>/<provider>/<name>/`) and link them into the root with `jk install profiles --from DIR`. Reusable definitions in that folder's `shared/` are never launchable.

A child YAML can set `extends: ../../../shared/code/profile.yaml` (relative to its own file). Fields inherit from the parent; an explicitly set scalar replaces its parent, lists such as `skills` replace the entire list, and declared `variables` merge by key. Relative paths in inherited `cwd`, `settings`, and `skills` resolve from the file that declared them. A missing parent, cycle, invalid field, or path escaping the profile's source tree stops the launch. A provider-specific prompt replaces an inherited prompt; otherwise the closest ancestor's plain `AGENTS.md` or `AGENTS.md.j2` is used. Templates have only declared `variables`, with no environment, secrets, imports, or attribute access; an undefined variable fails before launch. Plain prompts need no template. Rendered prompts are cached with owner-only permissions, leaving source files unchanged.

`profile.yaml` holds the shared keys, plus the keys of its agent:

```yaml
# profiles/claude/anthropic/notes-writer/profile.yaml
name: notes-writer                  # the folder's name; jk refuses a mismatch
description: Example notes
cwd: ~/workspace/notes                 # optional: where the agent starts; relative = from this folder
single: true                           # optional: one instance per Herdr workspace (default false)
skills:                                # names, origin:name or paths
  - example-plugin
model: claude-haiku-5-5                # must belong to allowed_models.claude.anthropic
effort: medium                         # --effort
tools: [Bash, Edit, Read, Skill, Write]   # --tools: 37k -> 6.5k tokens of context here
mcp: [context7]                        # MCP servers from Claude Code's own config
connectors: [Gmail]                    # claude.ai connectors
agents: [review-tools:pr-reviewer]       # plugin subagents, as plugin:agent; no other plugin agent loads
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
- **`origin:name`** (`my-plugins:example-plugin`, `skills:tdd`) picks a Claude Code plugin by name, or a pi package by the last part of its source.
- **A path** (containing `/` or starting with `~`) points at a skill folder. Relative paths start at the YAML file that declared them.
- A skill that cannot be found stops the launch. `jk skills` shows what jk can find.

## Per harness

The keys only one harness has, the exact command a session is started with, and how its context is measured:

- [Claude Code](harnesses/claude.md): `mcp`, `connectors`, `agents`, `settings`
- [pi](harnesses/pi.md)

`jk` only reads the numbers `jk measure` stored.
