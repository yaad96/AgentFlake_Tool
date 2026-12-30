"""Audit actual application routes using reports tied to the submitted patch."""
import argparse
from collections import Counter
import csv
import importlib.util
import json
from pathlib import Path
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "patch_collector", ROOT / "python-scripts/collect_agentic_final_patches.py")
collector = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = collector
spec.loader.exec_module(collector)


def read_json(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def signature(text):
    diff, _, fixed = text.partition("# --- AGENT_SUBMITTED_FIXED_CODE_JSON ---")
    return diff.strip(), json.loads(fixed) if fixed.strip() else []


def route(report):
    result = report.get("result") or {}
    if not result.get("ok"):
        return "no_successful_layer"
    layer = result.get("layer", "")
    if layer.startswith("git apply"):
        return "unified_diff"
    if layer in ("splice tree-sitter", "splice output_b"):
        return "structured_fixed_code"
    return "unverified"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", action="append", type=Path, default=[])
    args = parser.parse_args()
    roots = list(dict.fromkeys([ROOT / "data", ROOT.parent / "ReproFlake-C9E6/data",
                               ROOT / "ReproFlake-C9E6/data"] + args.data_root))
    rows = []
    with tempfile.TemporaryDirectory(prefix="patch-route-audit-") as tmp:
        extracted = Path(tmp) / "response.patch"
        for metadata_path in sorted((ROOT / "patch_analyze").glob("*/*/metadata.json")):
            case = metadata_path.parent
            meta = read_json(metadata_path)
            wanted = signature((case / "final.patch").read_text())
            candidates = []
            if (case / "run_logs/apply_report.json").exists():
                candidates.append((case / "run_logs", "attached_report"))
            source = Path(meta.get("source_run_dir", ""))
            if source.is_dir():
                candidates.append((source / "Steps_Output_Files", "original_source_path"))
            for root in roots:
                run = root / "AGENTIC_FULL_RUNS" / (case.name + "_runs") / meta["model"]
                # Preserve selected run number; another run's identical subject
                # and verdict alone are not sufficient evidence.
                candidates.append((run / f"run_{meta['run']}" / "Steps_Output_Files",
                                   "relocated_archive"))
                candidates.append((root / case.name / "Steps_Output_Files", "scratch"))
            matches, available, mismatched = [], 0, 0
            seen = set()
            for steps, source_kind in candidates:
                if steps in seen:
                    continue
                seen.add(steps)
                response = read_json(steps / "llm_response.json")
                if not response:
                    continue
                available += 1
                if response.get("model") != meta["model"]:
                    mismatched += 1
                    continue
                # Use the same extractor that produced final.patch. Attached
                # logs need a minimal conventional run layout for that helper.
                staged_run = Path(tmp) / "run"
                staged_steps = staged_run / "Steps_Output_Files"
                staged_steps.mkdir(parents=True, exist_ok=True)
                (staged_steps / "llm_response.json").write_text(json.dumps(response))
                if not collector.extract_llm_response_patch(staged_run, extracted):
                    mismatched += 1
                    continue
                if signature(extracted.read_text()) != wanted:
                    mismatched += 1
                    continue
                verdict_path = steps / "run_verdict.txt"
                if verdict_path.exists() and verdict_path.read_text().strip() != meta["verdict"]:
                    mismatched += 1
                    continue
                report = read_json(steps / "apply_report.json")
                if report is not None:
                    matches.append((steps, source_kind, report))
            # Reports attached to this case or at its exact recorded source
            # have stronger provenance than a relocated archive match.
            preferred = [m for m in matches if m[1] in
                         ("attached_report", "original_source_path")]
            evidence = preferred or matches
            routes = {route(m[2]) for m in evidence}
            chosen = evidence[0] if evidence and len(routes) == 1 else None
            result = (chosen[2].get("result") or {}) if chosen else {}
            classification = route(chosen[2]) if chosen else "unverified"
            if chosen:
                note = "Model, saved patch and structured edits match the report's response."
            elif evidence:
                note = "Matching archives disagree about the application route."
            elif available:
                note = "Available records differ in model/patch/verdict or lack an application report."
            else:
                note = "No corresponding response/application report found in searched roots."
            rows.append(dict(category=case.parent.name, case=case.name,
                             application_route=classification, layer=result.get("layer", ""),
                             recorded_verdict=meta["verdict"],
                             report_path=str(chosen[0] / "apply_report.json") if chosen else "",
                             provenance=chosen[1] if chosen else "",
                             candidate_responses=available, mismatched_candidates=mismatched,
                             note=note))
    output = ROOT / "patch_analysis_reports"
    output.mkdir(exist_ok=True)
    with (output / "application_route_by_case.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    summary = []
    for category in sorted({r["category"] for r in rows}):
        count = Counter(r["application_route"] for r in rows if r["category"] == category)
        summary.append(dict(category=category, **{k: count[k] for k in
                            ("unified_diff", "structured_fixed_code", "no_successful_layer", "unverified")},
                            total=sum(count.values())))
    with (output / "application_route_summary.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(summary[0]))
        writer.writeheader()
        writer.writerows(summary)
    (output / "application_route_audit.json").write_text(json.dumps({
        "searched_data_roots": [str(p) for p in roots], "cases": len(rows),
        "summary": summary, "totals": dict(Counter(r["application_route"] for r in rows)),
        "method": "Use final apply_report.result only after matching the model, submitted diff, "
                  "structured edits, and verdict when available. Unverified is not evidence of no edits. "
                  "This audits the selected final response, not every earlier repair iteration."
    }, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    print("Totals:", dict(Counter(r["application_route"] for r in rows)))


if __name__ == "__main__":
    main()
