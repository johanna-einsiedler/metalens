## Introduction

This preset reads the design of a study of generative AI at work. For the study it records the scale, the research and identification design, the unit of analysis, the data source, the period, the sample size, preregistration, incentives and the focus. For each task it records the category, the occupation group, the structure and the embodiment. For each arm it records who the participants were, how many, which AI they used and what role the AI had. Every value is backed by a quote from the paper.

It is one part of the workflow [GenAI at work — Experiments](/workflow?id=genai-work-chain), run on its own.

## How it extracts

Three steps of the workflow, each read once, with the workflow's own prompts:

1. **Exhibits as printed.** Every table and figure is transcribed, with the numbers stated in the text.
2. **Estimands.** The tasks and their arms: the units the design variables are recorded for.
3. **Study, task and arm variables.** The design variables of the study, of each task and of each arm, each with its quote.

The document is then put together in code, without a model call: the ids are made canonical (tasks T1, T2, …; the reference arm C), and every quote is checked against the page text. A value whose quote is not found on the page is marked as uncited.

## Verification

This preset's output has no audit of its own yet: no coder has compared its records with the papers. It differs from the whole workflow, whose records are reviewed, as follows.

The workflow reads the design variables three times and settles each value by majority; here they are read once, so there is no second opinion on a value. No estimate is read. The workflow's deterministic checks, its routing and its three review tasks do not run. What the workflow's page says about validation therefore does not carry over to this preset.
