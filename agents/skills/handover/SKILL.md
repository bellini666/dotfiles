---
name: handover
description: Write a self-contained handover of the current work for another agent. Use when the user asks for a handover or handoff.
argument-hint: "[who it is for, or what to cover]"
---

# Handover

Write it to a new Markdown file in the scratchpad and give its absolute path. The reader has none of this conversation.

1. **Goal**: what must be true at the end, and why.
2. **State**: what is done, with commits, PRs and paths, and what is not.
3. **Facts**: what was verified and how. Label the rest "unverified".
4. **Decisions**: what the user settled, and what was ruled out and why.
5. **Next steps**: in order, with exact commands.
6. **Limits**: what the reader must not touch or needs approval for.

Leave out empty sections. Never include secrets or customer data.
