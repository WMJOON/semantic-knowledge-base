"""declare_concept_schemes: 선언 없는 개념 체계에 skb:declaresTerm 선언을 덧붙이는 이행 도구."""
import sys
from pathlib import Path

from rdflib import Graph

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import declare_concept_schemes as tool  # noqa: E402
from ttl_validate import audit  # noqa: E402

HEAD = """@prefix dcterms: <http://purl.org/dc/terms/> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix prov: <http://www.w3.org/ns/prov#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix skb: <https://semantic-knowledge-base.dev/ontology#> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
"""


def kb_file(tmp_path, name="batch.ttl", scheme="https://ex.org/scheme/Alpha", with_source=True, concept="alpha-term"):
    src = "    prov:hadPrimarySource <https://ex.org/source/one> ;\n" if with_source else ""
    text = HEAD + f"""
<urn:reg:{name}> a owl:Ontology ;
    skb:declaresTerm <https://ex.org/concept#{concept}> .

<{scheme}> a skos:ConceptScheme ;
    skos:prefLabel "알파 체계"@ko .

<https://ex.org/concept#{concept}> a skos:Concept ;
    rdfs:label "Alpha"@en ;
    dcterms:identifier "concept:{concept}" ;
    skos:inScheme <{scheme}> ;
    skos:prefLabel "Alpha"@en ;
    skos:scopeNote "설명"@ko ;
{src}    skb:status "accepted" .
"""
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def test_dry_run_reports_and_does_not_modify(tmp_path):
    f = kb_file(tmp_path)
    before = f.read_text(encoding="utf-8")
    assert tool.main([str(f)]) == 1
    assert f.read_text(encoding="utf-8") == before


def test_apply_makes_the_file_pass_the_required_rule(tmp_path):
    f = kb_file(tmp_path)
    assert any("[C1]" in x for x in audit(Graph().parse(f)))
    assert tool.main([str(f), "--apply"]) == 0
    assert audit(Graph().parse(f)) == []
    g = Graph().parse(f)
    assert (None, tool.SKB.declaresTerm, tool.URIRef("https://ex.org/scheme/Alpha")) in g
    assert "concept-scheme:Alpha" in f.read_text(encoding="utf-8")
    assert 'skb:status' not in f.read_text(encoding="utf-8").split(tool.MARK)[1]   # 블록은 전체 IRI 를 쓴다
    assert '"accepted"' in f.read_text(encoding="utf-8").split(tool.MARK)[1]       # 개념들의 상태를 따른다


def test_apply_is_idempotent(tmp_path):
    f = kb_file(tmp_path)
    tool.main([str(f), "--apply"])
    once = f.read_text(encoding="utf-8")
    assert tool.main([str(f), "--apply"]) == 0
    assert f.read_text(encoding="utf-8") == once


def test_scheme_without_any_concept_source_is_reported_and_file_untouched(tmp_path):
    f = kb_file(tmp_path, with_source=False)
    before = f.read_text(encoding="utf-8")
    assert tool.main([str(f), "--apply"]) == 2
    assert f.read_text(encoding="utf-8") == before


def test_file_not_using_declares_term_is_left_alone(tmp_path):
    p = tmp_path / "plain.ttl"
    p.write_text(HEAD + "<https://ex.org/s> a skos:ConceptScheme .\n", encoding="utf-8")
    before = p.read_text(encoding="utf-8")
    assert tool.main([str(p), "--apply"]) == 0
    assert p.read_text(encoding="utf-8") == before


def test_identifier_collision_across_files_gets_a_hash_suffix(tmp_path):
    a = kb_file(tmp_path, "a.ttl", scheme="https://ex.org/a/Same", concept="term-a")
    b = kb_file(tmp_path, "b.ttl", scheme="https://ex.org/b/Same", concept="term-b")
    assert tool.main([str(tmp_path), "--apply"]) == 0
    ids = [i for f in (a, b) for i in Graph().parse(f).objects(None, tool.DCTERMS.identifier) if str(i).startswith("concept-scheme:")]
    assert len(ids) == 2 and len({str(i) for i in ids}) == 2


def test_scheme_whose_concepts_have_no_source_uses_their_narrower_concepts_sources(tmp_path):
    f = kb_file(tmp_path, with_source=False)
    f.write_text(f.read_text(encoding="utf-8") + """
<https://ex.org/concept#child> a skos:Concept ;
    prov:hadPrimarySource <https://ex.org/source/child> .
<https://ex.org/concept#alpha-term> skos:narrower <https://ex.org/concept#child> .
""", encoding="utf-8")
    assert tool.main([str(f), "--apply"]) == 0
    assert "<https://ex.org/source/child>" in f.read_text(encoding="utf-8").split(tool.MARK)[1]


def test_related_concepts_sources_are_the_last_resort_and_flagged(tmp_path, capsys):
    f = kb_file(tmp_path, with_source=False)
    f.write_text(f.read_text(encoding="utf-8") + """
<https://ex.org/concept#neighbor> a skos:Concept ;
    prov:hadPrimarySource <https://ex.org/source/neighbor> .
<https://ex.org/concept#alpha-term> skos:related <https://ex.org/concept#neighbor> .
""", encoding="utf-8")
    assert tool.main([str(f), "--apply"]) == 0
    assert "<https://ex.org/source/neighbor>" in f.read_text(encoding="utf-8").split(tool.MARK)[1]
    assert "근거 약함" in capsys.readouterr().out
