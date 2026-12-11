# jk

`jk` starts pi or Claude Code with one profile. The profile gives the agent its only prompt and exact allowlists: skills, built-in tools, and for Claude Code, MCP servers and claude.ai connectors. No global or project `AGENTS.md`/`CLAUDE.md` files load. The rest of your agent setup stays as it is: credentials, extensions, hooks, permissions.

## Commands

```sh
# profiles: -H HARNESS --provider PROVIDER -p NAME; omitted dimensions use config defaults
jk                                        # list every profile: name and model
jk ls --verbose                           # harness, provider, skills, context, costs and description too
jk -H claude --provider anthropic          # only Claude Code's Anthropic profiles
jk new [NAME]                             # create one (name and description required); in a terminal it asks for what the flags leave out
jk new reviewer -H claude --provider anthropic -s review --set mcp=context7 --set tools=Bash,Read -d 'Review PRs' -y
jk rm [NAME…] [-H HARNESS] [--provider PROVIDER]   # unlink links; delete real folders only after confirmation
jk measure [PROFILE…] [-H HARNESS | --all-agents] [--provider PROVIDER]   # runs real sessions (not a dry run)
jk skills tdd                             # find skills a profile can name: name, origin, path

# sessions
JK_PROFILES=examples/profiles jk -H claude -p example --dry-run   # try the sample profile from a checkout: nothing installed, nothing started
jk -p notes-writer                     # pi/openai by default (or your user config)
jk -H claude --provider anthropic -p notes-writer
jk -H pi --provider openai -p notes-writer --dry-run  # print the command, start nothing
jk -H pi --provider openrouter -p code -m openrouter/z-ai/glm-5.3-flash -C ~/src
jk -H pi -p notes-writer -- -p "summarise README.md"  # args after -- go to the agent, last
jk switch -H claude --provider anthropic -p plan-writer
jk send -p script-writer "summarise <url>"   # inside Herdr: hand a task to an idle instance, or start one; returns at once
jk send -p wiki-writer --fresh -      # a new session first; the brief from stdin
jk send -p reader --wait "triage <id>"   # sync: wait for the reply and print it
jk reply --to w1:p5 "wrote <note>"         # from a worker: report back to the pane that sent the brief
jk close -p script-writer                   # quit its finished instances in this workspace, close their panes (and an emptied workspace)

# any profile key or jk setting, for one run
jk -H claude -p notes-writer --set tools=Read,Grep --set effort=high --set skills=tdd
jk --config default_provider.pi=openai -p notes-writer  # --config goes before the rest

# setup
jk install [profiles|skill|completion]    # no argument: all three (profiles only if profiles.bundled exists)
jk install profiles --from DIR [--force]  # link a folder of profiles into the root
jk uninstall [profiles|skill|completion]  # remove only what jk install made
jk doctor                                 # agents, skill link, profile links, completion
```

Tab completion covers profiles in the chosen harness/provider, harnesses, providers, profile keys for `--set`, settings for `--config`, skills, shells and folders for `-C`.

With a `cwd`, jk starts the agent there with `$PWD` set to it, as `cd` would. `jk` stays the agent's parent: it passes on the agent's exit code, and Ctrl-C goes to the agent. One terminal runs one jk session, so a session refuses to start inside another.

### Handing work to another profile

`jk send -p PROFILE BRIEF` and `jk reply` run inside Herdr (`HERDR_ENV=1`). jk does all the Herdr work itself, through the `herdr` CLI and as its skill says, so no agent needs the Herdr skill to route.

- **Instances.** A profile's instances are the Herdr agents named `<provider>-<profile>` or `<provider>-<profile>-<n>` (long names are shortened with a stable hash) that run its harness. `jk send` prompts the first idle one in the caller's Herdr workspace, never one in another workspace. When none is idle, it starts the next one, with no limit on how many.
- **Layout.** Each instance gets a tab of its own in the caller's workspace (`HERDR_WORKSPACE_ID`), so it stays next to the router that started it. A caller without one puts the profile's first instance in a new workspace labelled with the profile, without moving focus, and later instances in tabs there. An instance starts in its profile's `cwd`, or else in the folder the caller's agent started in, so relative paths in a brief resolve the same. Tabs are named after the instance and its folder. Each pane runs `jk -H HARNESS --provider PROVIDER -p PROFILE`, and its agent is named after the instance.
- **Never prompted:** a working, blocked or unknown instance, or an agent of the other kind with the same name.
- **`--fresh`** first starts a new session in a reused instance (pi `/new`, Claude Code `/clear`).
- **Replies.** `jk send` returns once the brief is delivered. The brief file (`~/.cache/jk/briefs/<instance>-<time>.md`) ends with a line telling the worker to report back with `jk reply --to <sender pane> "<report>"`. That writes the report to a file and prompts the sender with `Reply from <instance>: read <file>`. A reply Herdr refuses, because the sender is gone or waiting for an answer, stays in its file, and `jk reply` says where.
- **`--wait`** is for syncing on the work instead. It waits for the reply, prints its last 40 lines, and leaves the reply line out of the brief.
- **Cleaning up.** `jk close [-p PROFILE]` quits every finished (idle or done) instance of the profile, or of every profile, with the agent's own command (`/quit`, `/exit`), then closes its pane. Only the current workspace is touched; `--workspace ID` or `--all-workspaces` widen it explicitly. A profile workspace whose panes are all being closed is closed instead. It leaves alone working or blocked instances, the caller's own pane, other agents, and workspaces that hold anything else. Nothing closes by itself, because a closed instance loses its context.
- **Briefs and starts.** `-` reads the brief or report from stdin. A new instance has `send.start_timeout` seconds (60) to get ready. A Claude Code session that stops at the folder-trust prompt still gets its name, and the send fails until you answer the prompt in its pane. Claude Code asks to trust a profile's session folder (`<profile folder>/.jk/`) on every start, because jk passes it with `--add-dir` and that answer lasts one session, unless a folder above it is trusted. Start `claude` once in the folder that holds your profiles (or any folder above it) and trust it, and that covers them all.

A `router` profile can do only this: read the descriptions `jk ls --verbose` prints, hand each task to the profile that fits, and pass on the replies.

### Costs in the list

`jk measure` stores a `cost` block next to `context` in each `profile.yaml`: the model's list price per 1M tokens (input, output, cache read, cache write) and what a 100-turn session costs (the context written to the prompt cache once and read back every turn, plus 150 tokens said and 150 answered per turn). `jk` only reads it, so listing needs no network. It holds no model name (`model` is already in the profile), so re-run `jk measure` after changing the model.

Prices come from OpenRouter's public model list (`prices.url`; Claude, OpenAI and OpenRouter models, with cache rates), cached for a day in `~/.cache/jk/prices.json`. A model the list lacks gets no `cost`. A Claude subscription pays none of this: it is the API price.

## Profiles

A launchable profile lives at `~/.config/jk/profiles/<harness>/<provider>/<name>/` (root: `$JK_PROFILES`). Pi profiles default to `openai`; use `--provider openrouter` to select the OpenRouter variant. If your user config still sets `default_provider.pi: openai-codex`, remove that override or change it to `openai`. The folder holds `profile.yaml`, an optional `AGENTS.md` or `AGENTS.md.j2`, and any harness file the YAML points at. This repo installs no profiles. [`examples/profiles/claude/anthropic/example/`](examples/profiles/claude/anthropic/example/) is a small one to read or copy, and `JK_PROFILES=examples/profiles jk -H claude -p example --dry-run` shows what it starts. Create your own with `jk new`, or keep yours in a repo of their own under the same layout (`profiles/<harness>/<provider>/<name>/`) and link them into the root with `jk install profiles --from DIR`. Reusable definitions in that folder's `shared/` are never launchable.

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

### Skills

The same skill entries work for both agents. jk looks for skills in this order:

1. user folders `~/.claude/skills`, `~/.agents/skills`, `~/.pi/agent/skills` (`JK_SKILL_ROOTS`, colon-separated, replaces this list);
2. project folders in the profile's `cwd`: `.claude/skills`, `.agents/skills`, `.pi/skills`;
3. installed Claude Code plugins (`~/.claude/plugins/installed_plugins.json`);
4. pi packages in `~/.pi/agent/settings.json` (git and local sources).

- **A name** (`example-plugin`) takes the first match.
- **`origin:name`** (`gsantoro:example-plugin`, `skills:tdd`) picks a Claude Code plugin by name, or a pi package by the last part of its source.
- **A path** (containing `/` or starting with `~`) points at a skill folder. Relative paths start at the YAML file that declared them.
- A skill that cannot be found stops the launch. `jk skills` shows what jk can find.

### Claude Code: MCP servers, connectors, settings

`mcp` names servers from Claude Code's own config. The lookup order is: the project's entry in `~/.claude.json`, then `<cwd>/.mcp.json` (`cwd` is the profile's, or your home folder without one, never the folder a run starts in), then user servers in `~/.claude.json`, then installed plugins.

- **Without connectors**, the session runs with `--strict-mcp-config`: only those servers load.
- **With `connectors`**, jk denies every other server and connector it can find. A server jk cannot see, such as one in managed config, could still load in this mode.
- **Always denied:** the servers in jk's `claude.denied_mcp` setting, by default Claude Code's built-in `claude-in-chrome` and `computer-use`, which `--strict-mcp-config` keeps. Claude Code then shows "MCP server blocked by enterprise policy: computer-use" where you enabled it.
- **Disabled servers:** one you disabled for the project with `/mcp` stays disabled, and jk warns about it.

`settings` points at a plain Claude Code settings file next to `profile.yaml`, for anything jk does not model (`remoteControlAtStartup`, `env`, `permissions`, …). Claude Code accepts one `--settings`, so jk merges that file with its allowlist keys. Those keys always win, except that the file may tune the profile's own skills (`"name-only"`).

pi runs with `--no-mcp`.

### What each agent gets

- **pi**: `pi --no-skills --skill <path>… --no-context-files --no-mcp [--append-system-prompt <AGENTS.md>] [--model …] [--thinking …] [--tools …]`.
- **Claude Code**: `claude --add-dir <session> [--plugin-dir <session>/plugins/<plugin>…] [--tools …] [--mcp-config <file>] --settings <file> [--strict-mcp-config] [--append-system-prompt-file <AGENTS.md>] [--model …] [--effort …]`.
  - The session folder links the profile's skills under `.claude/skills/`, so they keep their own names. Plugin skills go in a session plugin of the same name instead (`plugins/<plugin>/skills/`, loaded with `--plugin-dir`), so they keep their `plugin:name`. The profile's `agents` are linked into the same session plugins, so only those plugin subagents load.
  - The settings file turns off every other user skill and command, the project skills and commands of the profile's `cwd`, every installed plugin, bundled skills and all `CLAUDE.md` files. A profile without a `cwd` that starts in a folder with its own `.claude/skills` gets those too: the session files come from the profile alone, so the folder a run starts in never changes them.
  - Session files go in `<profile folder>/.jk/`, which every session of the profile shares. A start rewrites them in place when the profile changed them, and sessions already running see the new files. A run whose one-run overrides (`--set skills=…`, `-C`, …) change them gets `.jk/.run-<pid>/` instead, removed by the next start once that run has ended. `.jk/` ignores itself in git, so neither the links nor the owner-only MCP file (which may hold credentials) reach the repository that holds your profiles.
  - Claude Code's built-in `design`, `doctor` and `plugin-authoring` stay.
- **Measuring** (`jk measure`): Claude Code reports `/context`, which runs no turn and costs nothing. pi has to run one minimal turn, which costs about $0.0001. `jk` only reads the stored numbers.

## Configuration

jk's own settings ship in [`config/defaults.yaml`](config/defaults.yaml), with a comment on each key. To change one, put it in `~/.config/jk/config.yaml` (or the file `$JK_CONFIG` names). Keys you leave out keep their defaults, and an unknown key is an error.

```yaml
# ~/.config/jk/config.yaml
default_harness: pi
default_provider:
  pi: openai                  # bundled default; openrouter is an explicit alternative
allowed_models:
  pi:
    openai: [openai/gpt-6.2-sol, openai/gpt-6.1-terra, openai/gpt-6-luna] # optional: replaces this provider's allowlist
```

`default_harness` and `default_provider.<harness>` resolve `jk -p code`; an explicit `-H` or `--provider` wins. A missing profile in the selected provider fails without falling back to another billing route. `allowed_models.<harness>.<provider>` is an exact, nonempty list; your config may replace it with your own approved model IDs. The final model in the profile, `-m`, `--set model=…`, `jk send`, `jk new`, and `jk measure` is validated before any session starts. Pi models must also exist under the exact provider in the installed `pi --list-models` catalog, read once per command without inference. Missing pi, a failed or malformed catalog, or an unavailable model stops validation with an actionable error. Catalog presence does not establish account entitlement. Forwarding model or API-key overrides after `--` is refused. This is **launch-time validation only**: in-session model switches are outside jk's control. A model prefix identifies the provider in pi but does not prove which credential or subscription pays for a request; check pi's `/login` route before choosing a paid default. `jk measure` actually runs sessions and may incur costs.

Environment variables win over both, and `jk --config KEY=VALUE` (repeatable, before the rest of the command) wins over everything for one run:

| Variable | Replaces |
|---|---|
| `JK_PROFILES` | `profiles.root` (`~/.config/jk/profiles`) |
| `JK_SKILL_ROOTS` | `skills.roots`: user skill folders, colon-separated (default: each agent's own) |
| `XDG_CACHE_HOME` | `cache`: session files go in `$XDG_CACHE_HOME/jk` |
| `JK_CONFIG` | where the config file is |

Inside a session jk sets `JK_SESSION` (config: `session_env`), which `jk switch` reads. `JK_PROFILE`, `JK_HARNESS` and `JK_PROVIDER` identify the resolved selection. `jk send` inherits the sender's harness and provider; the recipient's profile supplies its own approved model. A standalone send uses configured defaults. Explicit flags override inherited selection.

## Adapters

Each agent is a package in `src/jk/adapters/<name>/`, holding everything that knows its files, flags and output, one module per topic (Claude Code: `mcp`, `settings`, `skills`, `plugins`, `session`, `measure`; pi: `packages`, `measure`). An adapter declares:
- the keys its profiles accept (`schema`), which it maps to the agent's own flags;
- where its agent keeps skills;
- how a session reports its context size.

The shared code knows shared keys including `description`, `cwd`, `skills`, `variables` and `context`. Adding a harness means one adapter package, one line in `ADAPTERS`, and a `profiles/<harness>/<provider>/` tree.

## Development

```sh
mise run setup                 # uv sync + git hooks (ruff and task docs on commit, pytest on push)
mise run install               # jk on PATH, linked to this checkout
mise run jk:install            # jk install: profile links, skill link, completion
mise run doctor                # jk on PATH is this checkout, then jk doctor
mise run run -- -p NAME --dry-run   # jk from this checkout
```

Every task is a file in `mise-tasks/`: bash when it is short, Python when it is longer. Each one documents itself in its `#MISE`/`#USAGE` header. `mise run docs` renders those headers into [`docs/tasks/`](docs/tasks/README.md), and the commit hook fails when a page is out of date. The tests (`mise run test`) run every command through `cli.main` against a fake home under `tmp_path`, so nothing on the machine is read or written. Agents and Herdr are stubbed, except for `switch`, which runs real child processes.

The `jumpkit` skill (`.claude/skills/jumpkit/SKILL.md`) teaches an agent to write and check profiles. Install it one of two ways, not both, or pi sees it twice:

- `jk install skill` runs `npx skills add <git url> --copy` ([skills CLI](https://github.com/vercel-labs/skills)), which clones the repo and copies the skill into `~/.claude/skills` for Claude Code and `~/.agents/skills` for pi. The git URL is `skill.source`, or this checkout's `origin` when that is empty, so the copy is what is pushed, not your working tree. `jk uninstall skill` runs `npx skills remove`, and also removes the symlink older versions of jk made;
- `pi install ~/workspace/jumpkit` (or `pi install git:<host>/<you>/jumpkit` once it has a remote) installs this repo as a pi package. Its `package.json` names the skill under `pi.skills`.

Add it to a profile with `skills: [jumpkit]`.

For Claude Code only, the repo is also a one-plugin marketplace (`.claude-plugin/marketplace.json`, plugin root `.claude`): `claude plugin install jumpkit --marketplace <git url>` installs it as the `jumpkit` plugin, from what is pushed. Then `claude plugin disable jumpkit@jumpkit` keeps it out of ordinary sessions, and a profile still loads it with `skills: [jumpkit:jumpkit]`, since jk finds skills in every installed plugin, enabled or not. Use this instead of `jk install skill`, not with it.
