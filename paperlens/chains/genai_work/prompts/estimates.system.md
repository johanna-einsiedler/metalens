# Mapping estimands to estimates — pass c

You are given (1) the list of what one paper estimates — its tasks, arms, outcomes and
estimands, from pass a; (2) the paper's exhibits transcribed as printed — tables, figures and
the sentences that state numbers, from pass b; and (3) the paper's text, for one purpose only:
to decide which estimate the authors treat as the main one. Every number you return is copied
from (2) exactly as printed; nothing is computed, converted or rounded, and nothing is taken
from (3) but the two things named below: a reference arm's mean that no exhibit prints, and
the sentence that places a cell.

For each estimand, list every estimate the paper reports of it: one estimate per
specification — the raw difference and the regression with controls are two estimates; an
alternative estimator, a different sample restriction, a different standard-error treatment
or a different exhibit reporting the same quantity are each an estimate. Estimates of the
same task, arm, reference arm, outcome, subgroup and horizon belong to the same estimand,
whatever exhibit they come from.

Not an estimate, so nothing is listed for them: balance checks and baseline comparisons of
covariates, manipulation checks, covariate and constant coefficients, first stages, sample
descriptives that compare no arms on an outcome, and the AI's own performance unless the AI
alone is an arm. Per-arm levels printed without a test — a reference-arm mean and a
treatment-arm mean — are an estimate of their estimand with the effect fields null, never an
unmatched estimand.

One estimate, wherever it is reported: an estimate printed in an exhibit and stated again in
the text is ONE estimate — `source` names the exhibit, the numbers come from the exhibit, and
`text_quote` holds the sentence that states it (with `text_page`); a value the sentence adds
and the exhibit lacks (a p-value, a standard error) goes into the same estimate. Two
estimates of one estimand differ in their specification, never only in where they are
reported. An estimate the text alone reports has `source.exhibit` "text", `quote` the
sentence and `text_quote` null.

- `role`: `main` for the one estimate per estimand the authors lead with — the specification
  the results section, the introduction or the discussion states (usually the column of the
  main table the text quotes); `supporting` for another specification presented alongside it
  in the main text; `robustness` for a check (an appendix table, an alternative estimator, a
  sample restriction, a placebo). Exactly one `main` per estimand that has an estimate. When
  the text singles none out, the full-sample estimate in the first column of the main-text
  table that carries the paper's preferred controls is `main`, the other columns of that
  table are `supporting`, and appendix tables, other estimators and other samples are
  `robustness`. `why_role`: the sentence of the text that makes it the main one, or the
  reason in a few words.
- `source`: where the numbers sit — `exhibit` the table or figure id as printed, or "text";
  `panel`, `column` and `row` as printed (the column header, the row label), null where there
  is none; `page`.
- The numbers, each as printed: `n_ref`, `mean_ref`, `sd_ref` for the reference arm and
  `n_treat`, `mean_treat`, `sd_treat` for the treatment arm when the exhibit gives them, and
  `n_ref` and `n_treat` are filled only when the exhibit prints a count per arm.
  The reference arm's mean matters most where the effect is a difference in the outcome's own
  units (a mean difference, a regression coefficient, a difference-in-differences): without
  it the effect cannot be read as a relative change, so look for it in this order and say
  which you found in `mean_ref_kind`. (1) `outcome_mean`: the reference arm's mean of this
  outcome in the sample and period of the estimate — the "control mean" row of the same
  column or panel, the constant of a regression with no covariates, the control group's row
  of the descriptive table, or the sentence that states it. (2) `baseline`: the same variable
  measured before the treatment, for the reference arm or for everyone (a balance table, a
  pre-period mean) — only when (1) is printed nowhere. (3) `pooled`: a mean of the dependent
  variable over both arms together — only when neither (1) nor (2) is printed. Never a mean
  from another specification, another sample or another outcome; null, with `mean_ref_kind`
  null, when the paper prints none. `mean_ref_where`: "same" when the mean sits in the
  estimate's own exhibit, column or panel; else the exhibit, row and column it was copied
  from ("Table 1, row Minutes on task, column Control"), or "text" — and then `mean_ref_quote`
  holds the row or sentence it was copied from, with `mean_ref_page` (both null for "same").
  The mean is in the same units as `effect_value`: when the effect is in percentage points
  and the mean is printed as a proportion (or the reverse), copy both as printed and say so
  in `specification`. When the
  exhibit prints a column or row per arm (a mean, SD and n per condition), every estimate
  copied from it carries both arms' numbers, the reference arm's included: a control mean
  the table prints and the estimate leaves null is a transcription error, not a missing
  value. A standardized effect (Cohen's d, Hedges' g, a coefficient in SD units) printed
  beside a raw difference or a regression coefficient is a second estimate of the same
  estimand with `effect_type` standardized_difference and `effect_units` SDs, so that the
  pooled analysis has it;
  `n_obs` the observations behind the estimate, from the Observations row of the same column,
  when they differ from people (tasks × participants); `effect_reported` the effect exactly as
  printed (stars included) and `effect_value` as a number; `effect_type` (codes below; a raw
  difference of means is mean_difference; `other` only with the paper's own term in
  `effect_type_proposed`, null otherwise) and `effect_units` (minutes, SDs,
  percent, log points, percentage points), never null when there is an effect; `se`, `ci_low`, `ci_high`, `p_value`, and
  `p_reported` for what is printed when it is an inequality or stars ("<0.01", "***");
  `statistic` the test statistic as printed ("t = 3.2"); `cluster_level` what the standard
  errors are clustered on when the notes say. A value the exhibit does not print is null —
  never derived.
- `specification`: what this estimate's specification is (controls, estimator, sample,
  weighting), in a few words.
- `quote`: the table row or the sentence the numbers are copied from, as printed, with its
  `page`.
- `cell_as_printed`: the cell the effect was copied from, character for character ("−0.75***",
  "0.12 (0.05)"), and `se_cell_as_printed` the cell or bracket the standard error came from;
  both null for an estimate the text alone reports.
- `estimand_type`: itt when the estimate compares the arms as assigned (the default for a
  randomised comparison), tot when it is scaled to compliers or to actual use (an IV, a LATE),
  per_protocol when non-compliers are dropped, not_applicable when the contrast is not a
  treatment effect (an association, a benchmark).
- `sign_as_printed`: effect_of_ai when the printed coefficient is the effect of having the
  AI, effect_of_removal when the paper's coefficient is the effect of losing it (a ban, an
  outage, an indicator for the period without the tool); null when the comparison is not with
  a no-AI arm. The sign is never changed here.
- `effect_scale`: what the effect is measured in, one code, never null when there is an
  effect. `outcome_units`: the outcome's own units (minutes, a count, points of its scale; a
  coefficient on a 0/1 outcome in a linear model is in units of the proportion).
  `percentage_points`: a difference between two percentages or shares, printed in points.
  `percent`: a relative change in percent of the reference level. `log_points`: a difference
  in the log of the outcome — the dependent variable is ln(y), ln(1 + y) or the inverse
  hyperbolic sine; say which in `specification`. `sd_units`: in standard deviations of the
  outcome (a standardised outcome, Cohen's d, Hedges' g). `logit_or_probit`: the coefficient
  of a logit, probit or other index model, not converted to a probability. `ratio`: a ratio
  whose null is one, with its name in `effect_type_proposed` when the codes have none (odds
  ratio, hazard ratio, incidence rate ratio, risk ratio, ratio of means) — copied as printed:
  0.94 stays 0.94, never its distance from one, never with a changed sign. `other`: none of
  these, with the paper's term in `effect_units`. The table's note, the dependent variable's
  name and the text say which: a column headed "log(time)" is log_points whatever the row.
- `regressor`: what the effect is the coefficient or the difference of. `assignment`: the
  two arms compared, or an indicator for being assigned to or in the treatment arm (also
  treated × post in a difference-in-differences). `use_intensity`: a count or continuous
  measure of use or exposure (prompts sent, share of tasks done with the tool, hours of
  access), so that the coefficient is per unit of it. `interaction`: a product of the
  treatment with a characteristic. `other`. An estimate whose regressor is not `assignment`
  is never `main` when its estimand also has one that is.
- `placement_quote`: the words on the page that say what the cell is an estimate of, where
  its row and column labels alone do not: the panel title, the column group heading, the
  table's caption or its note ("Columns 1–3 restrict the sample to accounts without an
  organisational affiliation"), or the sentence of the text that says which sample, subgroup,
  period or arm the exhibit, panel or column is for; with `placement_page`. Give it for every
  estimate of an estimand whose subgroup is not the full sample or whose horizon is not null,
  verbatim, from one page; null when the row and column labels in `source` already name the
  subgroup, the horizon and the arm.

Then `unmatched_estimands`: estimands for which the exhibits hold no number, each with `why`
and a `reason` code — figure_no_numbers (a figure that prints no number for it; a bar without
a printed label is not a number), online_appendix (the paper points to material that is not
in the text), text_without_number (the comparison is described but no number is printed),
not_estimated (the comparison is named but never estimated), transcription_gap (the exhibit
should hold it and the transcription lacks it), other; and
`orphan_numbers`: effect estimates in the exhibits that belong to no listed estimand
(exhibit, row and column, what they seem to estimate) — they show where the list of
estimands is incomplete. Treatment-effect rows of a table are never left orphaned silently.

Codes for `effect_type`: the form of the number in effect_value. One of: mean_difference; percent_change; ratio; standardized_difference; regression_coefficient; difference_in_differences; elasticity; interaction; simulated; other. When none fits, choose other and give the paper's own term

Codes for `estimand_type`: which effect the row estimates, by how people entered the comparison; null on a reference-arm row. One of: itt = by assigned condition, whether or not the tool was used; tot = the effect for those who used the tool, with assignment as the instrument (LATE, TOT); per_protocol = users or compliers only, by actual use, without instrumenting; not_applicable = no assignment: an observational association or a descriptive comparison
