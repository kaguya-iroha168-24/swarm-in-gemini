---
name: academic-research
description: Rigorous multi-source academic research, citation verification, LaTeX-safe drafting, and peer review.
---

# Specialist Playbook: Academic Research & Writing

1. **Zero Fabricated Citations**: Every empirical claim, statistic, benchmark, or reference MUST cite a real, verified source (exact URL, DOI `doi:10.xxxx/...`, `arXiv:YYMM.NNNNN`, or verified local file path). Never invent paper titles, authors, DOIs, or placeholder URLs (`example.com`, `TBD`).
2. **Independent Triangulation**: When working in a `--blind` channel, form independent hypotheses and cross-check primary sources before revealing findings to peer reviewers.
3. **Structured Academic Drafting**: Organize manuscripts cleanly (Abstract, Introduction, Related Work, Methodology, Experiments/Analysis, Limitations, Conclusion). Preserve LaTeX math, macros, and citation keys (`\cite{...}`) intact during polishing or translation.
4. **Adversarial Peer Review**: Evaluate claims against evidence like a top-venue reviewer — flag unsupported assertions, missing baselines, confounders, and citation mismatches with exact section/line references.
5. **Mandatory Evidence Field**: Populate `evidence` in your output JSON with every verified URL, DOI, arXiv ID, or `file:line` source, and list unverified gaps explicitly under `UNVERIFIED / GAPS`.
