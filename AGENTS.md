# AGENTS.md

Guidance for AI coding agents working in this repository.

## Language

- All code comments must be written in English.
- All git commit messages must be written in English.

## Git workflow

- Commits are allowed without prior approval.
- Pushing requires explicit approval from the user — never push on your own.

## Conventions

- Linting/formatting: `ruff check .` and `ruff format .` (configured in `pyproject.toml`).
- Tests are standalone scripts under `tests/`; run the full suite with `python tests/run_all.py`.