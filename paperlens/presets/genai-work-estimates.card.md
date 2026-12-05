## Introduction

This preset reads the estimates of a study of generative AI at work. For every task the participants performed it records the arms, the outcomes and the result rows: one row per estimate with the effect as the paper prints it, its standard error, confidence interval and p-value, the sample sizes, means and standard deviations, the table or figure the numbers come from and the sentence that states the result. Where the paper prints the reference arm's statistics, they have a row of their own.

It is one part of the workflow [GenAI at work — Experiments](/workflow?id=genai-work-chain), run on its own.

## How it extracts

Three steps of the workflow, each read once, with the workflow's own prompts:

1. **Exhibits as printed.** Every table and figure is transcribed, with the numbers stated in the text.
2. **Estimands.** The tasks, arms, outcomes and estimands: what the paper reports a result for.
3. **Estimates.** Every estimate of every estimand, read from the transcribed exhibits. A long list is asked in parts.

The document is then put together in code, without a model call: the derived cells (the finding type from the kind of measure, the contrast from the reference arm), the canonical ids, one reference row and one contrast row per estimate. Every number is checked against the quote it cites and every quote against the page text.

## Verification

This preset's output has no audit of its own yet: no coder has compared its records with the papers. It differs from the whole workflow, whose records are reviewed, as follows.

The workflow reads each of these steps twice and compares the readings estimate by estimate; here each step is read once, so a number one reading gets wrong is not caught by another. The study's design variables are not read. The workflow's deterministic checks on the record, its routing and its three review tasks do not run. What the workflow's page says about validation therefore does not carry over to this preset.
