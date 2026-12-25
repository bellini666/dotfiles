---
name: diagrams
description: Use when the user asks to "draw", "diagram", "flowchart" or "sketch the architecture", wants a sequence, state or text diagram, asks how components connect or how a request, job or data moves through a system, or asks to fix or extend an existing text diagram. Also use when adding a diagram to a PR, MR, issue or Markdown file. Picks Mermaid where GitHub or GitLab renders it, and turbopuffer-style Unicode box diagrams everywhere else. Default for any diagram unless the user names another format (PlantUML, Graphviz, a chart, an image, a page).
---

# Diagrams

A diagram answers one question. Past about 8 boxes, drop detail or split it
into an overview and one diagram per part. If the request is vague, pick a
structure and state the assumption in one line.

Before delivering, reread the diagram: every arrow joins the right boxes in
the right direction, and every branch has a label.

## Pick the format by where the diagram will be read

A format the user names wins. When editing an existing diagram, keep its
format.

| Destination                                                              | Format  |
| ------------------------------------------------------------------------ | ------- |
| PR, MR, issue, comment, wiki or Markdown file read on GitHub or GitLab   | Mermaid |
| Terminal reply, code comment, docstring, commit message, plain text file | Unicode |
| README also published as a package description on PyPI                   | Unicode |
| Anywhere else, or unknown                                                | Unicode |

A diagram shown in the terminal for the user to look at is Unicode, even
when it is about a PR. A PR or MR body drafted in the terminal is Mermaid,
because it will be read on GitHub or GitLab.

## Mermaid

Write a fenced `mermaid` block directly. GitHub and GitLab may run different
Mermaid versions, so avoid `-beta` types.

- `flowchart`: quote node and edge labels that contain punctuation, as in
  `a["worker (new)"] -->|"retry (new)"| b`.
- `stateDiagram-v2`: name a state that contains punctuation with
  `state "worker (new)" as w`.
- Sequence messages and state transitions: leave the text unquoted, because
  the quotes would show, and avoid `;` and `#`.

## Unicode

Read `references/unicode.md` before drawing or editing one. It has the
workflow, the alignment checker and the visual language.
