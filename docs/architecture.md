# Architecture

How jk is built. What a session receives from each agent is in [Claude Code](harnesses/claude.md) and [pi](harnesses/pi.md).

Each agent is a package in `src/jk/adapters/<name>/`, holding everything that knows its files, flags and output, one module per topic (Claude Code: `mcp`, `settings`, `skills`, `plugins`, `session`, `measure`; pi: `packages`, `measure`). An adapter declares:
- the keys its profiles accept (`schema`), which it maps to the agent's own flags;
- where its agent keeps skills;
- how a session reports its context size.

The shared code knows shared keys including `description`, `cwd`, `skills`, `variables` and `context`. Adding a harness means one adapter package, one line in `ADAPTERS`, and a `profiles/<harness>/<provider>/` tree.
