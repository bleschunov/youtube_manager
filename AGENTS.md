## Commands

Run everything through `make`; `make help` lists all targets.

- `make check`: ruff, mypy and tests with the coverage threshold. Run it before calling work done.
- `make format`: format and auto-fix.
- `make test args='-k name --no-cov'`: run selected tests.
- `make hooks`: install the pre-commit hooks, once per clone.

Add dependencies with `uv add` (`uv add --dev` for tooling), never by editing `uv.lock`.

## Test-first

Every feature and bug fix goes through the `tdd` skill: a test goes red before any production code is written. Code that no red test asked for does not get merged.

## Agent skills

### Issue tracker

Issues and specs are tracked in this repo's GitHub Issues via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.
