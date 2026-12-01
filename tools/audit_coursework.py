"""Audit the course traceability chain using shipped source files and test logs."""
import ast
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / "_bmad-output/planning-artifacts"
INDEX = ROOT / "docs/requirements-evidence.md"


def text(path):
    return path.read_text(encoding="utf-8-sig")


def require(value, issue):
    if not value:
        raise ValueError(issue)


def assertion_rows(path):
    rows = {}
    for line in text(path).splitlines():
        if not re.match(r"^\| AC-\d+\.\d+-\d+ \|", line):
            continue
        parts = [part.strip() for part in line.strip().strip("|").split(" | ")]
        require(len(parts) == 4 and all(parts), line)
        key = parts[0]
        require(key not in rows, f"重复验收编号 {key}")
        rows[key] = parts[1:]
    return rows


def check_fr(row):
    fr, adr, story, case, source_link, evidence_link = row
    source = (INDEX.parent / source_link).resolve()
    evidence = (INDEX.parent / evidence_link).resolve()
    require(source.is_relative_to(ROOT) and evidence.is_relative_to(ROOT), fr)
    *module, cls, method = case.split(".")
    expected = ROOT / "backend" / ("/".join(module) + ".py")
    require(source == expected, f"{fr} 模块与源码路径不一致")
    classes = [node for node in ast.parse(text(source)).body if isinstance(node, ast.ClassDef) and node.name == cls]
    require(len(classes) == 1 and any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == method for n in classes[0].body), f"{fr} 找不到测试定义")
    run_log = text(evidence)
    values = run_log.splitlines()
    proof = next((i for i,line in enumerate(values) if case in line and re.search(r"\.\.\. ok\s*$",line)), None)
    if proof is None:
        # unittest prints docstrings and the final status on separate lines for some cases.
        for i,line in enumerate(values):
            if case in line and i+1 < len(values) and re.search(r"\.\.\. ok\s*$",values[i+1]):
                proof=i
                break
    require(proof is not None, f"{fr} 原始日志未确认 {case}")
    require(story.is_file(), f"{fr} 缺故事卡 {story.name}")
    return {"requirement":fr,"adr":adr,"story":story.name,"test":case,"source":source.relative_to(ROOT).as_posix(),
            "log":evidence.relative_to(ROOT).as_posix(),"log_line":proof+1}


def audit():
    prd = text(PLAN / "PRD.md")
    frs = set(re.findall(r"(?m)^\| \*\*(FR-\d{3}) ", prd))
    nfrs = set(re.findall(r"(?m)^\| \*\*(NFR-\d{3}) ", prd))
    architecture = text(PLAN / "architecture.md")
    adrs = list(re.finditer(r"(?m)^### (ADR-\d{3}) .+$", architecture))
    for i, match in enumerate(adrs):
        segment=architecture[match.end():adrs[i+1].start() if i+1<len(adrs) else len(architecture)]
        require("否决的备选方案" in segment and "否决理由" in segment, match[1])
    adr_ids={m[1] for m in adrs}
    rows=[]
    for line in text(INDEX).splitlines():
        match=re.match(r"^\| (FR-\d{3}) [^|]+\| (ADR-\d{3}) \| \[[^\]]+\]\(([^)]+)\) \| `([^`]+)` \| \[源测试\]\(([^)]+)\) · \[实跑日志\]\(([^)]+)\)",line)
        if match:
            fr,adr,story,case,source,log=match.groups()
            require(adr in adr_ids, f"{fr} 未知 ADR")
            rows.append(check_fr((fr,adr,(INDEX.parent/story).resolve(),case,source,log)))
    require({r["requirement"] for r in rows} == frs and len(rows)==len(frs)==30,"FR 编号或索引条数不符")
    require(len(nfrs)==5 and len(adr_ids)==5,"NFR / ADR 计数")
    ac=assertion_rows(PLAN/"epics.md")
    table=ROOT/"course-share/epics与故事卡/验收断言索引.md"
    require(ac==assertion_rows(table),"史诗与断言索引的给定、操作或预期不符")
    story_ids={k[3:].rsplit("-",1)[0] for k in ac}
    cards=list((ROOT/"_bmad-output/implementation-artifacts").glob("spec-*-*.md"))
    numbers={m[1]+"."+m[2] for f in cards if (m:=re.match(r"spec-(\d+)-(\d+)-",f.name))}
    require(numbers==story_ids and len(numbers)==24 and len(ac)==338,"故事或断言数不符")
    for url in re.findall(r"\]\((<[^>]+>|[^)\s]+)\)", text(INDEX)):
        name=url.strip("<>").split("#",1)[0]
        if name and not re.match(r"^[a-z]+:",name):
            require((INDEX.parent/name).resolve().exists(),f"证据链接缺失 {name}")
    rules=re.findall(r"(?m)^### (\d+)\. ",text(PLAN/"project-context.md"))
    require(rules==list(map(str,range(1,11))),"工程规则编号不一致")
    body=text(ROOT/"decision-log.md")
    decisions=re.findall(r"(?m)^#{2,3} (?:第 \d+ 条 · )?(DEC-\d{3}) · ",body)
    require(len(set(decisions))==len(decisions)>=15,"决策日志编号重复或不足")
    status=(ROOT/"sprint-status.yaml").read_bytes()
    require(status==(ROOT/"_bmad-output/implementation-artifacts/sprint-status.yaml").read_bytes(),"冲刺状态副本不一致")
    return {"status":"PASS","fr":len(frs),"nfr":len(nfrs),"adrs":len(adr_ids),"stories":len(numbers),
            "assertions":len(ac),"rules":len(rules),"decisions":len(decisions),"evidence_index_sha256":hashlib.sha256(INDEX.read_bytes()).hexdigest(),"links":rows}


if __name__=="__main__":
    print(json.dumps(audit(),ensure_ascii=False,indent=2))