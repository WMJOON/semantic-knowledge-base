#!/usr/bin/env python3
"""개념 체계(skos:ConceptScheme)를 skb:declaresTerm 으로 선언하는 이행 도구 (v1.10.1).

v1.10.0 부터 `ttl_validate` 는 개념 체계도 등록 용어로 요구한다([C1]). 선언이 없는 기존 TTL 에 선언을 덧붙인다.

  python3 declare_concept_schemes.py PATH [PATH ...]            # 점검만(기본). 이행이 필요한 파일과 체계를 보여 준다
  python3 declare_concept_schemes.py PATH [PATH ...] --apply    # 파일 끝에 선언 블록을 덧붙인다

PATH 는 .ttl 파일이거나 디렉터리(하위 .ttl 전체, `.inferred.ttl` 제외)다. 디렉터리 하나는 도메인 하나로 본다(검증이 파일을 합쳐서 하므로).
`--domains` 를 주면 디렉터리의 바로 아래 하위 디렉터리가 각각 도메인이다(예: `ontology/semantic`). 도메인에 `skb:declaresTerm` 이 없으면 SKB 규약에
참여하지 않으므로 건드리지 않는다.

체계마다 다음을 채운다(이미 있는 값은 그대로 두고 빠진 것만 더한다).
  rdfs:label         체계의 skos:prefLabel (영어가 있으면 영어, 없으면 정렬상 첫 값). 도메인의 다른 용어와 라벨이 겹치면
                     [D1] 때문에 IRI 로컬 이름을 괄호로 덧붙인다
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


def _lang(label) -> str:
    return getattr(label, "language", "") or ""


def _norm(label) -> str:
    return " ".join(str(label).casefold().split())


def _hosts_registry(graph: Graph):
    onts = [n for n in graph.subjects(RDF.type, OWL.Ontology) if isinstance(n, URIRef)]
    return onts[0] if len(onts) == 1 and (onts[0], SKB.declaresTerm, None) in graph else None


def plan_domain(files: list[Path], graphs: dict[Path, Graph], used_identifiers: set[str]) -> tuple[list[dict], list[str]]:
    """도메인(합쳐서 검증하는 파일 묶음) 하나의 이행 계획. (선언할 체계 목록, 문제 목록).

    ttl_validate 는 도메인의 파일을 합친 그래프로 검사하므로 체계 하나는 도메인에서 한 번만 선언한다: 체계를 처음 정의한 파일에
    선언 블록을 둔다. 그 파일에 자신의 레지스트리 온톨로지가 없으면 도메인의 첫 레지스트리 온톨로지로 등록한다.
    도메인에 skb:declaresTerm 이 하나도 없으면 SKB 규약에 참여하지 않으므로 ([], [])."""
    merged = Graph()
    for f in files:
        merged += graphs[f]
    declared = {t for t in merged.objects(None, SKB.declaresTerm) if isinstance(t, URIRef)}
    if not declared:
        return [], []
    registries = sorted({n for n in merged.subjects(RDF.type, OWL.Ontology)
                         if isinstance(n, URIRef) and (n, SKB.declaresTerm, None) in merged}, key=str)
    used_identifiers.update(str(i).casefold() for i in merged.objects(None, DCTERMS.identifier))
    # [D1] 은 도메인 안의 개념이 아닌 용어끼리 정규화한 라벨이 겹치는 것을 막는다. 쓰이는 라벨을 모아 두고 겹치면 로컬 이름을 덧붙인다.
    used_labels = {(_lang(l), _norm(l)) for t, l in merged.subject_objects(RDFS.label)
                   if isinstance(l, Literal) and (t, RDF.type, SKOS.Concept) not in merged}
    todo, problems = [], []
    schemes = sorted({s for s in merged.subjects(RDF.type, SKOS.ConceptScheme) if isinstance(s, URIRef)}, key=str)
    for scheme in schemes:
        if is_standard(scheme) or scheme in declared:
            continue
        host = next(f for f in files if (scheme, RDF.type, SKOS.ConceptScheme) in graphs[f])
        ontology = _hosts_registry(graphs[host]) or (registries[0] if registries else None)
        if ontology is None:
            problems.append(f"{scheme}: 등록할 owl:Ontology(skb:declaresTerm 을 쓰는 레지스트리)가 도메인에 없다")
            continue
        weak: list[str] = []
        members = list(merged.subjects(SKOS.inScheme, scheme))
        counted = collections.Counter(src for c in members for src in _concept_sources(merged, c))
        if not counted:
            # 속한 개념이 사용자 의견처럼 출처를 갖지 않으면 그 개념의 하위 개념(skos:narrower)의 출처를 쓴다.
            counted = collections.Counter(src for c in members for n in merged.objects(c, SKOS.narrower)
                                          for src in _concept_sources(merged, n))
        if not counted:
            # 하위 개념에도 없으면 연관 개념(skos:related)의 출처를 쓴다. 이 단계는 근거가 가장 약하므로 보고에 남긴다.
            counted = collections.Counter(src for c in members for n in merged.objects(c, SKOS.related)
                                          for src in _concept_sources(merged, n))
            if counted:
                weak.append(str(scheme))
        statuses = collections.Counter(str(s) for c in members for s in merged.objects(c, SKB.status) if str(s) in STATUSES)
        item = {"scheme": scheme, "ontology": ontology, "host": host, "add": [], "weak": bool(weak)}
        bad = False
        for pred, name in ((RDFS.label, "rdfs:label"), (DCTERMS.identifier, "dcterms:identifier"), (SKB.status, "skb:status")):
            if len(list(merged.objects(scheme, pred))) > 1:
                problems.append(f"{scheme}: {name} 가 여러 개다(정확히 1개여야 한다)")
                bad = True
        if bad:
            continue
        if not list(merged.objects(scheme, RDFS.label)):
            label = _pick_label(merged, scheme)
            if label is None:
                problems.append(f"{scheme}: 라벨로 쓸 skos:prefLabel·rdfs:label 이 없다")
                continue
            if (_lang(label), _norm(label)) in used_labels:
                label = Literal(f"{label} ({local_name(scheme)})", lang=_lang(label) or None)
            used_labels.add((_lang(label), _norm(label)))
            item["add"].append((RDFS.label, label))
        if not list(merged.objects(scheme, DCTERMS.identifier)):
            ident = "concept-scheme:" + local_name(scheme)
            if ident.casefold() in used_identifiers:
                ident += "-" + hashlib.sha256(str(scheme).encode()).hexdigest()[:8]
            used_identifiers.add(ident.casefold())
            item["add"].append((DCTERMS.identifier, Literal(ident)))
        if not [o for o in merged.objects(scheme, PROV.hadPrimarySource) if isinstance(o, URIRef)]:
            if not counted:
                problems.append(f"{scheme}: 출처로 쓸 개념 출처 IRI 가 없다")
                continue
            item["add"].append((PROV.hadPrimarySource, sorted(counted.items(), key=lambda kv: (-kv[1], str(kv[0])))[0][0]))
        if not list(merged.objects(scheme, SKB.status)):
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


def ttl_files(directory: Path) -> list[Path]:
    return sorted(f for f in directory.rglob("*.ttl") if not f.name.endswith(".inferred.ttl"))


def domains_of(paths: list[str], per_subdir: bool) -> list[list[Path]]:
    """검사 단위(도메인) 목록. 기본: 디렉터리 하나가 도메인 하나. --domains: 디렉터리의 바로 아래 하위 디렉터리가 각각 도메인
    (디렉터리 바로 아래의 파일들은 하나의 도메인으로 묶는다). 파일을 직접 주면 그 파일 하나가 도메인이다."""
    out: list[list[Path]] = []
    for raw in paths:
        p = Path(raw)
        if p.is_file():
            out.append([p])
        elif p.is_dir() and per_subdir:
            loose = sorted(f for f in p.glob("*.ttl") if not f.name.endswith(".inferred.ttl"))
            if loose:
                out.append(loose)
            out += [ttl_files(d) for d in sorted(x for x in p.iterdir() if x.is_dir()) if ttl_files(d)]
        elif p.is_dir():
            out.append(ttl_files(p))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--apply", action="store_true", help="파일 끝에 선언 블록을 덧붙인다(기본은 점검만)")
    ap.add_argument("--domains", action="store_true", help="PATH 의 바로 아래 하위 디렉터리를 각각 하나의 도메인으로 본다(예: ontology/semantic)")
    args = ap.parse_args(argv)

    used: set[str] = set()
    needs = skipped = problem_files = 0
    for files in domains_of(args.paths, args.domains):
        graphs: dict[Path, Graph] = {}
        for f in files:
            try:
                graphs[f] = Graph().parse(f)
            except Exception as exc:  # noqa: BLE001
                print(f"[건너뜀] 파싱 실패 {f}: {exc}")
        files = [f for f in files if f in graphs]
        if not files:
            continue
        todo, problems = plan_domain(files, graphs, used)
        if problems:
            problem_files += 1
            print(f"[문제] 도메인 {files[0].parent}")
            for pr in problems:
                print(f"    {pr}")
            continue
        if not todo:
            skipped += 1
            continue
        by_host: dict[Path, list[dict]] = collections.defaultdict(list)
        for item in todo:
            by_host[item["host"]].append(item)
        for host, items in sorted(by_host.items(), key=lambda kv: str(kv[0])):
            needs += 1
            weak = any(i["weak"] for i in items)
            print(f"[이행 필요] {host}  체계 {len(items)}개" + ("  (출처를 연관 개념에서 가져옴: 근거 약함)" if weak else ""))
            if args.apply:
                text = host.read_text(encoding="utf-8")
                if MARK in text:
                    print("    이미 이행 블록이 있다 — 건너뜀")
                    continue
                host.write_text(text.rstrip("\n") + "\n" + render(items), encoding="utf-8")
    verb = "이행함" if args.apply else "이행 필요"
    print(f"\n{verb} {needs}개 파일, 이미 충족 또는 해당 없음 {skipped}개 도메인, 문제 {problem_files}개 도메인")
    return 2 if problem_files else (1 if (needs and not args.apply) else 0)


if __name__ == "__main__":
    sys.exit(main())
