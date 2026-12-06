import fnmatch
from typing import Dict, List

import lxml.cssselect
import lxml.etree
from lxml.etree import _Element as Element

from .general import check_text_points, normalize_text

_libconf_namespaces = [("oor", "http://openoffice.org/2001/registry")]
_libconf_ns_mapping = dict(_libconf_namespaces)
_setup_locale_selector = lxml.cssselect.CSSSelector('item[oor|path$=L10N]>prop[oor|name=ooSetupSystemLocale]>value',
                                                    namespaces=_libconf_ns_mapping)
_locale_selector = lxml.cssselect.CSSSelector('item[oor|path$=L10N]>prop[oor|name=ooLocale]>value',
                                              namespaces=_libconf_ns_mapping)


def check_libre_locale(config_file: str, rules: Dict[str, List[str]]) -> float:
    config: Element = lxml.etree.parse(config_file).getroot()
    setup_locale_setting: List[Element] = _setup_locale_selector(config)
    locale_setting: List[Element] = _locale_selector(config)

    setup_locale_setting: str = setup_locale_setting[0].text \
        if len(setup_locale_setting) > 0 \
        else locale_setting[0].text

    return float(any(fnmatch.fnmatchcase(setup_locale_setting, ptn) \
                     for ptn in rules["locale_set"]
                     )
                 )


import zipfile
import re
from html import unescape


def check_docx_text_points(result, rule):
    """Check visible paragraph text stored in a DOCX document."""
    try:
        with zipfile.ZipFile(result, "r") as docx:
            document_xml = docx.read("word/document.xml").decode("utf-8")

        if "caption_after_image" in rule:
            from xml.etree import ElementTree as ET
            ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
            root = ET.fromstring(document_xml)
            drawings = root.findall(".//w:drawing", ns)
            drawing = drawings[int(rule["caption_after_image"])]
            parents = {child: parent for parent in root.iter() for child in parent}
            paragraph = drawing
            while paragraph.tag != "{" + ns["w"] + "}p":
                paragraph = parents[paragraph]
            # A caption can share the image paragraph after a line break.
            nodes = list(paragraph.iter())
            tail = nodes[nodes.index(drawing) + len(list(drawing.iter())):]
            text_tag = "{" + ns["w"] + "}t"
            caption = "".join(n.text or "" for n in tail if n.tag == text_tag)
            if caption.strip():
                if not any(n.tag == "{" + ns["w"] + "}br" for n in tail):
                    return 0.0
            else:
                siblings = list(parents[paragraph])
                for candidate in siblings[siblings.index(paragraph) + 1:]:
                    if candidate.tag != paragraph.tag or candidate.find(".//w:drawing", ns) is not None:
                        return 0.0
                    caption = "".join(n.text or "" for n in candidate.iter(text_tag))
                    if caption.strip():
                        break
            prefix = rule.get("caption_prefix")
            if prefix and not normalize_text(caption).startswith(normalize_text(prefix)):
                return 0.0
            return check_text_points(caption, rule)

        if rule.get("same_paragraph"):
            paragraphs = []
            for paragraph_xml in re.findall(
                r"<w:p\b[^>]*>.*?</w:p>", document_xml, re.DOTALL
            ):
                paragraph_text = " ".join(
                    unescape(text)
                    for text in re.findall(
                        r"<w:t(?:\s[^>]*)?>(.*?)</w:t>",
                        paragraph_xml,
                        re.DOTALL,
                    )
                )
                if paragraph_text.strip():
                    paragraphs.append(paragraph_text)
            return max(
                (check_text_points(paragraph, rule) for paragraph in paragraphs),
                default=0.0,
            )

        visible_text = " ".join(
            unescape(text)
            for text in re.findall(r"<w:t(?:\s[^>]*)?>(.*?)</w:t>", document_xml, re.DOTALL)
        )
        return check_text_points(visible_text, rule)
    except Exception as e:
        print("Evaluator error:", e)
        return 0.0


def check_docx_image_alt_text(result, rule):
    """
    Check DOCX image alternative text.

    DOCX stores image descriptions in:
    word/document.xml

    Example:
        <wp:docPr descr="A dog playing in a park"/>
    """

    keywords = rule.get("keywords", [])

    try:
        with zipfile.ZipFile(result, "r") as docx:

            document_xml = (
                docx
                .read("word/document.xml")
                .decode("utf-8")
            )

        # Keep one entry per image, including images whose description is
        # missing.  This lets tasks opt into checking a specific target image
        # instead of satisfying the rule with text attached to another image.
        image_tags = re.findall(r'<wp:docPr\b[^>]*>', document_xml)
        descriptions = []
        for tag in image_tags:
            match = re.search(r'descr="([^"]*)"', tag)
            descriptions.append(unescape(match.group(1)) if match else "")

        print("Found descriptions:", descriptions)

        if not descriptions:
            return 0.0

        expected_image_count = rule.get("expected_image_count")
        if expected_image_count is not None and len(descriptions) != int(expected_image_count):
            return 0.0

        image_index = rule.get("image_index")
        if image_index is not None:
            try:
                alt_text = descriptions[int(image_index)]
            except (IndexError, TypeError, ValueError):
                return 0.0
            return check_text_points(alt_text, rule)

        alt_text = " ".join(descriptions)
        return check_text_points(alt_text, rule)

    except Exception as e:
        print("Evaluator error:", e)
        return 0.0
