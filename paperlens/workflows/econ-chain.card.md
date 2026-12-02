## Introduction

This workflow extracts (1) all regression tables and their contents from a paper and (2) all claims made in the abstract (or, if the article has no abstract, the introduction). Subsequently, each claim is mapped first to sentences in the introduction that relate to it and then to regression results that support it.

It runs from the PDF alone: add the papers to a project and the reading steps run on each of them. The two sides are kept as two linked datasets over the same papers: every paper enters both, the claims are checked against that paper's own tables, a deterministic step writes on each regression column whether it carries a headline result, and a reviewer looks at both sides of a paper together before anything is released.

## How it reads a paper

Four reading steps, each one or more calls to the model you choose for the run. The model is given the paper's text, page by page, and the instructions of the Robustness at Scale study, unchanged; they are shown on the presets' pages. Each answer is asked for as JSON in a stated shape and checked for its main list before it is accepted.

- **Table inventory.** One call lists every numbered table of the paper, main text and appendices, and says for each whether it reports estimated coefficients. Summary statistics, correlation matrices, cross-tabs and variable definitions are not regression tables; a balance table is one when it reports coefficients with standard errors. In doubt a table counts as one. The same call reads the title, authors, year, journal and DOI the paper prints, so a paper that arrives as a bare PDF is filed under its own name.
- **Regression tables, table by table.** One call per regression table, so a long table never crowds out another. The model also sees the page the table is printed on, and the next one, as images, and transcribes from them: one entry per estimated column (per panel and column when the panels report their own regressions), every printed cell with its row type, the link from each standard error, t-statistic or p-value to its coefficient, the regressor the column is about, and the specification as the paper states it. A table whose answer comes back empty is asked for again, up to three times; one that still fails is named in the paper's inventory note.
- **Stated claims.** One call takes the findings the abstract states or announces and writes each as an atomic, directional claim (one cause, one effect, a sign) with the abstract sentence it rests on; the introduction only refines an abstract sentence, it adds no finding. When the paper prints no abstract, the introduction decides. Every quotation is checked against the paper's text.
- **Claims to regression results.** One call takes the stated claims and the list of extracted regression columns and names, for every claim, the sentences of the introduction that say how the finding was obtained and the columns that test it: the coefficient row, the estimand (which subgroup, which horizon), the role of the estimate (main, supporting, robustness, heterogeneity) and whether the abstract or introduction points to it.

A paper costs three calls plus one per regression table. The answers are kept with the run: a second run over the same paper with the same instructions and model makes no call. Answers made outside Metalens under the same instructions can be uploaded in place of the calls ("Upload papers with results").

## Steps

1. **Table inventory** (model, one call).
2. **Regression tables, table by table** (model, one call per regression table).
3. **Stated claims** (model, one call).
4. **Claims to regression results** (model, one call).
5. **Regression tables** (deterministic, into the `tables` dataset). The answers of steps 1 and 2 as one document per paper: one entry per estimated regression column with every cell as printed, and the paper's table inventory.
6. **Claims and their results** (deterministic, into the `claims` dataset). The answers of steps 3 and 4 as one document per paper: one entry per stated claim with its quotations and the regression results that carry it.
7. **Headline regressions** (deterministic, writes on the tables). A column is a headline result when at least one main estimate of a stated claim links to it. Written on each column — `headline`, `n_main`, the claims it is the main estimate of, whether the text points to it — and on the paper; a main result that names no column of the tables is a finding. Every value lands as an audited correction by the engine; the checks that follow read the tables with it.
8. **Contract checks** (deterministic). Each side re-checked against its declared contract.
9. **Number check** (deterministic). The printed cells of each regression column against each other.
10. **Estimates against the tables** (deterministic). Each cited point estimate against the coefficient cells of the same paper's tables, inside the group.
11. **Joint review**. Every new paper is reviewed on both sides: its regression columns, then its claims with their verdicts against the tables, in one worklist.
12. **Release**, gated on the tables, the claims and the joint review. A release of one dataset releases the other with it.

## Review

The joint review walks the run's new papers one at a time, each on one page. Every regression table is shown whole, its panels stacked as printed, and gets one verdict; the reviewer checks what the validation coders check — the printed cells, each column's target regressor (marked in the table) and its SE type — not the specification fields. Under each table sit the claims that cite it, as cause → effect with their quotes and the results that carry them (the main estimate starred), each with its verdict against the table and a verdict of its own; a claim's fields are corrected there too. The gate opens when every record of every reviewed paper has a verdict; the release form shows what is left.

## Limitations

The reading steps were written for, and verified on, a model that reads the PDF itself in one long session per article (the Robustness at Scale study; its three verification exercises are on the tables preset's page). Inside Metalens the model reads the paper's text layer and sees only the pages of a table as images, and the model is the one you pick for the run. The numbers on the presets' pages are therefore the study's, not this workflow's: no audit of this workflow's own output has been recorded yet, and the joint review is where its errors are caught.

A paper without a text layer (a scan) cannot be read this way. A table whose transcription does not fit one answer is left out and named in the inventory note. A paper with more than forty regression tables has the first forty read.
