# Commands

```sh
# profiles: -H HARNESS --provider PROVIDER -p NAME; omitted dimensions use config defaults
jk                                        # list every profile: name and model
jk ls --verbose                           # harness, provider, skills, context, costs and description too
jk ls -vvv --columns name,pinned,skill_names  # only these columns: harness, provider, name, skills, context, model, price, turns, description, pinned, skill_names
jk ls --json                                # every field, for agents and scripts; --columns narrows it
jk ls -vvv --vim                            # open in vim, read-only and unwrapped
jk -H claude --provider anthropic          # only Claude Code's Anthropic profiles
jk new [NAME]                             # create one (name and description required); in a terminal it asks for what the flags leave out
jk new reviewer -H claude --provider anthropic -s review --set mcp=context7 --set tools=Bash,Read -d 'Review PRs' -y
jk rm [NAME…] [-H HARNESS] [--provider PROVIDER]   # unlink links; delete real folders only after confirmation
jk measure [PROFILE…] [-H HARNESS | --all-agents] [--provider PROVIDER]   # runs real sessions (not a dry run)
jk skills tdd                             # find skills a profile can name: name, origin, path
jk version                                  # jk's version, and the hash and date of its checkout's last commit

# sessions
JK_PROFILES=examples/profiles jk -H claude -p example --dry-run   # try the sample profile from a checkout: nothing installed, nothing started
jk -p notes-writer                     # pi/openai by default (or your user config)
jk -H claude --provider anthropic -p notes-writer
jk -H pi --provider openai -p notes-writer --dry-run  # print the command, start nothing
jk -H pi --provider openrouter -p code -m openrouter/z-ai/glm-5.3-flash -C ~/src
jk -H pi -p notes-writer -- -p "summarise README.md"  # args after -- go to the agent, last
jk switch -H claude --provider anthropic -p plan-writer
jk send -p script-writer "summarise <url>"   # inside Herdr: hand a task to an idle instance, or start one; returns at once
jk send -p wiki-writer -             # the brief from stdin
jk send -p dev -C ~/workspace/worktrees/repo/branch "<brief>"   # start the agent in the folder the task works in
jk send -p router --new-workspace --title "Side quest" "<brief>"   # a second router, on its own, in a new workspace
jk send -p reader --wait "triage <id>"   # sync: wait for the reply and print it
jk send -p reader --title "Q3 pricing review" "<brief>"   # also name this workspace after the work
jk reply --to w1:p5 "wrote <note>"         # from a worker: report back to the pane that sent the brief
jk close -p script-writer                   # quit its finished instances in this workspace, close their panes (and an emptied workspace)
jk close w4r-p9-dev                         # close only that agent's pane, by its name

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

## Handing work to another profile

`jk send -p PROFILE BRIEF` and `jk reply` run inside Herdr (`HERDR_ENV=1`). jk does all the Herdr work itself, through the `herdr` CLI and as its skill says, so no agent needs the Herdr skill to route.

- **Instances.** A profile's instances are the Herdr agents named `<pane>-<profile>` that run its harness, such as `w4r-p9-dev` in pane `w4R:p9`: Herdr names allow only a-z, 0-9, `-` and `_`, so the pane id is lowercased and its `:` becomes `-` (profile names over 20 characters are shortened with a stable hash). The name is given once, so a pane moved to another workspace keeps the one it had. `jk send` prompts the first idle one in the caller's Herdr workspace, never one in another workspace. When none is idle, it starts another one, with no limit on how many.
- **Layout.** Each instance gets a tab of its own in the caller's workspace (`HERDR_WORKSPACE_ID`), so it stays next to the router that started it. A caller without one puts the profile's first instance in a new workspace labelled with the profile, without moving focus, and later instances in tabs there. An instance starts in its profile's `cwd`, or else in the folder the caller's agent started in, so relative paths in a brief resolve the same. A tab reads `<focus>[ N]`: the `--title` given to `jk send`, else the first line of the brief (trimmed like a workspace title), plus the instance number from the second instance on; never the profile or folder name. Each pane runs `jk -H HARNESS --provider PROVIDER -p PROFILE`, and its agent is named after the instance.
- **`--title`** names the work: a few words, on one line, cut at 40 characters. The caller's workspace is named once, on the session's first send (while no worker is in it yet), and keeps that name; every send's `--title` names its own tab. A router passes 3-5 words on each send.
- **Naming.** Workspace: the first send's `--title` if given (later sends never rename it), else a workspace jk creates is labelled `<profile>`, and an existing one keeps its name. Tab: the `--title` if given, else the first line of the brief, cut at 40 characters, plus ` N` from the second instance of a profile on; never the profile or folder name. Pass `--title` on every send if tabs should carry a proper name rather than the brief's first line.
- **Single-instance profiles.** A profile with `single: true` has at most one instance per workspace. `jk send` always delivers to it, also while it works (the agent queues the prompt, as it does for `jk reply`), and starts one only when the workspace has none; if it waits for an answer, `jk send` types nothing and exits non-zero. `jk -p PROFILE` inside a Herdr pane names the session's agent by the same rule as `jk send` (`<pane>-<profile>`), unless the pane's agent already has a name, so send, reply and close find a session you started by hand. Starting one by hand where the workspace already has one is refused, naming its pane; `--force` overrides. `jk close` without `-p` leaves a single instance alone; `jk close -p PROFILE` closes it.
- **Never prompted** (other profiles): a working, blocked or unknown instance, or an agent of the other kind with the same name.
- **A new session.** `jk send` reuses an idle instance, with its context. For a new session, run `jk close -p PROFILE` and then `jk send -p PROFILE`: close quits the profile's finished instances in the current workspace and closes their panes, never the caller's, and send starts a new one. An instance that is still working is left alone.
- **The folder.** `jk send -C DIR` names the folder the task works in, such as its worktree. A new instance starts there, so its status line shows it, and only an idle instance already in exactly that folder is reused. A profile with its own `cwd` is pinned to it: `-C` is refused and nothing is sent or started. `jk ls -vvv` shows which profiles are pinned. For a `single: true` profile that is already running, in any workspace, `-C` is refused too, naming its workspace and pane: close it first. Nothing is sent or started. Without `-C`, nothing changes.
- **`--new-workspace`** starts a new instance in a workspace of its own, labelled with the `--title` (else the brief's first line), without moving focus. It never reuses an instance, so it can start a second router from a router. The brief gets no reply line, so the new instance reports nothing back, and `--wait` is refused. It works on its own from there: its workers open in its workspace, its first `--title` renames that workspace, and you close the workspace when you are done. `-C` works with it under the same rules, so it is refused for a `single: true` profile that is already running. Nothing in `jk` limits how many are started.
- **Replies.** `jk send` returns once the brief is delivered. The brief file (`~/.cache/jk/briefs/<instance>-<time>.md`) ends with a line telling the worker to report back with `jk reply --to <sender pane> "<report>"`. That writes the report to a file and prompts the sender with `Reply from <instance>: read <file>`. A reply Herdr refuses, because the sender is gone or waiting for an answer, stays in its file, and `jk reply` says where.
- **`--wait`** is for syncing on the work instead. It waits for the reply, prints its last 40 lines, and leaves the reply line out of the brief.
- **Cleaning up.** `jk close [-p PROFILE]` quits every finished (idle or done) instance of the profile, or of every profile, with the agent's own command (`/quit`, `/exit`), then closes its pane. Only the current workspace is touched; `--workspace ID` or `--all-workspaces` widen it explicitly. A profile workspace whose panes are all being closed is closed instead. It leaves alone working or blocked instances, the caller's own pane, other agents, and workspaces that hold anything else. Nothing closes by itself, because a closed instance loses its context. `jk close NAME` closes only the agent with that name (as `herdr agent list` shows it), a single instance too, under the same rules; it exits non-zero and says why when it will not close it.
- **Briefs and starts.** `-` reads the brief or report from stdin. A new instance has `send.start_timeout` seconds (60) to get ready. A Claude Code session that stops at the folder-trust prompt still gets its name, and the send fails until you answer the prompt in its pane. Claude Code asks to trust a profile's session folder (`<profile folder>/.jk/`) on every start, because jk passes it with `--add-dir` and that answer lasts one session, unless a folder above it is trusted. Start `claude` once in the folder that holds your profiles (or any folder above it) and trust it, and that covers them all.

A `router` profile can do only this: read the descriptions `jk ls --verbose` prints, hand each task to the profile that fits, and pass on the replies.

## Costs in the list

`jk measure` stores a `cost` block next to `context` in each `profile.yaml`: the model's list price per 1M tokens (input, output, cache read, cache write) and what a 100-turn session costs (the context written to the prompt cache once and read back every turn, plus 150 tokens said and 150 answered per turn). `jk` only reads it, so listing needs no network. It holds no model name (`model` is already in the profile), so re-run `jk measure` after changing the model.

Prices come from OpenRouter's public model list (`prices.url`; Claude, OpenAI and OpenRouter models, with cache rates), cached for a day in `~/.cache/jk/prices.json`. A model the list lacks gets no `cost`. A Claude subscription pays none of this: it is the API price.
