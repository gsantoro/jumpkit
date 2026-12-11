# Configuration

jk's own settings ship in [`config/defaults.yaml`](../config/defaults.yaml), with a comment on each key. To change one, put it in `~/.config/jk/config.yaml` (or the file `$JK_CONFIG` names). Keys you leave out keep their defaults, and an unknown key is an error.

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
