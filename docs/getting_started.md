# Getting started

You need [mise](https://mise.jdx.dev), [uv](https://docs.astral.sh/uv/) and at least one agent on your `PATH`: `claude` (Claude Code) or `pi`.

## Install jk

```sh
git clone <git url> jumpkit && cd jumpkit
mise run setup      # uv sync + git hooks
mise run install    # jk on PATH, linked to this checkout
jk doctor           # which agents jk found, and what is not set up yet
```

## Try the sample profile

```sh
JK_PROFILES=examples/profiles jk -H claude -p example --dry-run   # prints the command, starts nothing
JK_PROFILES=examples/profiles jk -H claude -p example             # starts it: a read-only Claude Code session
```

[`examples/profiles/claude/anthropic/example/`](../examples/profiles/claude/anthropic/example/) is the whole profile: a `profile.yaml` and an `AGENTS.md`.

## Make your own

```sh
jk new reviewer -H claude --provider anthropic -d 'Review PRs' --set tools=Bash,Read -y
jk                    # list your profiles
jk -H claude -p reviewer
jk install completion # tab completion for your shell
```

Profiles are created in `~/.config/jk/profiles/`. To keep them in a repo of your own, pass `--in DIR` to `jk new`, or link a folder with `jk install profiles --from DIR`. [Profiles](profiles.md) describes every key, and [Commands](commands.md) the rest of the CLI.

## The jumpkit skill

The `jumpkit` skill (`.claude/skills/jumpkit/SKILL.md`) teaches an agent to write and check profiles. Install it one of two ways, not both, or pi sees it twice:

- `jk install skill` runs `npx skills add <git url> --copy` ([skills CLI](https://github.com/vercel-labs/skills)), which clones the repo and copies the skill into `~/.claude/skills` for Claude Code and `~/.agents/skills` for pi. The git URL is `skill.source`, or this checkout's `origin` when that is empty, so the copy is what is pushed, not your working tree. `jk uninstall skill` runs `npx skills remove`, and also removes the symlink older versions of jk made;
- `pi install ~/workspace/jumpkit` (or `pi install git:<host>/<you>/jumpkit` once it has a remote) installs this repo as a pi package. Its `package.json` names the skill under `pi.skills`.

Add it to a profile with `skills: [jumpkit]`.

For Claude Code only, the repo is also a one-plugin marketplace (`.claude-plugin/marketplace.json`, plugin root `.claude`): `claude plugin install jumpkit --marketplace <git url>` installs it as the `jumpkit` plugin, from what is pushed. Then `claude plugin disable jumpkit@jumpkit` keeps it out of ordinary sessions, and a profile still loads it with `skills: [jumpkit:jumpkit]`, since jk finds skills in every installed plugin, enabled or not. Use this instead of `jk install skill`, not with it.
