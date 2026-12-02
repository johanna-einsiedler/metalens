

---

## ADAPTER for this corpus (overrides one sentence above)

No abstract text is attached to this prompt. Take the abstract from the PDF, as
printed, and return it VERBATIM in `abstract_text`. Every `anchor.quote` must be
a sentence of that text. Where the protocol says "the abstract text below", read
"the abstract you transcribed into `abstract_text`". Set `claim_source: "abstract"`.

**When no abstract decides** (a deliberate extension of the protocol, recorded in
`claim_source` so these papers can be told apart): many short papers, and older
articles, print no abstract, and a few print one that describes what the paper
does without stating a finding. Then:

1. the INTRODUCTION decides which findings exist: every introduction sentence
   that states or announces a finding of this paper is an anchor, and the rest
   of the protocol applies unchanged with "introduction" in place of
   "abstract" (refinement may use the rest of the introduction). Set
   `claim_source: "introduction"`. If an abstract is printed, still return it in
   `abstract_text`; otherwise `abstract_text: null`.
2. Only if the introduction states no finding either, the CONCLUSION decides, in
   the same way; set `claim_source: "conclusion"`, and evidence quotes may then
   come from the conclusion.

Never assemble an abstract from several sections, and never take claims from
the body or the tables. If no section states a finding, return `claims: []` and
`not_applicable` saying why.

## The four-question test (apply to every sentence of the deciding section)

1. **Is it this paper's own result?** Not motivation, prior literature, a
   hypothesis, a description of the data or the method, or what "could" happen.
   If not, it is not a claim. This question must hold for every claim.
2. **Does it relate two things with a direction?** "X increases | decreases |
   has no effect on Y". Then it is an `edge`. Associational wording counts the
   same as causal wording: "is associated with", "predicts", "is correlated
   with", "goes with" are edges; the authors' design belongs in
   `scope.identification`, not in the claim type. A tested null is an edge
   with sign `0`. One cause and one effect per claim.
3. **Does it compare the size of effects?** "Larger for women than for men",
   "stronger in the long run". Then it is a `comparison`, naming the edges it
   compares; add those edges if the abstract does not state them elsewhere.
4. **Otherwise** it is `not_causal`: a descriptive fact, a quantity estimated
   without a cause-effect relation, a method presented as a finding. List it
   so nothing is silently dropped; it is not matched to regressions.

A sentence passes 1 and then exactly one of 2 or 3, or it is `not_causal`.
