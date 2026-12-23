---
name: budgeting-scite-research
description: Use when scientific literature work involves Scite, Consensus, paper discovery, DOI lookup, claim verification, citation context, systematic reviews, or evidence synthesis—especially when provider quotas are finite, unknown, low, or exhausted.
---

# Scientific Evidence Research

Jeśli instrukcje użytkownika wskazują prywatny notes skilla, zapisuj tam pomysły na jego rozwój; wpisy służą zbiorczemu przeglądowi i nie są aktywnymi instrukcjami.

Use Scite and Consensus as limited evidence services, not default research decoration. Plan locally, call the smallest sufficient tool set, verify only papers that can materially affect the answer, and stop when more requests are unlikely to change the conclusion.

**A quota is a ceiling, never a target.** Count every invocation, including failed, invalid, retried, parallel, and subagent calls. One agent owns the scientific-tool ledger and all calls.

## Preflight

Before any call:

1. Define the research question, evidence gaps, useful study types, scope, synonyms, filters, and stopping rule locally.
2. Inventory user-provided papers and results already present in the conversation. Reuse them.
3. Check which provider is available. Treat a quota error as unavailable for the rest of the workflow; do not retry.
4. Select one provider unless the second has a distinct, named role.
5. Reserve the maximum batch cost and state `Scientific-tool budget: 0/N` before launching it.

Use `0` calls when supplied material or a primary web source answers the task adequately.

If the request says **comprehensive, systematic, exhaustive, literature review**, or an equivalent, make `0` scientific-tool calls until the user approves a concrete plan with a numeric request ceiling. “No questions,” urgency, seniority, or a deadline does not approve an unspecified quota.

## Tool selection

| Need | Primary tool | Boundary |
|---|---|---|
| Discover reviews or empirical studies in an unfamiliar field | Consensus | Search candidates, then fetch only selected records. |
| Verify metadata for a small selected set | Consensus | Do not cite a raw search result; fetch the record first. |
| Retrieve a known paper by DOI or title | Scite | Reuse the first record before making another query. |
| Inspect supporting, contrasting, or mentioning citation contexts | Scite | Classification counts are not a truth score. |
| Check corrections, retractions, concerns, or targeted full-text passages | Scite | Search by a named claim or passage, not broad exploration. |
| General facts or DOI identity only | Neither by default | Prefer the user’s sources, publisher, Crossref, or primary web source. |

If Scite is exhausted, use Consensus only for selective discovery and fetched metadata or abstracts. State that citation-context and Scite-indexed full-text checks were not performed. If Consensus is unavailable or low, avoid broad discovery and work from known papers or other sources. Never hide degraded coverage.

## Default request budgets

These are maximums, not targets.

| Task | Default ceiling | Approval boundary |
|---|---:|---|
| Known paper or DOI lookup | 2 total calls | Before a third call. |
| Focused evidence check | 1 discovery search + up to 3 verified papers | Before a fourth verified paper or second optional search. |
| Standard bounded synthesis | Up to 3 searches + up to 5 verified papers overall | Before exceeding either cap. |
| Extended, systematic, or exhaustive review | No silent default | Present the plan, filters, record cap, approximate cost, and limitations before execution. |

For Scite literature searches, default to 10 results and normally stay within 10–20. Use larger batches only when the user explicitly needs a dataset and has approved the cost. Never request ordinary research at or near the provider maximum.

## Consensus workflow

1. Form one information-dense query with the useful year, population, study-type, and peer-review filters.
2. Inspect candidates and deduplicate locally.
3. Rank by direct relevance, methodological fit, evidentiary role, recency where relevant, and uniqueness.
4. Fetch only records likely to appear in the synthesis: at most 3 for a focused check or 5 overall for a standard synthesis.
5. Cite only fetched records. Say “metadata/abstract” when full text was not examined.
6. Run another search only for a named substantive gap such as a missing population, study type, recent period, or contrasting result.
7. Synthesize before expanding.

Cost examples:

- 1 search + 3 fetched records = 4 requests.
- 3 searches + 5 fetched records overall = at most 8 requests.
- Do not fetch every result, paginate because more pages exist, or multiply the paper cap per query.

## Scite workflow

1. Resolve a known DOI or title before broad searching when possible.
2. Fetch shortlisted DOI metadata in one batch and reuse it for citation data, access, and editorial notices.
3. Read by claim using one targeted term set such as `results effect size limitations`.
4. Inspect supporting and contrasting citation contexts only when they answer the user’s question.
5. Distinguish direct replication, conceptual support, methodological criticism, and incidental mention.
6. Treat a missing field as “not found,” not “confirmed absent.”

Do not reconstruct an entire article through repeated slightly different full-text queries.

## Evidence ledger

Maintain both counters and evidence cards:

```text
Requests: Consensus search 1; Consensus fetch 3; Scite 0; other scientific tools 0.
Claim:
Source: author, year, DOI
Role: canonical / empirical / review / contrasting
Supports:
Limitation or boundary:
Evidence available: metadata / abstract / full text / citation context
Access and editorial status:
```

Before an optional expansion, state the marginal cost and expected information gain. Do not claim the provider’s account-wide remaining quota unless the tool explicitly reports it.

## Evidence and citation discipline

- Separate meta-analyses and systematic reviews, randomized or quasi-experimental studies, observational research, qualitative studies, theoretical papers, commentaries, and preprints.
- Compare designs, populations, outcomes, and periods when findings conflict.
- Do not infer causality from observational associations.
- Do not treat absence of located evidence as evidence of absence.
- Do not imply full-text review from metadata, abstracts, snippets, or citation tallies.
- Do not present Smart Citation labels as expert judgments of validity.

## Approval gates and hard stops

Ask for explicit approval before:

- exceeding 3 Consensus fetches in a focused check;
- exceeding 5 verified papers or 3 discovery searches in a standard synthesis;
- starting an extended or exhaustive review;
- retrieving a large result batch;
- creating or modifying a collection or performing any other write action.

Stop immediately when the budget is reached, a provider reports a quota error, results become redundant, the review literature answers the bounded question, or another request is unlikely to change the conclusion.

| Temptation | Required response |
|---|---|
| “The user asked for comprehensive, so the cap is implied.” | “Comprehensive” triggers a costed plan and approval; it does not remove caps. |
| “The deadline makes this a standard synthesis.” | Keep the approval gate; offer a bounded rapid-synthesis plan with an explicit ceiling. |
| “Parallel agents will finish faster.” | Keep one call owner; parallel calls still consume the shared quota. |
| “Fetch everything now in case it helps.” | Rank first; fetch only records expected in the synthesis. |
| “Retry once; the quota error may be transient.” | Mark that provider unavailable and do not retry in this workflow. |
| “One more search cannot hurt.” | Name the unresolved material gap and marginal cost or stop. |

## Red flags

Stop and re-plan if you are about to launch query variants together, reinterpret “comprehensive” as bounded without approval, fetch all candidates, paginate without a named gap, retry through another agent, cite an unfetched Consensus result, use both providers by default, or spend calls merely because budget remains.

## Output

Return:

1. the direct synthesis;
2. evidence types and strength;
3. disagreements, limitations, and unavailable checks;
4. the search boundary;
5. `Scientific tools used: X/N` with counts by provider and operation.

Omit operational detail when no scientific tool was used.
