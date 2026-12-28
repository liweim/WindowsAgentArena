"""Build the anonymous static site from the paper, task JSONs and step-0 PNGs."""
from collections import Counter
from html import escape
import json
from pathlib import Path
import re
import shutil


from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "docs"
PAPER = ROOT / "paper/acl2027/main.tex"
EXAMPLES = ROOT / "src/win-arena-container/client/evaluation_examples_windows/examples"
RESULTS = ROOT / "results/condigui_qwen3.8-27b"
GROUPS = ("visual", "hearing", "motor", "cognitive")

# Enable this for a full benchmark gallery after the submission stage.
SHOW_ALL_TASKS = False
APP_NAMES = {
    "chrome": "Chrome", "msedge": "Microsoft Edge", "settings": "Windows Settings",
    "notepad": "Notepad", "thunderbird": "Thunderbird",
    "libreoffice_calc": "LibreOffice Calc", "libreoffice_writer": "LibreOffice Writer",
    "sticky_notes": "Sticky Notes",
}


# Hand-reviewed screenshots showing task materials successfully opened.
# Values identify the exact experiment and screenshot step.
SCREENSHOT_OVERRIDES = {
    "cognitive/communication-ftc_gift_card_scam_email": ("agents3_qwen3.8-27b", 0),
    "cognitive/consumption-kids_sunscreen_reviews": ("condigui_qwen3.8-27b_wo_subtask", 8),
    "cognitive/health-doctor_appointment_preparation": ("hisa_qwen3.8-27b", 0),
    "cognitive/health-sunscreen_ingredient_age_note": ("condigui_qwen3.8-27b_2", 0),
    "cognitive/information-emergency_kit_checklist": ("agents3_qwen3.8-27b", 3),
    "cognitive/management-training_session_calendar": ("condigui_qwen3.8-27b_wo_jev_memory", 0),
    "cognitive/mobility-victoria_train_interchange_note": ("condigui_qwen3.8-27b_wo_jev_memory", 1),
    "hearing/health-allergy_medication": ("condigui_qwen3.8-27b", 2),
    "hearing/information-ftc_2024_fraud_reports": ("condigui_qwen3.8-27b", 3),
    "hearing/information-maricopa_census_search": ("condigui_qwen3.8-27b", 7),
    "hearing/management-service_appointment_audio": ("condigui_qwen3.8-27b", 1),
    "motor/communication-mouse_keys_equipment_update_email": ("agents3_qwen3.8-27b", 0),
    "motor/management-electricity_bill_payment": ("agents3_qwen3.8-27b", 1),
    "visual/health-drug_facts_package": ("condigui_qwen3.8-27b_wo_subtask", 0),
    "visual/service-accessible_parking_renewal_notice": ("condigui_qwen3.8-27b", 3),
}


def screenshot_source(key):
    run, step = SCREENSHOT_OVERRIDES.get(key, (RESULTS.name, 0))
    return RESULTS.parent / run / key / "operations" / f"step_{step}.png", step


def plain_tex(value):
    return (value.replace(r"\bench", "A11yNeedBench").replace(r"\method", "CondiGUI")
            .replace(r"\%", "%").replace(r"$\pm$", "±").replace(r"$\Delta$", "Δ")
            .replace("--", "–").strip())


def page(title, main, prefix="", script=None):
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="A11yNeedBench — Benchmarking GUI agents for users with diverse accessibility needs.">
<title>{escape(title)}</title>
<link rel="stylesheet" href="{prefix}style.css">
{f'<script src="{prefix}{script}" defer></script>' if script else ''}
</head>
<body>
<a class="skip" href="#main">Skip to content</a>
<header class="site-header"><nav class="container top-nav" aria-label="Main navigation">
<div class="nav-links">
<a href="{prefix}index.html#abstract">Abstract</a>
<a href="{prefix}index.html#results">Results</a>
{'<a href="index.html#tasks">Tasks</a>' if not prefix else ''}
</div></nav></header>
<main id="main" class="container {"detail-main" if prefix else ""}">
{main}
</main>
</body>
</html>
"""


def task_title(task):
    return task["id"].split("-", 1)[1].replace("_", " ").replace("-", " ").capitalize()


def task_path(task):
    return f'{task["user_group"]}/{task["id"]}'


def paper_references(paper):
    """Resolve the tasks pictured in the paper using its figure layouts and captions."""
    references = {}
    def add(key, reference):
        references.setdefault(key, []).append(reference)

    layout = json.loads((ROOT / "paper/layout.json").read_text())
    assert r"drawings/benchmark_gallery.pdf" in paper
    for group in layout["gallery"]:
        for card in group["cards"]:
            add(card["task"], "Figure 1 · Benchmark task gallery")

    appendix = json.loads((ROOT / "paper/task_gallery_layout.json").read_text())
    for number, (figure, groups) in enumerate(appendix.items(), 18):
        assert f"drawings/{figure}.pdf" in paper
        for cards in groups.values():
            for card in cards:
                add(card["task"], f"Figure {number} · Additional benchmark tasks")

    case_ids = re.findall(r"\\nolinkurl\{((?:visual|hearing|motor|cognitive)/[^}]+)\}", paper)
    assert len(case_ids) == 6
    for number, key in enumerate(case_ids, 12):
        add(key, f"Figure {number} · Qualitative analysis")

    # The running example is also the appointment case.
    add("hearing/management-service_appointment_audio", "Figures 2 and 4 · Running example")
    return references


def task_navigation(task, tasks, scope, hidden=False):
    position = tasks.index(task)
    key = task_path(task)
    previous = task_path(tasks[(position - 1) % len(tasks)])
    following = task_path(tasks[(position + 1) % len(tasks)])
    query = "?scope=all" if scope == "all" else ""
    label = "All tasks" if scope == "all" else "Paper tasks"
    return f"""<nav class="task-nav" aria-label="Browse {label.lower()}" data-nav-scope="{scope}" {'hidden' if hidden else ''}>
<a class="button" href="../{previous}.html{query}" rel="prev">← Previous</a>
<a class="back-link" href="../../index.html{query}#task-{key.replace('/', '--')}">Task gallery</a>
<a class="button" href="../{following}.html{query}" rel="next">Next →</a>
</nav>"""


def details(task, tasks, featured, refs, needs):
    key = task_path(task)
    prefix = "../../"
    title = task_title(task)
    screenshot = f"{prefix}images/{key}.png"
    _, screenshot_step = screenshot_source(key)
    interface_title = "Initial interface" if screenshot_step == 0 else "Task interface"
    interface_note = '<p class="image-note">Task material shown during early execution.</p>' if screenshot_step else ""
    metadata = [
        ("Task ID", task["id"]),
        ("Functional group", task["user_group"].title()),
        ("Workflow domain", task["category"].title()),
        ("Difficulty", task["difficulty"].title()),
        ("Accessibility needs", "; ".join(f"{n} — {needs[n]}" for n in task["need_ids"])),
        ("Source modalities", ", ".join(m.title() for m in task["source_modalities"])),
        ("Applications", ", ".join(APP_NAMES[a] for a in task["related_apps"])),
    ]
    meta_html = "".join(f"<div><dt>{escape(label)}</dt><dd>{escape(value)}</dd></div>"
                        for label, value in metadata)
    if key in refs:
        nav = task_navigation(task, featured, "paper")
        if SHOW_ALL_TASKS:
            nav += task_navigation(task, tasks, "all", hidden=True)
    else:
        nav = task_navigation(task, tasks, "all")
    return page(f"{title} | A11yNeedBench", f"""
{nav}
<section class="detail-heading">
<h1>{escape(title)}</h1>
</section>
<div class="task-content">
<section class="detail-section" aria-labelledby="initial">
<h2 id="initial">{interface_title}</h2>
<a href="{screenshot}" class="full-image" aria-label="Open full-size screenshot"><img src="{screenshot}" alt="Windows task interface for {escape(title)}" width="1280" height="800"></a>
{interface_note}
</section>
<section class="detail-section"><h2>Instruction</h2><div class="instruction">{escape(task["instruction"])}</div></section>
</div>
<dl class="metadata">{meta_html}</dl>
""", prefix, script="detail.js" if SHOW_ALL_TASKS else None)



def gallery_card(task, refs):
    key = task_path(task)
    title = task_title(task)
    featured = key in refs
    appearance = " ".join(refs.get(key, [])).lower()
    return f"""<article class="task-card" data-paper="{str(featured).lower()}" {'hidden' if not featured else ''} id="task-{key.replace('/', '--')}" data-group="{task['user_group']}" data-domain="{task['category']}" data-difficulty="{task['difficulty']}" data-search="{escape(' '.join([task['id'], task['instruction'], *task['need_ids'], *[APP_NAMES[a] for a in task['related_apps']], appearance]).lower(), quote=True)}">
<a href="tasks/{key}.html" data-task-link>
<img src="thumbnails/{key}.webp" alt="Task interface for {escape(title)}" width="400" height="250" loading="lazy" decoding="async">
<div class="card-copy"><span class="card-group {task['user_group']}">{task['user_group'].title()}</span><h3>{escape(title)}</h3><p>{escape(task['category'].title())} · {escape(task['difficulty'].title())}</p></div>
</a></article>"""


def table(paper):
    block = paper.split(r"\label{tab:main-accessneed}", 1)[0].rsplit(r"\begin{table*}", 1)[1]
    caption = plain_tex(re.search(r"\\caption\{([^{}]+)\}", block).group(1))
    headers = ["Method", "SR ↑", "TSR ↑", "HSR ↑", "HG ↓", "CHR ↑", "Cog. ↑",
               "Hear. ↑", "Motor ↑", "Visual ↑", "Tokens (k) ↓", "Steps ↓", "95% CI for ΔSR"]
    row_html = []
    for line in block.splitlines():
        if " & " not in line or not line.endswith(r"\\") or r"\metric" in line or r"\multicolumn" in line:
            continue
        cells = line[:-2].strip().split(" & ")
        assert len(cells) == len(headers), cells
        method = plain_tex(cells[0])
        rendered = [f'<th scope="row" data-sort="{escape(method)}">{escape(method)}</th>']
        for cell in cells[1:]:
            match = re.fullmatch(r"(?:\\textbf\{([\d.]+)\}|([\d.]+))\{\\tiny \$\\pm\$([\d.]+)\}", cell)
            if match:
                bold, regular, sd = match.groups()
                mean = bold or regular
                display = f"<strong>{mean}</strong>" if bold else mean
                rendered.append(f'<td data-sort="{mean}">{display}<span class="sd"> ±{sd}</span></td>')
            elif cell == "--":
                rendered.append('<td data-sort="">–</td>')
            else:
                ci = re.fullmatch(r"\$\[([\d.]+),\\,([\d.]+)\]\$", cell)
                assert ci, cell
                low, high = ci.groups()
                rendered.append(f'<td data-sort="{low}" data-sort-secondary="{high}">[{low}, {high}]</td>')
        row_html.append(f'<tr class="{"proposed" if method == "CondiGUI" else ""}">{"".join(rendered)}</tr>')
    assert len(row_html) == 5
    heading = "".join(f'<th scope="col" aria-sort="none"><button type="button" data-column="{i}">{escape(h)} <span aria-hidden="true" class="sort-indicator">↕</span></button></th>'
                      for i, h in enumerate(headers))
    return f"""<div class="table-scroll" role="region" aria-label="Sortable Table 3" tabindex="0">
<table id="results-table">
<caption>Table 3. {escape(caption)}</caption>
<thead><tr class="column-groups"><th rowspan="1"></th><th colspan="3" scope="colgroup">Success rates</th><th colspan="2" scope="colgroup">Handoff</th><th colspan="4" scope="colgroup">SR by functional group</th><th colspan="2" scope="colgroup">Mean efficiency</th><th scope="col">Paired bootstrap</th></tr><tr>{heading}</tr></thead>
<tbody>{"".join(row_html)}</tbody></table></div>
<p class="table-note">SR: joint success rate; TSR: task success rate; HSR: handoff success rate; HG: handoff gap (percentage points); CHR: conditional handoff rate. Select any column heading to sort by its mean, or by the lower bound for the confidence interval.</p>"""


def build():
    paper = PAPER.read_text()
    title = plain_tex(re.search(r"\\title\{([^{}]+)\}", paper).group(1))
    abstract = plain_tex(paper.split(r"\begin{abstract}", 1)[1].split(r"\end{abstract}", 1)[0])
    taxonomy = paper.split(r"\label{tab:method-needs}", 1)[0].rsplit(r"\begin{table}", 1)[1]
    needs = dict(re.findall(r"(?m)^\w+ & ([VHMC]\d) & [\d-]+ & (.*?) \\\\", taxonomy))
    assert len(needs) == 14
    tasks = []
    for path in EXAMPLES.rglob("*.json"):
        task = json.loads(path.read_text())
        assert path.stem == task["id"] and path.parent.name == task["user_group"]
        tasks.append(task)
    tasks.sort(key=lambda task: (GROUPS.index(task["user_group"]), task["id"]))
    counts = Counter(t["user_group"] for t in tasks)
    assert counts == dict(zip(GROUPS, [39, 39, 39, 42]))
    assert len(tasks) == 159 and "159 Windows tasks" in abstract
    keys = {task_path(task) for task in tasks}
    assert len(keys) == len(tasks)
    assert keys == {f"{p.parts[-4]}/{p.parts[-3]}" for p in RESULTS.glob("*/*/operations/step_0.png")}
    refs = paper_references(paper)
    assert set(refs) <= keys
    assert set(SCREENSHOT_OVERRIDES) <= keys
    featured = [task for task in tasks if task_path(task) in refs]
    published = tasks if SHOW_ALL_TASKS else featured
    # Clean up generated step-0 fallback copies from older site builds.
    for key in keys:
        (SITE / "initial-images" / f"{key}.png").unlink(missing_ok=True)
    # Remove only generated files for excluded tasks when switching to paper mode.
    if not SHOW_ALL_TASKS:
        for key in keys - set(refs):
            for folder, suffix in (("images", ".png"), ("thumbnails", ".webp"), ("tasks", ".html")):
                (SITE / folder / f"{key}{suffix}").unlink(missing_ok=True)
    for task in published:
        key = task_path(task)
        assert re.fullmatch(r"[a-z]+/[a-z0-9_-]+", key)
        image = SITE / "images" / f"{key}.png"
        thumb = SITE / "thumbnails" / f"{key}.webp"
        detail = SITE / "tasks" / f"{key}.html"
        for path in (image, thumb, detail):
            path.parent.mkdir(parents=True, exist_ok=True)
        source, _ = screenshot_source(key)
        shutil.copyfile(source, image)
        with Image.open(image) as original:
            assert original.size == (1280, 800)
            original.convert("RGB").resize((400, 250), Image.Resampling.LANCZOS).save(thumb, "WEBP", quality=82)
        detail.write_text(details(task, tasks, featured, refs, needs), encoding="utf-8")
    groups = "".join(f'<button type="button" class="group-filter" data-group="{g}" aria-pressed="false">{g.title()}</button>' for g in GROUPS)
    domains = "".join(f'<option value="{d}">{d.title()}</option>' for d in sorted({t["category"] for t in published}))
    cards = "\n".join(gallery_card(t, refs) for t in published)
    scope_filters = ""
    gallery_note = '<p class="gallery-footnote">The full task gallery will be available after the paper is accepted.</p>'
    if SHOW_ALL_TASKS:
        gallery_note = ""
        scope_filters = f'<div class="scope-filters" aria-label="Task scope"><button type="button" class="scope-filter" data-scope="paper" aria-pressed="true">Paper tasks</button><button type="button" class="scope-filter" data-scope="all" aria-pressed="false">All benchmark tasks</button></div>'
    body = f"""
<section class="hero">
<p class="eyebrow">Anonymous ACL submission</p>
<h1>{escape(title)}</h1>
</section>
<section id="abstract" class="paper-section prose"><h2>Abstract</h2><p>{escape(abstract)}</p></section>
<section id="background" class="paper-section prose"><h2>Background</h2>
<p>When GUI agents return control to users, the accessibility settings they need to continue working independently should be in place. Built on WindowsAgentArena, A11yNeedBench pairs everyday goals with observable handoff contracts based on ISO/IEC 29138-1:2018. The benchmark covers visual, hearing, motor, and cognitive accessibility needs across eight desktop and web applications.</p>
<p>Two deterministic evaluators assess the task goal and handoff contract separately. Joint success requires both in the same episode. CondiGUI is a training-free framework that decomposes requests into verifiable conditions and supports condition-level verification and repair.</p></section>
<section id="results" class="paper-section"><h2>Benchmark results</h2>{table(paper)}</section>
<section id="tasks" class="paper-section"><h2>Task gallery</h2>
<div class="filters">{scope_filters}<div class="group-filters" aria-label="Functional group filters"><button type="button" class="group-filter" data-group="all" aria-pressed="true">All groups</button>{groups}</div>
<div class="filter-fields"><label>Search tasks<input id="search" type="search" placeholder="Task, instruction, app or need ID"></label><label>Workflow domain<select id="domain"><option value="all">All domains</option>{domains}</select></label><label>Difficulty<select id="difficulty"><option value="all">All difficulties</option><option value="easy">Easy</option><option value="medium">Medium</option><option value="hard">Hard</option></select></label></div></div>
<div class="gallery">{cards}</div><p id="empty" role="status" hidden>No tasks match your filters. Try another search or filter.</p>{gallery_note}</section>"""
    (SITE / "index.html").write_text(page("A11yNeedBench | Anonymous project page", body, script="site.js"), encoding="utf-8")
    (SITE / ".nojekyll").touch()
    print(f"Built {len(published)} task pages ({len(featured)} paper tasks), {len(published)} images, {len(needs)} accessibility needs.")


if __name__ == "__main__":
    build()
