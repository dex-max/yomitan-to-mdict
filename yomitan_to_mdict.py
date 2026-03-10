#!/usr/bin/env python3
"""
Yomitan → MDict (.mdx source) Converter
========================================
Converts a Yomitan term/vocabulary dictionary (.zip) into an MDict-compatible
source file (.txt) that can be compiled into .mdx using MDict tools such as
mdict-utils or MdxBuilder.

Usage:
    python yomitan_to_mdict.py <yomitan_dict.zip> [output.txt]

Output format:
    The script produces a UTF-8 text file in the standard MDict source format:
        headword
        <HTML definition>
        <//>
        headword2
        ...

Compiling to .mdx (optional):
    pip install mdict-utils
    mdict --title "My Dictionary" --description "Converted from Yomitan" -a output.txt MyDict.mdx
"""

import json
import zipfile
import sys
import os
import re
import html
from pathlib import Path
from collections import defaultdict


# ── Yomitan structured-content renderer ──────────────────────────────────────

def render_structured_content(node) -> str:
    """Recursively render Yomitan structured-content nodes to HTML."""
    if node is None:
        return ""
    if isinstance(node, str):
        return html.escape(node)
    if isinstance(node, list):
        return "".join(render_structured_content(c) for c in node)
    if not isinstance(node, dict):
        return str(node)

    tag = node.get("tag", "")
    content = node.get("content", "")
    rendered_content = render_structured_content(content)

    # Style helpers
    data = node.get("data", {})
    style = node.get("style", {})
    style_str = _build_style(style)
    style_attr = f' style="{style_str}"' if style_str else ""

    # Map common Yomitan tags to HTML
    if tag == "div":
        return f"<div{style_attr}>{rendered_content}</div>"
    if tag == "span":
        return f"<span{style_attr}>{rendered_content}</span>"
    if tag == "ul":
        return f"<ul{style_attr}>{rendered_content}</ul>"
    if tag == "ol":
        return f"<ol{style_attr}>{rendered_content}</ol>"
    if tag == "li":
        return f"<li{style_attr}>{rendered_content}</li>"
    if tag == "table":
        return f"<table{style_attr}>{rendered_content}</table>"
    if tag == "thead":
        return f"<thead>{rendered_content}</thead>"
    if tag == "tbody":
        return f"<tbody>{rendered_content}</tbody>"
    if tag == "tr":
        return f"<tr>{rendered_content}</tr>"
    if tag in ("td", "th"):
        col_span = node.get("colSpan", "")
        row_span = node.get("rowSpan", "")
        extra = ""
        if col_span:
            extra += f' colspan="{col_span}"'
        if row_span:
            extra += f' rowspan="{row_span}"'
        return f"<{tag}{extra}{style_attr}>{rendered_content}</{tag}>"
    if tag == "br":
        return "<br/>"
    if tag == "ruby":
        return f"<ruby>{rendered_content}</ruby>"
    if tag == "rt":
        return f"<rt>{rendered_content}</rt>"
    if tag == "rp":
        return f"<rp>{rendered_content}</rp>"
    if tag == "a":
        href = node.get("href", "#")
        return f'<a href="{html.escape(href)}">{rendered_content}</a>'
    if tag == "img":
        src = node.get("path", node.get("src", ""))
        alt = node.get("alt", "")
        return f'<img src="{html.escape(src)}" alt="{html.escape(alt)}"/>'
    if tag == "details":
        summary = node.get("summary", "")
        return f"<details><summary>{html.escape(summary)}</summary>{rendered_content}</details>"

    # Fallback: just render content
    return rendered_content


def _build_style(style: dict) -> str:
    """Convert a Yomitan style dict to a CSS string."""
    css_map = {
        "fontStyle": "font-style",
        "fontWeight": "font-weight",
        "fontSize": "font-size",
        "color": "color",
        "background": "background",
        "backgroundColor": "background-color",
        "textDecorationLine": "text-decoration",
        "verticalAlign": "vertical-align",
        "textAlign": "text-align",
        "listStyleType": "list-style-type",
        "marginTop": "margin-top",
        "marginBottom": "margin-bottom",
        "paddingLeft": "padding-left",
    }
    parts = []
    for k, v in style.items():
        css_key = css_map.get(k, k)
        parts.append(f"{css_key}:{v}")
    return ";".join(parts)


# ── Definition content renderer ───────────────────────────────────────────────

def render_definition_content(content) -> str:
    """Render a single definition content item to HTML."""
    if isinstance(content, str):
        return html.escape(content)
    if isinstance(content, list):
        # Structured content list
        return render_structured_content(content)
    if isinstance(content, dict):
        t = content.get("type", "")
        if t == "structured-content":
            return render_structured_content(content.get("content", ""))
        if t == "image":
            path = content.get("path", "")
            alt = content.get("description", "")
            return f'<img src="{html.escape(path)}" alt="{html.escape(alt)}"/>'
        if t == "text":
            return html.escape(content.get("text", ""))
        # Unknown dict type — try rendering as structured content
        return render_structured_content(content)
    return str(content)


# ── Term bank parser ──────────────────────────────────────────────────────────

def parse_term_banks(zf: zipfile.ZipFile) -> list[dict]:
    """Extract and parse all term_bank_*.json files from the zip."""
    term_files = sorted(
        name for name in zf.namelist()
        if re.match(r".*term_bank_\d+\.json$", name)
    )
    if not term_files:
        raise ValueError("No term_bank_*.json files found in the zip. Is this a valid Yomitan dictionary?")

    terms = []
    for fname in term_files:
        with zf.open(fname) as f:
            data = json.load(f)
        for entry in data:
            # Yomitan term bank format (v3):
            # [term, reading, definition_tags, rule_identifiers, score,
            #  glossary_list, sequence_number, term_tags]
            if len(entry) < 6:
                continue
            terms.append({
                "term":     entry[0],
                "reading":  entry[1],
                "def_tags": entry[2],
                "rules":    entry[3],
                "score":    entry[4],
                "glossary": entry[5],
                "sequence": entry[6] if len(entry) > 6 else 0,
                "tags":     entry[7] if len(entry) > 7 else "",
            })
    return terms


def parse_index(zf: zipfile.ZipFile) -> dict:
    """Parse index.json from the zip."""
    try:
        with zf.open("index.json") as f:
            return json.load(f)
    except KeyError:
        return {}


def parse_tag_banks(zf: zipfile.ZipFile) -> dict:
    """Build a tag name → tag info mapping from tag_bank_*.json files."""
    tags = {}
    tag_files = sorted(
        name for name in zf.namelist()
        if re.match(r".*tag_bank_\d+\.json$", name)
    )
    for fname in tag_files:
        with zf.open(fname) as f:
            data = json.load(f)
        for entry in data:
            # [name, category, sort_order, notes, score]
            if entry:
                tags[entry[0]] = {
                    "category": entry[1] if len(entry) > 1 else "",
                    "notes":    entry[3] if len(entry) > 3 else entry[0],
                }
    return tags


# ── HTML builder ──────────────────────────────────────────────────────────────

def build_html(entries: list[dict], tags_info: dict) -> str:
    """Build the full HTML definition block for a group of entries."""
    parts = ['<div class="yomitan-entry">']

    for i, entry in enumerate(entries):
        reading = entry["reading"]
        term = entry["term"]

        parts.append('<div class="sense-block">')

        # Reading / furigana header (only if reading differs from term)
        if reading and reading != term:
            parts.append(
                f'<div class="reading"><ruby>{html.escape(term)}'
                f'<rt>{html.escape(reading)}</rt></ruby></div>'
            )

        # Tags
        tag_str = " ".join(filter(None, [entry.get("def_tags", ""), entry.get("tags", "")]))
        if tag_str:
            rendered_tags = []
            for t in tag_str.split():
                info = tags_info.get(t)
                title = html.escape(info["notes"]) if info else html.escape(t)
                rendered_tags.append(f'<span class="tag" title="{title}">{html.escape(t)}</span>')
            parts.append('<div class="tags">' + " ".join(rendered_tags) + "</div>")

        # Glossary items
        glossary = entry["glossary"]
        if not isinstance(glossary, list):
            glossary = [glossary]

        if len(glossary) == 1:
            parts.append('<div class="gloss-single">' + render_definition_content(glossary[0]) + "</div>")
        else:
            parts.append("<ol>")
            for item in glossary:
                parts.append("<li>" + render_definition_content(item) + "</li>")
            parts.append("</ol>")

        parts.append("</div>")  # sense-block

    parts.append("</div>")  # yomitan-entry
    return "\n".join(parts)


# ── Main converter ────────────────────────────────────────────────────────────

def convert(zip_path: str, out_path: str):
    print(f"Opening {zip_path} …")
    with zipfile.ZipFile(zip_path, "r") as zf:
        index = parse_index(zf)
        print(f"  Dictionary: {index.get('title', 'Unknown')} (format v{index.get('format', '?')})")

        tags_info = parse_tag_banks(zf)
        print(f"  Loaded {len(tags_info)} tags")

        terms = parse_term_banks(zf)
        print(f"  Loaded {len(terms)} term entries")

    if not terms:
        print("No terms found — aborting.")
        sys.exit(1)

    # Group entries by (term, reading) so each headword gets one definition block
    grouped: dict[tuple, list] = defaultdict(list)
    for t in terms:
        key = (t["term"], t["reading"])
        grouped[key].append(t)

    print(f"  {len(grouped)} unique headwords")
    print(f"Writing MDict source to {out_path} …")

    written = 0
    with open(out_path, "w", encoding="utf-8") as out:
        for (term, reading), entries in grouped.items():
            if not term:
                continue

            html_def = build_html(entries, tags_info)

            # Primary headword
            out.write(term + "\n")
            out.write(html_def + "\n")
            out.write("</>\n")

            # If reading differs, add a redirect entry so users can look up by kana
            if reading and reading != term:
                out.write(reading + "\n")
                out.write(f'@@@LINK={term}\n')
                out.write("</>\n")

            written += 1

    print(f"Done! Wrote {written} headwords to {out_path}")
    print()
    print("To compile to .mdx, install mdict-utils and run:")
    title = index.get("title", "MyDictionary").replace(" ", "_")
    print(f"  pip install mdict-utils")
    print(f'  mdict --title "{index.get("title", "MyDictionary")}" -a "{out_path}" "{title}.mdx"')


# ── Entry point ───────────────────────────────────────────────────────────────

def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(0)

    zip_path = sys.argv[1]
    if not os.path.isfile(zip_path):
        print(f"Error: file not found: {zip_path}")
        sys.exit(1)

    default_out = Path(zip_path).stem + "_mdict.txt"
    out_path = sys.argv[2] if len(sys.argv) > 2 else default_out

    convert(zip_path, out_path)


if __name__ == "__main__":
    main()
