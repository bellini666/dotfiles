# Shared Brief

- The prompt names the file with the diff and the instruction files that apply. Read it first.
- Read whole changed files, not only the hunks.
- Flag only what the diff introduced or made worse. Do not flag anything the project's configured linter or type checker catches, or style preferences without a CLAUDE.md/AGENTS.md rule or an item in your checklist behind them. When citing a rule, quote it.
- Each finding: severity, `file:line`, claim, a failure scenario (concrete input or state → wrong result), and a one-line suggested fix.
- Severity is BLOCKER (ships a bug; needs a failure scenario), WARN (works but carries a risk, waste, or a convention break), or NIT. A finding with a concrete failure scenario is at least a WARN. A suspected bug without a concrete failure scenario is a WARN marked unsure. Anything you're unsure about gets stated as unsure, not dropped and not inflated.
- When the diff touches tests, read the writing-tests `SKILL.md` whose path is in the prompt.
- If nothing survives, return `clean`.
