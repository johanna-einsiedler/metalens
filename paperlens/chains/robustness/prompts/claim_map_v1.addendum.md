

---

## ADDENDUM for this corpus (where it differs from the text above, this wins)

### The results in B are extracted regression columns

Each entry in B is one regression column with its id, table, panel, column,
outcome, model and sample, followed by its coefficient rows as printed:
`[row] "label" = value`. In every match:

- `regression_id`: the id of the column, exactly as listed (this replaces
  `claim_id` in the text above);
- `target_row`: the `[row]` number of the ONE coefficient in that column that
  carries the claim. A match is to a column AND a specific coefficient in it,
  never to a column alone. If the same column carries the claim through two
  coefficients, give two matches.

### Estimands: exactly one `main` per estimand

List the ESTIMANDS: the distinct quantities the paper reports for this
cause-effect pair. Two estimates are the same estimand when a meta-analyst
would average them, and different estimands when averaging them would be
wrong. What makes a different estimand:

- a different **subgroup** of the population (men / women, a birth cohort, an
  industry);
- a different **horizon** (years 0-1 vs years 6-10, short vs long run);
- a different **definition of the treatment** (continuous exposure vs a
  discrete indicator, one reform vs another).

What does NOT make a different estimand: another set of controls, other fixed
effects, a robustness sample, a different estimator for the same quantity.
Those are the same estimand measured again.

Give every estimand a short key in `estimand`: `<claim id>/<subgroup>/<horizon>`,
e.g. `S1/men/years-0-1`, `S3/all/5y`, `S2/all/discrete-exposure`. Use `all`
where the dimension does not apply. The key is identical on every estimate of
that quantity. Also fill `subgroup` and `horizon` (null where they do not apply).

For each estimand, exactly one row is the estimate the authors would point to:
`role: main`. Every further printed estimate of the SAME estimand is
`supporting` (another specification they rely on), `robustness` (a check) or
`heterogeneity` (a split reported only as a check). **Two `main` rows with the
same `estimand` is an error**: either the key is too coarse, or you have not
chosen the preferred estimate. This replaces "at most two `main` per claim".

For a `comparison` claim, match the results on BOTH sides (`role: main`, one
per side, each with its own `subgroup` and `estimand`) and say in `why` which
side each is.

### Link EVERY regression that tests the claim

Whether the introduction mentions a result is NOT a condition for linking it.
Every extracted regression whose target regressor measures the cause, whose
outcome measures the effect and whose sample falls inside the scope is linked,
with its role. The introduction and the abstract matter for the next point.

### Which linked results the paper POINTS TO

For every `main` row, say whether the abstract or the introduction singles that
estimate out, in `pointed_to`:

- `number`: the abstract or introduction states this estimate's magnitude, as
  printed or transformed (a percent, an elasticity, a difference of two
  coefficients). Quote the sentence in `pointer_quote`, verbatim.
- `reference`: the abstract or introduction refers to this result without a
  number: it names the table, the column, the subgroup or the horizon this
  estimate belongs to ("Table 3 shows", "the effect for women"). Quote it.
- `none`: the text does not single this estimate out. `pointer_quote: null`.

Also set `preferred_wording: true` when the BODY of the paper calls this
specification preferred, baseline, main or benchmark (quote nothing; one
sentence in `why` suffices). Otherwise `false`.

A pointer is evidence, not a filter: a `main` the text does not point to stays
linked as `main`. For `supporting`, `robustness` and `heterogeneity` rows set
`pointed_to: "none"` and `preferred_wording: false`.

### When the stated number is COMPUTED from several printed estimates

A stated magnitude is sometimes not one coefficient but a combination: a sum
of a main effect and an interaction, a ratio to a mean, a difference between
two columns. Then the `main` row is the coefficient the claim's cause enters
through, and `derivation` spells out the arithmetic from printed values to the
stated number, naming each row used: "Incentive 6.17 + Match × incentive
−4.16 = 2.01 letters, 13% of the matched mean 15.3". A derivation uses only
numbers a reader can find in the cited table or text. Leave `derivation` null
when the stated number is the printed coefficient itself (possibly rescaled).

### Columns without coefficient rows

Some extracted columns print no row typed as a coefficient: a table of effects
per dollar, of marginal effects, of elasticities. Their rows are listed as
`[row] "label" = value` all the same. Name the row that holds the estimate in
`target_row` exactly as for a coefficient; the harness records that the row is
not a coefficient row.
