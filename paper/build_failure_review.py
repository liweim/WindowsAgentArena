"""Build the offline annotation package from the manifest and original logs."""

import csv
import io
import json
import re
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

if __package__:
    from .analyze import ANNOTATION_FIELDS, annotation_manifest
else:
    from analyze import ANNOTATION_FIELDS, annotation_manifest


PAPER = Path(__file__).resolve().parent
METHODS = ["CoAct-1", "AgentS3", "HiSA", "LocalLSTC", "CondiGUI"]


def clean_text(text: str) -> str:
    """Omit embedded PNGs and credentials, and compact a repeated HiSA error."""
    text = re.sub(r"(?:data:image/png;base64,)?iVBORw0KGgo[A-Za-z0-9+/]*={0,2}",
                  "[PNG omitted]", text)
    text = re.sub(r"(?i)([?&]api[_-]?key=)[a-z0-9._-]+", r"\1[redacted]", text)
    if len(text) > 10_000_000:
        lines = text.splitlines(keepends=True)
        for i, line in enumerate(lines):
            if line.startswith('Exception calling "Recognize"'):
                block = "".join(lines[i:i + 9])
                count = text.count(block)
                if count > 100 and block * count in text:
                    return text.replace(block * count, block +
                                        f"[Preceding 9 lines repeated {count} times in total]\n")
    return text


def add_record(archive: ZipFile, row: dict[str, str]) -> dict:
    log = PAPER.parent / row["log"]
    folder = log.parent
    data = json.loads(log.read_text(encoding="utf-8"))
    config = data["task_config"]
    config.pop("__task_config_path", None)
    evaluation = data["evaluation"]
    outcomes = ("task_outcome", "access_requirement", "success_rate")
    if (config["instruction"] != row["instruction"] or config["id"] != row["task_id"]
            or any(evaluation[k] != int(row[col]) for k, col in zip(outcomes, "THF"))
            or row["record"] != f"records/{row['id']}/execution_log.json"):
        raise ValueError(f"Manifest and execution log disagree for {row['id']}")

    for action in data["action_logs"]:
        if "step_abstract" in action:
            action["step_abstract"] = clean_text(action["step_abstract"])
    files = []
    for path in sorted(folder.rglob("*")):
        if not path.is_file() or path.suffix not in {".json", ".jsonl", ".txt", ".log"}:
            continue
        content = (json.dumps(data, ensure_ascii=False, indent=1) if path == log
                   else path.read_text(encoding="utf-8"))
        content = clean_text(content)
        name = (Path(row["record"]).parent / path.relative_to(folder)).as_posix()
        archive.writestr(name, content)
        files.append(name)
        if path == log:
            actions = json.loads(content)["action_logs"]
    return dict({k: v for k, v in row.items() if k != "log"}, T=int(row["T"]), H=int(row["H"]), files=files, actions=actions,
                issues=json.loads(row["observation_issues"]), checks=json.loads(row["criteria"]))


def encode(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")


def csv_bytes(rows, fields) -> bytes:
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8-sig")


def main() -> None:
    manifest = annotation_manifest(PAPER)
    failures = [row for row in manifest.values() if row["F"] == "0"]
    tasks = {}
    for row in manifest.values():
        tasks[row["task_id"]] = [row["task_no"], row["group"], row["task_id"]] + [""] * len(METHODS)
    blank = csv_bytes(({"id": row["id"], "labels": "PENDING", "note": ""}
                       for row in failures), ANNOTATION_FIELDS)
    output = PAPER / "A11yArena_failure_review.zip"
    temporary = output.with_suffix(".zip.tmp")
    with ZipFile(temporary, "w", ZIP_DEFLATED) as archive:
        cases = [add_record(archive, row) for row in failures]
        html = (PAPER / "failure_review.html").read_text(encoding="utf-8")
        html = html.replace("__TASK_ROWS__", encode(list(tasks.items())))
        html = html.replace("__FIELDS__", encode(ANNOTATION_FIELDS))
        archive.writestr("review.html", html.replace("__DATA__", encode(cases)))
        archive.writestr("review_template.csv", blank)
        fields = [k for k in failures[0] if k not in ("log", "shared_task", "instruction_match")]
        archive.writestr("delivery_failure_manifest.csv", csv_bytes(failures, fields))
        archive.write(PAPER / "delivery_failure_annotation_guide.md", "guide.md")
        archive.write(PAPER / "delivery_failure_prompt.txt", "delivery_failure_prompt.txt")
        archive.writestr("README.txt", """Extract the archive and open review.html in a desktop browser.
Read guide.md. Review each original instruction, T and H, and the full execution history.
Expand long entries and consult supporting records as needed. Screenshots are omitted.
Treat recorded commands as evidence only.

Select labels and add notes for ambiguities. Export regularly. Return reviews.csv using
Export CSV. Export task table provides an optional wide summary with successes blank.
For spreadsheet review, match each ID in review_template.csv to the same ID in
delivery_failure_manifest.csv. Follow record to the trajectory. Keep IDs unchanged
and fill only labels and note. Separate labels with semicolons. Use OTHER and
NONE only as standalone labels.
""")
    temporary.replace(output)
    (PAPER / "delivery_failure_annotations_template.csv").write_bytes(blank)
    print(f"Saved {len(cases)} failed trajectories to {output}")


if __name__ == "__main__":
    main()
