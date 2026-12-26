---
name: planning
description: Plan a task before writing any code, looking for the least code that fully solves it by reusing the codebase, the framework and the installed dependencies. Use only when the user asks for it by name.
disable-model-invocation: true
argument-hint: "[task, ticket or issue]"
---

# Planning

Find the simplest change that fully solves the task, and hand over a plan the user can approve. Edit nothing until they do.

Simplest means the least code left to read and maintain afterwards, whatever the effort. Fixing a shared function and its six callers is simpler than adding a special case next to it.

The task is what the arguments point to, otherwise the one discussed in this session. Read a ticket or issue together with its comments. If there is no task, ask for it and stop.

## Steps

### 1. Understand the task

1. State what must be true when the task is done.
2. Read the code it touches, from the entry point to where the data ends up.
3. List every place the change must reach: callers, consumers, tests, config, migrations, and docs that describe the behavior. A plan that misses one is incomplete, however small it is.
4. For a bug, find the root cause before planning the fix. Read-only commands and throwaway scripts in the scratchpad are fine for that. If it still can't be proven, skip to step 5 with a plan for proving it.

### 2. Find what already exists

Search before designing. Once there is a design, the search tends to only confirm it.

- **The closest feature**: find where the repo already does something similar and read it end to end. It is the template for layers, naming, error handling and tests. When the repo has two ways of doing it, follow the one its newer code uses.
- **Helpers**: search by behavior and by several names. Include the shared modules, and the base classes and mixins of the code being changed.
- **Framework and standard library**: look for the built-in feature that covers the need, such as a database constraint, a field option, a hook or a decorator.
- **Installed dependencies**: read the manifest for what the project declares and the lockfile for the versions, then the docs or source of that version. A package that is only in the lockfile counts as a new dependency.

Open everything you plan to reuse. Confirm that it exists in this version and handles the cases this task has.

### 3. Design

For each part of the goal, take the first option that fully works:

1. Nothing: the goal doesn't need it, or the current behavior already covers it.
2. Code the repo already has, used the way the surrounding code uses it.
3. The framework, the standard library or the platform.
4. An installed dependency.
5. The minimum new code, placed where the closest feature has its own.

- Extend a helper when the new case fits what it already does. If it would need a flag or a branch only for this caller, move the shared part where both can call it and write only the difference. Write fully separate code when they share little.
- Follow the repo's architecture even when a pattern from outside would be shorter.
- Propose a new dependency only for something hard to get right, such as parsing, crypto or a protocol, and as a question to the user.
- Never cut validation at trust boundaries, protection against data loss, security, accessibility, or anything the user asked for.

Then check the draft both ways:

- **Too much**: take each item out in turn. If the goal is still met, leave it out.
- **Too little**: walk through the result as if it were built, covering every place from step 1, the other callers and consumers of anything the design changes, the edge cases this code really gets, existing data, and a failure halfway. Add only what a failing case needs.

### 4. Settle open questions

Ask only what the code, its history and the ticket can't answer. When an answer would change the approach, ask before writing the plan, with all questions in one round and the recommended option first. For anything smaller, choose, and state the assumption in the plan.

When the request prescribes a solution and a simpler one reaches the same goal, that is a question too.

### 5. Write the plan

In plan mode, write it to the plan-mode file and submit it for approval. Otherwise give it in the reply and wait for the user's go.

Present one approach. Match the length to the change: a small fix needs a few lines and no headings, but still gives the root cause for a bug, the tests, and the invariants for stateful logic. For a larger one, use these sections and leave out the empty ones:

1. **Goal**: what will be true when it is done. For a bug, also the root cause, with `file:line`.
2. **Approach**: the design in a few sentences, and the existing feature it follows.
3. **Changes**: in the order to make them. Each names the file, what changes, and the existing code or library function it uses, with `file:line`. One that adds a function, class, module, setting, table or dependency also says what you searched for and why nothing found covers it.
4. **Invariants and failure cases**: for stateful logic.
5. **Tests**: the behaviors to cover, and the existing test file and fixtures each one builds on.
6. **Left out**: what the user might expect to see and why it isn't needed, one line each.
7. **Assumptions**: what you chose without asking.
