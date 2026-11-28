---
name: skb-ontology
description: |
  Create, edit, query, validate, and reason over SKB ontology graphs whose only
  canonical domain representation is RDF/OWL Turtle. Use for class, property,
  individual, taxonomy, provenance, SHACL, naming, duplicate, and link-integrity work.
metadata:
  version: "1.7.1"
---

# SKB Ontology

SKB ontology data is TTL-only. TBox, RBox, ABox, registry membership, status, and
provenance live in the asserted Turtle graph. Markdown, JSON, and inferred Turtle are
derived projections and must never become competing sources of truth.

Read [references/core.md](references/core.md) before changing a graph or running a
migration. It defines the canonical layout, vocabulary, naming contract, and gates.

## Active workflow

1. Locate `ontology/semantic/<domain>/*.ttl`.
2. Edit Turtle directly or use `skb-ontology add` for a managed term/assertion.
3. Run `skb-ontology validate --target REPO [--domain DOMAIN]`.
4. Run `skb-graph-reasoning reason --target REPO --domain DOMAIN --apply` (separate skill, OWL 2 RL)
   only when an inferred projection is needed.

Gate order is fixed: Turtle parse → registry/link completeness → naming and duplicate
checks → SHACL → reasoning. Never reason over a graph that failed an earlier gate.

## Commands

```bash
skb-ontology add --target REPO --domain DOMAIN --kind class \
  --iri https://example.org/kb#Concept --label "개념" \
  --evidence https://example.org/source/1 --apply

skb-ontology add --target REPO --domain DOMAIN --kind object-property \
  --iri https://example.org/kb#relatedTo --label "관련됨" \
  --domain-class https://example.org/kb#Concept \
  --range https://example.org/kb#Concept \
  --evidence https://example.org/source/1 --apply

skb-ontology add --target REPO --domain DOMAIN --kind triple \
  --source https://example.org/kb#left \
  --predicate https://example.org/kb#relatedTo \
  --object https://example.org/kb#right \
  --evidence https://example.org/source/1 --apply

skb-ontology add --target REPO --domain prompt-token --kind concept \
  --iri https://example.org/prompt#emotional --label "감성적" \
  --evidence https://example.org/source/1 --apply

skb-ontology add --target REPO --domain prompt-token --kind triple \
  --source https://example.org/prompt#emotional \
  --predicate http://www.w3.org/2004/02/skos/core#related \
  --object https://example.org/prompt#hanjiCraft \
  --evidence https://example.org/source/1 --apply

skb-ontology list --target REPO [--domain DOMAIN] [--kind class] [--json]
skb-ontology validate --target REPO [--domain DOMAIN]
skb-ontology orphans --target REPO [--domain DOMAIN] [--json]    # accepted/stable terms in no semantic relation
skb-ontology stats --target REPO [--domain DOMAIN] [--json]      # counts, status, evidence coverage, relation density
# reasoning moved: skb-graph-reasoning {reason|check|stats|status|query}  (`skb-ontology reason|materialize` delegate to it)
```

`compile`, `abox-compile`, JSONL `project`, YAML `rbox/axiom`, and inferred JSONL are
retired from the active contract; those legacy scripts have been deleted from
`scripts/`. Legacy conversion is instead an explicit, separately reviewed migration via:

```bash
skb-ontology migrate-legacy --definition DEFINITION.yaml [--abox ABOX.yaml] \
  --target REPO --domain DOMAIN --evidence https://example.org/source/1 [--apply]
```

Dry-run by default (no `--apply`, no writes); every migrated term requires `--evidence`;
the candidate graph must pass the real validator gate before anything is written. It is
not part of normal ontology authoring.

## Boundaries

- Evidence collection belongs to `skb-evidence`; this skill only records evidence IRIs.
- Human-readable explanation belongs to `skb-explain` and is projected from Turtle.
- Large-impact OWL axioms require the repository's HITL policy even though they are
  authored directly in Turtle.

## Change log (local)

- `ttl_common.shapes_files` also reads the `*.shapes.ttl` files that sit directly under the semantic root (KB-wide conventions)
  when a domain run is requested. Before, only shapes inside the domain directory were read, so KB-wide conventions
  never applied to a domain run. `tests/test_shapes_files_root.py`. A whole-KB run is unchanged (`rglob` already includes the root).
- SKOS concept profile in `ttl_validate`: concepts may carry provenance through a derived record (`dcterms:provenance` ->
  `prov:wasDerivedFrom`), need a literal `skos:prefLabel` with at most one per language ([C8]), no preferred/alternative label
  overlap ([C9]), and migrated concepts (identifier `concept:...`) need a `skos:scopeNote` ([C10]), a declared
  `skos:ConceptScheme` ([C11]) and an identifier equal to the IRI local name ([C12]). Concepts use domain-entity hyphen names
  ([N4]) instead of lowerCamelCase ([N3] now applies to individuals only), duplicate-label checks ([D1]) ignore concepts that
  share a label with another concept, reified assertions accept `prov:wasDerivedFrom` ([P1]), and a cyclic `skos:broader`
  hierarchy is reported ([H1]).
  A `skos:ConceptScheme` is a registry term: it must be listed in `skb:declaresTerm` ([C1]) and carries one `rdfs:label`,
  one `dcterms:identifier`, an IRI `prov:hadPrimarySource` and one `skb:status` like other terms ([C3]–[C7]). To add the
  declaration to existing TTL, run `scripts/declare_concept_schemes.py PATH... --domains` (check only) and then with `--apply`; a directory is one
  domain (`--domains`: each subdirectory of PATH, e.g. `ontology/semantic`), because validation merges its files, so a scheme
  is declared once per domain. It appends a block with full IRIs and does not reformat the file. Concepts of a KB that is not migrated may use class-style
  (UpperCamelCase) names without failing [N4].
- `references/domains/source-agents/`: vocabulary, ontology, SHACL shapes and SPARQL queries for source observation
  (mentions, accounts, document types, publisher credibility and document diligence as separate trust factors).

