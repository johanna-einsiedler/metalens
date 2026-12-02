## Introduction

This is the upload route of *Economics articles: tables and claims*: the regression tables and the claims of each paper are transcribed outside Metalens and uploaded into a run with the PDF. The workflow that reads the papers itself, from the PDF alone, is [econ-chain](/workflow?id=econ-chain); everything after the two extractions is the same in both.

The two sides are kept as two linked datasets over the same papers: every new paper enters both, the claims are checked against that paper's own tables, a deterministic step writes on each regression column whether it carries a headline result, and a reviewer looks at both sides of a paper together before anything is released.

Both extractions are run by the project's pipeline; their results are uploaded into a run together with the article PDFs.

## Steps

1. **Regression tables** (supplied, into the `tables` dataset). One entry per estimated regression column with every cell as printed. The pipeline's table files and the article PDFs are uploaded into the run.
2. **Claims and their results** (supplied, into the `claims` dataset). The pipeline's claims files, with the same PDFs.
3. **Headline regressions** (deterministic, writes on the tables). A column is a headline result when at least one main estimate of a stated claim links to it. Written on each column — `headline`, `n_main`, the claims it is the main estimate of, whether the text points to it — and on the paper; a main result that names no column of the tables is a finding. Every value lands as an audited correction by the engine; the checks that follow read the tables with it.
4. **Contract checks** (deterministic). Each side re-checked against its declared contract.
5. **Number check** (deterministic). The printed cells of each regression column against each other.
6. **Estimates against the tables** (deterministic). Each cited point estimate against the coefficient cells of the same paper's tables, inside the group.
7. **Joint review**. Every new paper is reviewed on both sides: its regression columns, then its claims with their verdicts against the tables, in one worklist.
8. **Release**, gated on the tables, the claims and the joint review. A release of one dataset releases the other with it.

## Review

The joint review walks the run's new papers one at a time, each on one page. Every regression table is shown whole, its panels stacked as printed, and gets one verdict; the reviewer checks what the validation coders check — the printed cells, each column's target regressor (marked in the table) and its SE type — not the specification fields. Under each table sit the claims that cite it, as cause → effect with their quotes and the results that carry them (the main estimate starred), each with its verdict against the table and a verdict of its own; a claim's fields are corrected there too. The gate opens when every record of every reviewed paper has a verdict; the release form shows what is left.
