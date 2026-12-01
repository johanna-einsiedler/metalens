## Introduction

The MASEMiner indirect-information preset, run as a process: every new paper is extracted by the model on the worker, the declared contract is re-checked on the stored values, and every new entry is reviewed before a release. It is the companion of [MASEMiner direct information](/workflow?id=masem): that one collects the effect sizes a paper reports, this one the measurement model — item-level factor loadings and the correlations between the factors — from which a correlation matrix among subscales can be reconstructed.

## Steps

1. **Indirect information** (live). One model call per paper with the `masem-indirect` preset: for each sample with a loading table of its own, one factor solution with its loadings as printed, the correlations between the retained factors, and the sample and analysis details.
2. **Contract check** (deterministic). The declared contract re-checked on the stored values.
3. **Release**, gated on the review of every new entry.

The preset is written for any scale. As bundled, the step names none ("the target instrument"); a project on one scale runs a copy of this workflow whose extraction step carries the scale in its `params` — `scale_name`, `n_items` and `item_texts`, the item wording in order — so the model aligns loadings by wording when a paper renumbers or paraphrases the items.

## Review

Every entry of a new paper is reviewed before the release.
