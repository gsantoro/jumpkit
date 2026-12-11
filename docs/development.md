# Development

```sh
mise run setup                 # uv sync + git hooks (ruff and task docs on commit, pytest on push)
mise run install               # jk on PATH, linked to this checkout
mise run jk:install            # jk install: profile links, skill link, completion
mise run doctor                # jk on PATH is this checkout, then jk doctor
mise run run -- -p NAME --dry-run   # jk from this checkout
```

Every task is a file in `mise-tasks/`: bash when it is short, Python when it is longer. Each one documents itself in its `#MISE`/`#USAGE` header. `mise run docs` renders those headers into [`docs/tasks/`](tasks/README.md), and the commit hook fails when a page is out of date. The tests (`mise run test`) run every command through `cli.main` against a fake home under `tmp_path`, so nothing on the machine is read or written. Agents and Herdr are stubbed, except for `switch`, which runs real child processes.
