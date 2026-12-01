## Introduction

An empirical economics article has two sides the Robustness-at-Scale pipeline reads: the regression tables it prints, and the claims its abstract and introduction state with the results that carry them. This workflow runs both over the same papers as one process: the tables dataset and the claims dataset are linked as a group, every new paper enters both, the claims are checked against that paper's own tables, a deterministic step writes on each column whether it carries a headline result, and a reviewer looks at both sides of a paper together before anything is released.

The pipeline also re-estimates every regression from the deposited code. That part stays outside Metalens: it needs the replication package, Stata and a sandboxed agent, and its values are kept in the project's repository. What arrives here is its verdict on each column, uploaded with the tables.

## Steps

1. **Regression tables** (supplied, into the `tables` dataset). The pipeline's table files and the article PDFs are uploaded into the run. Each column carries the pipeline's verdict on its re-estimation (`match`, `partial`, `mismatch`, `sign_flip`, `failed`, `not_attempted`, `not_returned`, `no_cells`) with the counts behind it; a paper the pipeline did not re-estimate carries none.
2. **Claims and their results** (supplied, into the `claims` dataset). The pipeline's claims files, with the same PDFs.
3. **Headline regressions** (deterministic, writes on the tables). A column is a headline result when at least one main estimate of a stated claim links to it. Written on each column — `headline`, `n_main`, the claims it is the main estimate of, whether the text points to it — and on the paper; a main result that names no column of the tables is a finding. Every value lands as an audited correction by the engine; the checks that follow read the tables with it.
4. **Contract checks** (deterministic). Each side re-checked against its declared contract.
5. **Number check** (deterministic). The printed cells of each regression column against each other.
6. **Estimates against the tables** (deterministic). Each cited point estimate against the coefficient cells of the same paper's tables, inside the group.
7. **Joint review**. Every new paper is reviewed on both sides: its regression columns, then its claims with their verdicts against the tables, in one worklist.
8. **Sign flips** (routed, never holds the release). A paper whose re-estimation reproduced a value at the right size with the wrong sign goes to a reviewer, who decides whether the published table or the transcription is wrong, or the re-estimation.
9. **Release**, gated on the tables, the claims and the joint review. A release of one dataset releases the other with it.

## Review

The joint review walks the run's new papers one at a time, each on one page. Every regression table is shown whole, its panels stacked as printed, and gets one verdict; the reviewer checks what the validation coders check — the printed cells, each column's target regressor (marked in the table) and its SE type — not the specification fields. Under each table sit the claims that cite it, as cause → effect with their quotes and the results that carry them (the main estimate starred), each with its verdict against the table and a verdict of its own; a claim's fields are corrected there too. The gate opens when every record of every reviewed paper has a verdict; the release form shows what is left.
