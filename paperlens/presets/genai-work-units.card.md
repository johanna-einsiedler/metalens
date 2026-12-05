## Introduction

This preset reads what a study of generative AI at work estimates, before any number is read: the tasks the participants performed, the arms of each task with the reference arm first, the outcomes each task is scored on, and one row per estimand. An estimand is one comparison the paper reports a result for: a task, an arm against its reference arm, an outcome, a subgroup and a horizon. Each estimand carries the sentence of the paper that reports it and the tables and figures where its result is printed.

It is one part of the workflow [GenAI at work — Experiments](/workflow?id=genai-work-chain), run on its own.

## How it extracts

Two steps of the workflow, each read once, with the workflow's own prompts:

1. **Exhibits as printed.** Every table and figure is transcribed, with the numbers stated in the text.
2. **Estimands.** The tasks, arms, outcomes and estimands are read from the paper and the transcription.

The document is then put together in code, without a model call: the ids are made canonical (tasks T1, T2, …; the reference arm C), and every quote is checked against the page text. A quote that is not found on the page is not shown as evidence, and its row is marked as uncited.

## Verification

This preset's output has no audit of its own yet: no coder has compared its records with the papers. It differs from the whole workflow, whose records are reviewed, as follows.

The workflow reads each of these steps twice and aligns the two readings; here each step is read once, so a unit one reading misses is not caught by another. The workflow's deterministic checks, its routing and its three review tasks do not run. What the workflow's page says about validation therefore does not carry over to this preset.
