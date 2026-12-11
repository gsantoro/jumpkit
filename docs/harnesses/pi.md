# pi

What is specific to the `pi` harness (`jk -H pi`). Everything the harnesses share is in [Profiles](../profiles.md).

## Profile keys

Besides the shared keys, a pi profile accepts:

| Its keys | Mapped to |
|---|---|
| `model`, `effort`, `tools` | `--model`, `--thinking`, `--tools` (`[]` = `--no-tools`) |

pi has no `mcp`, `connectors`, `agents` or `settings` keys: it runs with `--no-mcp`.

## Models

A pi model must be in `allowed_models.pi.<provider>` and also exist under that exact provider in the installed `pi --list-models` catalog. [Configuration](../configuration.md) has the details.

## What a session gets

`pi --no-skills --skill <path>… --no-context-files --no-mcp [--append-system-prompt <AGENTS.md>] [--model …] [--thinking …] [--tools …]`

## Measuring

`jk measure` has to run one minimal turn in pi, which costs about $0.0001.
