#!/usr/bin/env python3
"""Rebuild the benchmark gallery and crop the appendix screenshots."""
import argparse
import json
from io import BytesIO
from pathlib import Path
import re

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.font_manager import FontProperties
from matplotlib.patches import FancyBboxPatch, Rectangle
from matplotlib.textpath import TextToPath
from PIL import Image

SOURCE = Path(__file__).resolve().parent
FIGURES = SOURCE / "acl2027" / "figs"
ROOT = SOURCE.parent
TASKS = ROOT / "src/win-arena-container/client/evaluation_examples_windows/examples"
WIDTH = 505
INK = "#24344A"
SECONDARY = "#44576B"
EDGE = "#D2DBE5"
plt.rcParams.update({
    "font.family": "Lato",
    "pdf.fonttype": 42,
    "svg.fonttype": "none",
    "image.composite_image": False,
})


def canvas(height):
    fig = plt.figure(figsize=(WIDTH / 72, height / 72), dpi=200)
    ax = fig.add_axes([0, 0, 1, 1], xlim=(0, WIDTH), ylim=(height, 0))
    ax.set_axis_off()
    return fig, ax


def box(ax, x, y, w, h, fill, edge="none", radius=3):
    patch = FancyBboxPatch(
        (x, y), w, h, boxstyle=f"round,pad=0,rounding_size={radius}",
        facecolor=fill, edgecolor=edge, linewidth=0.55,
    )
    ax.add_patch(patch)


def label(ax, x, y, value, size=8, weight="normal", color=INK, align="left"):
    ax.text(x, y, value, fontsize=size, weight=weight, color=color,
            ha=align, va="top", linespacing=1.2, zorder=5, parse_math=False)


def wrap(value, width, size, first_line_inset):
    font = FontProperties(family="Lato", size=size)
    metrics = TextToPath()
    lines = []
    line = ""
    available = width - first_line_inset
    for word in value.split():
        candidate = f"{line} {word}".strip()
        advance, _, _ = metrics.get_text_width_height_descent(candidate, font, ismath=False)
        if line and advance > available:
            lines.append(line)
            line = word
            available = width
        else:
            line = candidate
    return [*lines, line]


def outcome(run, task):
    path = run / task / "execution_log.json"
    data = json.loads(path.read_text())["evaluation"]
    task_score = data["task_outcome"]
    access_score = data["access_requirement"]
    # Older logs record joint success as success_rate.
    return task_score, access_score, data.get("full_success", data.get("success_rate"))


def load_crop(run, task, frame):
    step = frame["step"]
    if not re.fullmatch(r"\d+(?:_action_\d+)?", step):
        raise ValueError(f"Invalid screenshot step: {step}")
    path = run / task / "operations" / f"step_{step}.png"
    with Image.open(path) as original:
        left, top, right, bottom = frame["crop"]
        if not (0 <= left < right <= original.width and 0 <= top < bottom <= original.height):
            raise ValueError(f"Crop is outside {path}")
        return original.convert("RGB").crop((left, top, right, bottom))


def load_pdf_crop(frame):
    import fitz

    path = TASKS / "assets" / frame["asset_pdf"]
    with fitz.open(path) as document:
        page = document[frame["page"] - 1]
        clip = fitz.Rect(frame["clip_points"]) if "clip_points" in frame else page.rect
        if clip.is_empty or not page.rect.contains(clip):
            raise ValueError(f"Crop is outside {path}")
        pixels = page.get_pixmap(matrix=fitz.Matrix(2, 2), clip=clip)
        return Image.frombytes("RGB", (pixels.width, pixels.height), pixels.samples)


def screenshot(ax, crop, x, y, w, h):
    scale = min(w / crop.width, h / crop.height)
    scaled_w, scaled_h = crop.width * scale, crop.height * scale
    sx, sy = x + (w - scaled_w) / 2, y + (h - scaled_h) / 2
    ax.imshow(crop, extent=(sx, sx + scaled_w, sy + scaled_h, sy),
              interpolation="lanczos", aspect="auto", zorder=2)
    ax.add_patch(Rectangle((sx, sy), scaled_w, scaled_h, fill=False,
                           edgecolor="#BFCBD8", linewidth=0.48, zorder=3))


def instruction_sections(instruction, handoff_spans):
    """Group the complete user instruction into verbatim handoff and goal text."""
    _, marker, remaining = instruction.partition("User instruction:\n")
    if not marker:
        raise ValueError("Expected a user instruction in the task record")
    handoff, goal = [], []
    for span in handoff_spans:
        before, match, remaining = remaining.partition(span)
        if not match:
            raise ValueError(f"Handoff text is not present in order: {span}")
        goal.append(before.strip())
        handoff.append(match)
    goal.append(remaining.strip())
    return {"handoff": " ".join(handoff), "goal": " ".join(filter(None, goal))}


def gallery_frame(results, card, frame):
    if "asset_image" in frame:
        with Image.open(TASKS / "assets" / frame["asset_image"]) as source:
            return source.convert("RGB")
    if "preview" in frame:
        path = SOURCE / frame["preview"]
        with Image.open(path) as source:
            return source.convert("RGB")
    if "asset_pdf" in frame:
        return load_pdf_crop(frame)
    agent = frame.get("agent", "locallstc2")
    run = ROOT / card["run"] if "run" in card else results / f"{agent}_qwen3.8-27b"
    task = frame.get("source_task", card["task"])
    if outcome(run, task) != (1, 1, 1):
        raise ValueError(f"Gallery requires a successful run for {task} in {run}")
    return load_crop(run, task, frame)


def gallery(groups, results, trim_task_then=False, *, font_scale=1):
    two_columns = len(groups) == 2
    card_inset = 7
    row_gap = 8 if two_columns else 5
    gallery_top = 27
    preferred_image_height = 180 if two_columns else 124
    min_image_height = 164 if two_columns else 108
    additional_frame_height = 65 if two_columns else 0
    image_offset = 34 if two_columns else 29
    title_size = (11 if two_columns else 8.4) * font_scale
    metadata_size = (8 if two_columns else 6.5) * font_scale
    text_size = (9.5 if two_columns else 7) * font_scale
    body_font = FontProperties(family="Lato", size=text_size)
    line_height = 11 if two_columns else 8
    heading_size = (9 if two_columns else 6.65) * font_scale
    headings = {"handoff": "Handoff", "goal": "Task"}
    heading_font = FontProperties(family="Lato", weight="bold", size=heading_size)
    metrics = TextToPath()
    heading_insets = {
        field: metrics.get_text_width_height_descent(heading, heading_font, ismath=False)[0] + 3
        for field, heading in headings.items()
    }
    section_gap = 3
    gutter = 8 if two_columns else 6
    w = (WIDTH - gutter * (len(groups) - 1)) / len(groups)

    row_metrics = []
    wrapped = {}
    text_heights = {}
    for cards in zip(*(group["cards"] for group in groups), strict=True):
        for card in cards:
            task = card["task"]
            instruction = json.loads((TASKS / f"{task}.json").read_text(encoding="utf-8"))["instruction"]
            if "handoff_spans" in card:
                sections = instruction_sections(instruction, card["handoff_spans"])
            else:
                sections = {}
                for field in headings:
                    excerpt = card[field]
                    if not excerpt or excerpt not in instruction:
                        raise ValueError(f"{field} is not a verbatim instruction excerpt for {task}")
                    sections[field] = excerpt[0].upper() + excerpt[1:]
            if trim_task_then:
                goal = re.sub(r"^Then\s+", "", sections["goal"])
                sections["goal"] = goal[:1].upper() + goal[1:]
            if card.get("goal_ellipsis"):
                sections["goal"] += "..."
            for field, display in sections.items():
                wrapped[task, field] = wrap(display, w - 2 * card_inset, text_size, heading_insets[field])
            text_heights[task] = (
                line_height * sum(len(wrapped[task, field]) for field in headings)
                + section_gap * (len(headings) - 1)
            )
        longest, next_longest, *_ = sorted((text_heights[card["task"]] for card in cards), reverse=True)
        content_height = max(preferred_image_height + next_longest, min_image_height + longest)
        for card in cards:
            if len(card["frames"]) > 1:
                content_height = max(content_height, preferred_image_height + additional_frame_height * (len(card["frames"]) - 1) + text_heights[card["task"]])
        row_metrics.append(image_offset + content_height + 10)

    height = gallery_top + sum(row_metrics) + row_gap * (len(row_metrics) - 1)
    fig, ax = canvas(height + 2)
    for col, group in enumerate(groups):
        x = col * (w + gutter)
        accent, tint = group["accent"], group["tint"]
        box(ax, x, 0, w, 22, tint)
        label(ax, x + 7, 5, group["group"], 10 * font_scale, "bold", accent)
        y = gallery_top
        for card, card_height in zip(group["cards"], row_metrics, strict=True):
            box(ax, x, y, w, card_height, "#FFFFFF", EDGE)
            title_width = metrics.get_text_width_height_descent(
                card["title"], FontProperties(family="Lato", weight="bold", size=title_size), ismath=False,
            )[0]
            fitted_title_size = title_size * min(1, (w - 12) / title_width) if title_width else title_size
            label(ax, x + 6, y + 5, card["title"], fitted_title_size, "bold")
            label(ax, x + 6, y + image_offset - 11, card["domain"], metadata_size, "normal", SECONDARY)
            label(ax, x + w - 6, y + image_offset - 11, card["needs"], metadata_size, "bold", accent, "right")
            image_top = y + image_offset
            available_image_height = card_height - image_offset - text_heights[card["task"]] - 10
            preferred_card_height = preferred_image_height + additional_frame_height * (len(card["frames"]) - 1)
            screenshot_height = min(preferred_card_height, available_image_height)
            box(ax, x + 3, image_top, w - 6, screenshot_height, group["image_background"])
            inner_width = w - 14
            gap = 4
            frames = []
            for frame in card["frames"]:
                crop = gallery_frame(results, card, frame)
                frames.append((crop, inner_width * crop.height / crop.width))

            available_height = screenshot_height - 8 - gap * (len(frames) - 1)
            natural_height = sum(height for _, height in frames)
            scale = min(1, available_height / natural_height)
            top = image_top + 4 + (available_height - scale * natural_height) / 2
            for crop, height in frames:
                block = height * scale
                screenshot(ax, crop, x + 7, top, inner_width, block)
                top += block + gap
            top = image_top + screenshot_height + 5
            for field, heading in headings.items():
                label(ax, x + card_inset, top, heading, heading_size, "bold", accent)
                for index, line in enumerate(wrapped[card["task"], field]):
                    inset = 0 if index else heading_insets[field]
                    size = text_size
                    if "handoff_spans" in card:
                        advance = metrics.get_text_width_height_descent(line, body_font, ismath=False)[0]
                        available = w - 2 * card_inset - inset
                        if advance > available:
                            size *= available / advance
                    label(ax, x + card_inset + inset, top, line, size)
                    top += line_height
                top += section_gap
            y += card_height + row_gap
    return fig


def save(fig, name, destination, svg):
    destination.mkdir(parents=True, exist_ok=True)
    fig.savefig(destination / f"{name}.pdf", dpi=300,
                metadata={"Creator": "generate_figures.py", "CreationDate": None})
    if svg:
        fig.savefig(svg / f"{name}.svg", dpi=300, metadata={"Date": None})
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=ROOT / "results")
    parser.add_argument("--output", type=Path, default=FIGURES)
    parser.add_argument("--svg", type=Path, help="Also export editable SVGs to this directory")
    parser.add_argument("--gallery-only", action="store_true", help="Skip the appendix crops")
    parser.add_argument("--task-gallery", action="store_true", help="Build the additional task gallery")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.svg:
        args.svg.mkdir(parents=True, exist_ok=True)
    data = json.loads((SOURCE / "layout.json").read_text())
    if args.task_gallery:
        layouts = json.loads((SOURCE / "task_gallery_layout.json").read_text())
        styles = {group["group"]: group for group in data["gallery"]}
        for name, layout in layouts.items():
            groups = [{**styles[group], "cards": cards} for group, cards in layout.items()]
            save(gallery(groups, args.results, trim_task_then=True), name, args.output / "drawings", args.svg)
        return
    save(gallery(data["gallery"], args.results, font_scale=0.94),
         "benchmark_gallery", args.output / "drawings", args.svg)
    if args.gallery_only:
        return
    for case in data["cases"]:
        for frame in case["frames"]:
            agent = frame["agent"]
            run = args.results / f"{agent}_qwen3.8-27b"
            image = load_crop(run, case["task"], frame)
            destination = args.output / "screenshots"
            destination.mkdir(parents=True, exist_ok=True)
            import fitz

            buffer = BytesIO()
            image.save(buffer, format="PNG")
            with fitz.open() as document:
                page = document.new_page(width=image.width, height=image.height)
                page.insert_image(page.rect, stream=buffer.getvalue())
                document.save(destination / f'{case["file"]}_{agent}.pdf', deflate=True)


if __name__ == "__main__":
    main()
