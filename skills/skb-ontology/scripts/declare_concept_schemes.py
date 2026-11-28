#!/usr/bin/env python3
"""개념 체계(skos:ConceptScheme)를 skb:declaresTerm 으로 선언하는 이행 도구 (v1.10.0).

v1.10.0 부터 `ttl_validate` 는 개념 체계도 등록 용어로 요구한다([C1]). 선언이 없는 기존 TTL 에 선언을 덧붙인다.

  python3 declare_concept_schemes.py PATH [PATH ...]            # 점검만(기본). 이행이 필요한 파일과 체계를 보여 준다
  python3 declare_concept_schemes.py PATH [PATH ...] --apply    # 파일 끝에 선언 블록을 덧붙인다

PATH 는 .ttl 파일이거나 디렉터리(하위 .ttl 전체, `.inferred.ttl` 제외)다. `skb:declaresTerm` 을 쓰지 않는 파일은 SKB 규약에
참여하지 않으므로 건드리지 않는다.

체계마다 다음을 채운다(이미 있는 값은 그대로 두고 빠진 것만 더한다).
  rdfs:label         체계의 skos:prefLabel (영어가 있으면 영어, 없으면 정렬상 첫 값)
  dcterms:identifier "concept-scheme:" + IRI 로컬 이름 (같은 실행 안에서 겹치면 IRI 해시 8자리를 붙인다)
  prov:hadPrimarySource  그 체계에 속한 개념들의 출처 IRI 중 가장 많이 쓰인 것(동률이면 사전순). 속한 개념에 출처가 없으면
                     그 개념의 skos:narrower 하위 개념, 그래도 없으면 skos:related 연관 개념의
                     출처를 쓴다(마지막 단계는 근거가 약해 이행 목록에 표시한다)
  skb:status         그 체계에 속한 개념들의 skb:status 중 가장 많은 값(없으면 draft)
  skb:declaresTerm   파일의 owl:Ontology 가 체계를 등록한다

기존 서식을 건드리지 않도록 파일을 다시 직렬화하지 않고 전체 IRI 를 쓴 블록을 끝에 덧붙인다.
출처를 찾을 수 없는 체계가 있으면 그 파일은 건드리지 않고 보고한다(종료 코드 2).
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import sys
from pathlib import Path

from rdflib import Graph, Literal, URIRef
from rdflib.namespace import DCTERMS, OWL, PROV, RDF, RDFS, SKOS

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ttl_common import SKB, is_standard, local_name  # noqa: E402

STATUSES = {"draft", "accepted", "stable", "deprecated"}
MARK = "# --- 개념 체계 선언 (skb-ontology declare_concept_schemes) ---"


def _concept_sources(graph: Graph, concept) -> list[URIRef]:
    """ttl_validate 가 개념의 출처로 인정하는 IRI: hadPrimarySource, wasDerivedFrom, provenance 기록의 wasDerivedFrom."""
    out = [o for o in graph.objects(concept, PROV.hadPrimarySource) if isinstance(o, URIRef)]
    out += [o for o in graph.objects(concept, PROV.wasDerivedFrom) if isinstance(o, URIRef)]
    for rec in graph.objects(concept, DCTERMS.provenance):
        out += [o for o in graph.objects(rec, PROV.wasDerivedFrom) if isinstance(o, URIRef)]
    return out


def _pick_label(graph: Graph, scheme) -> Literal | None:
    own = [l for l in graph.objects(scheme, RDFS.label) if isinstance(l, Literal)]
    if len(own) == 1:
        return own[0]
    prefs = sorted((l for l in graph.objects(scheme, SKOS.prefLabel) if isinstance(l, Literal)),
                   key=lambda l: (str(getattr(l, "language", "") or "") != "en", str(getattr(l, "language", "") or ""), str(l)))
    return prefs[0] if prefs else None


def plan_file(graph: Graph, used_identifiers: set[str]) -> tuple[list[dict], list[str]]:
    """파일 하나의 이행 계획. (선언할 체계 목록, 문제 목록). SKB 규약에 참여하지 않으면 ([], [])."""
    declared = {t for t in graph.objects(None, SKB.declaresTerm) if isinstance(t, URIRef)}
    if not declared:
        return [], []
    ontologies = [n for n in graph.subjects(RDF.type, OWL.Ontology) if isinstance(n, URIRef)]
    todo, problems = [], []
    for scheme in sorted({s for s in graph.subjects(RDF.type, SKOS.ConceptScheme) if isinstance(s, URIRef)}, key=str):
        if is_standard(scheme) or scheme in declared:
            continue
        if len(ontologies) != 1:
            problems.append(f"{scheme}: owl:Ontology 가 정확히 1개여야 한다(현재 {len(ontologies)}개)")
            continue
        members = [c for c in graph.subjects(SKOS.inScheme, scheme)]
        weak: list[str] = []
        counted = collections.Counter(src for c in members for src in _concept_sources(graph, c))
        if not counted:
            # 속한 개념이 사용자 의견처럼 출처를 갖지 않으면 그 개념의 하위 개념(skos:narrower)의 출처를 쓴다.
            counted = collections.Counter(src for c in members for n in graph.objects(c, SKOS.narrower)
                                          for src in _concept_sources(graph, n))
        if not counted:
            # 하위 개념에도 없으면 연관 개념(skos:related)의 출처를 쓴다. 이 단계는 근거가 가장 약하므로 보고에 남긴다.
            counted = collections.Counter(src for c in members for n in graph.objects(c, SKOS.related)
                                          for src in _concept_sources(graph, n))
            if counted:
                weak.append(str(scheme))
        statuses = collections.Counter(str(s) for c in members for s in graph.objects(c, SKB.status) if str(s) in STATUSES)
        item = {"scheme": scheme, "ontology": ontologies[0], "add": [], "weak": bool(weak)}
        label = _pick_label(graph, scheme)
        if label is None:
            problems.append(f"{scheme}: 라벨로 쓸 skos:prefLabel·rdfs:label 이 없다")
            continue
        if not list(graph.objects(scheme, RDFS.label)):
            item["add"].append((RDFS.label, label))
        if not list(graph.objects(scheme, DCTERMS.identifier)):
            ident = "concept-scheme:" + local_name(scheme)
            if ident.casefold() in used_identifiers:
                ident += "-" + hashlib.sha256(str(scheme).encode()).hexdigest()[:8]
            used_identifiers.add(ident.casefold())
            item["add"].append((DCTERMS.identifier, Literal(ident)))
        if not [o for o in graph.objects(scheme, PROV.hadPrimarySource) if isinstance(o, URIRef)]:
            if not counted:
                problems.append(f"{scheme}: 출처로 쓸 개념 출처 IRI 가 없다")
                continue
            top = sorted(counted.items(), key=lambda kv: (-kv[1], str(kv[0])))[0][0]
            item["add"].append((PROV.hadPrimarySource, top))
        if not list(graph.objects(scheme, SKB.status)):
            item["add"].append((SKB.status, Literal(statuses.most_common(1)[0][0] if statuses else "draft")))
        todo.append(item)
    return todo, problems


def render(todo: list[dict]) -> str:
    lines = ["", MARK]
    for item in todo:
        if item["add"]:
            parts = [f"    {p.n3()} {o.n3()}" for p, o in item["add"]]
            lines.append(f"{item['scheme'].n3()}\n" + " ;\n".join(parts) + " .")
        lines.append(f"{item['ontology'].n3()} {SKB.declaresTerm.n3()} {item['scheme'].n3()} .")
    return "\n".join(lines) + "\n"


def collect(paths: list[str]) -> list[Path]:
    files: list[Path] = []
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            files += sorted(f for f in p.rglob("*.ttl") if not f.name.endswith(".inferred.ttl"))
        elif p.is_file():
            files.append(p)
    return files


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--apply", action="store_true", help="파일 끝에 선언 블록을 덧붙인다(기본은 점검만)")
    args = ap.parse_args(argv)

    used: set[str] = set()
    needs = skipped = problem_files = 0
    for f in collect(args.paths):
        try:
            g = Graph().parse(f)
        except Exception as exc:  # noqa: BLE001
            print(f"[건너뜀] 파싱 실패 {f}: {exc}")
            continue
        used.update(str(i).casefold() for i in g.objects(None, DCTERMS.identifier))
        todo, problems = plan_file(g, used)
        if problems:
            problem_files += 1
            print(f"[문제] {f}")
            for pr in problems:
                print(f"    {pr}")
            continue
        if not todo:
            skipped += 1
            continue
        needs += 1
        print(f"[이행 필요] {f}  체계 {len(todo)}개" + ("  (출처를 연관 개념에서 가져옴: 근거 약함)" if any(i["weak"] for i in todo) else ""))
        if args.apply:
            text = f.read_text(encoding="utf-8")
            if MARK in text:
                print("    이미 이행 블록이 있다 — 건너뜀")
                continue
            f.write_text(text.rstrip("\n") + "\n" + render(todo), encoding="utf-8")
    verb = "이행함" if args.apply else "이행 필요"
    print(f"\n{verb} {needs}개 파일, 이미 충족 또는 해당 없음 {skipped}개, 문제 {problem_files}개")
    return 2 if problem_files else (1 if (needs and not args.apply) else 0)


if __name__ == "__main__":
    sys.exit(main())
