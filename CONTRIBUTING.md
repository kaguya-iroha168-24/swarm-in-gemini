# Contributing to swarm-in-gemini

Thank you for helping grow `swarm-in-gemini`. Whether you are fixing a bug, adding a new swarm preset, improving the coordinator playbook, or building new workspace backends, your contributions are welcome.

## Design Principles

1. **Zero external runtime dependencies**: `swarm.py` must run on Python 3.9+ using only the Python standard library so anyone can upload `swarm-in-gemini.zip` into Gemini Skills and run it immediately on Linux, macOS, or Windows.
2. **State is transparent and locked on disk**: Everything lives under `.swarm/<run-id>/` as plain JSON, Markdown, and SHA-256 hash-chained `audit.jsonl`, guarded by cross-OS `state_lock()`.
3. **Backward-compatible state upgrades**: Any new fields added to `swarm.json` must be defaulted cleanly inside `ensure_state_defaults()`.
4. **Tests before merge**: Every new CLI command, flag, gate, or edge case must be covered in `tests/test_swarm.py`.

## Development Setup

```bash
git clone https://github.com/kaguya-iroha168-24/swarm-in-gemini.git
cd swarm-in-gemini
python tests/test_swarm.py
```

## Key Extension Points

- **New CLI subcommands**: Add a `cmd_<name>` function (wrapped in `state_lock(run_dir)` if mutating state and emitting `append_audit(...)`), register its parser in `build_parser()`, and wire it into `dispatch` in `main()` inside `swarm.py`.
- **Reasoning protocols**: Edit `REASONING_PROTOCOLS` and `VALID_REASONING` in `swarm.py`, and document the behavior in `SKILL.md`.
- **Worker prompt template**: Update the fenced block inside `<!-- template:worker --> ... <!-- /template:worker -->` in `SKILL.md` and pass any new template keys from `cmd_prompts()` in `swarm.py`.
- **Community roster presets**: Add new JSON specs under `examples/` that work out of the box with `python swarm.py batch-add --file examples/<your-preset>.json`.

## Rebuilding the Gemini Skill Bundle

Whenever you edit `SKILL.md`, `swarm.py`, `monitor.md`, or `README.txt`, rebuild `swarm-in-gemini.zip` and verify tests pass before opening your pull request:

```bash
python tests/test_swarm.py
python scripts/build_skill.py
```

## Opening a Pull Request

1. Fork the repository and create a descriptive branch (`feat/jj-workspaces`, `fix/windows-path`, `examples/security-audit`).
2. Keep commits focused and clear.
3. Run `python tests/test_swarm.py` and confirm all tests pass.
4. Open a pull request against `main` describing what changed and why.
