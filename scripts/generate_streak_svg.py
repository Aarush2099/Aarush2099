#!/usr/bin/env python3
"""Generate the combined animated contribution cards.
Usage: python generate_streak_svg.py [username] [output.svg]
"""
import copy
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

from render_readme_cards import activity_card, heatmap_card

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)


def _read_card(path):
    root = ET.parse(path).getroot()
    view_box = root.get("viewBox", "").split()
    if len(view_box) != 4:
        raise ValueError("{} has no valid viewBox".format(path))
    width, height = (int(float(value)) for value in view_box[2:])
    style = next(
        (
            element.text or ""
            for element in root
            if element.tag == "{{{}}}style".format(SVG_NS)
        ),
        "",
    )
    return root, width, height, style


def _compose_cards(output_path, heatmap_path, activity_path):
    cards = [
        _read_card(heatmap_path),
        _read_card(activity_path),
    ]
    height = sum(card[2] for card in cards)
    outer = ET.Element(
        "{{{}}}svg".format(SVG_NS),
        {
            "width": "880",
            "height": str(height),
            "viewBox": "0 0 880 {}".format(height),
        },
    )

    font_rules = []
    animation_styles = []
    seen_fonts = set()
    seen_animation_styles = set()
    y = 0
    ids = set()
    for root, width, card_height, style in cards:
        fonts = re.findall(r"@font-face\s*\{[^}]*\}", style)
        for rule in fonts:
            if rule not in seen_fonts:
                seen_fonts.add(rule)
                font_rules.append(rule)
        animation_style = re.sub(r"@font-face\s*\{[^}]*\}", "", style).strip()
        if animation_style and animation_style not in seen_animation_styles:
            seen_animation_styles.add(animation_style)
            animation_styles.append(animation_style)

        nested = ET.SubElement(
            outer,
            "{{{}}}svg".format(SVG_NS),
            {
                "x": "0",
                "y": str(y),
                "width": str(width),
                "height": str(card_height),
                "viewBox": "0 0 {} {}".format(width, card_height),
            },
        )
        for child in root:
            if child.tag == "{{{}}}style".format(SVG_NS):
                continue
            copied = copy.deepcopy(child)
            for element in copied.iter():
                identifier = element.get("id")
                if identifier is not None:
                    if identifier in ids:
                        raise ValueError(
                            "duplicate SVG id in composed cards: {}".format(identifier)
                        )
                    ids.add(identifier)
            nested.append(copied)
        y += card_height

    style = ET.SubElement(outer, "{{{}}}style".format(SVG_NS))
    style.text = "".join(font_rules + animation_styles)
    outer.remove(style)
    outer.insert(0, style)
    ET.ElementTree(outer).write(
        output_path,
        encoding="unicode",
        xml_declaration=False,
    )
    print("Wrote {}: 880x{}".format(output_path, height))


def main():
    output_path = sys.argv[2] if len(sys.argv) > 2 else "streak.svg"
    data_path = os.path.join(ROOT, "data", "contributions.json")
    with open(data_path, encoding="utf-8") as source:
        data = json.load(source)

    heatmap_card(data)
    activity_card(data)
    _compose_cards(
        output_path,
        os.path.join(ROOT, "cards", "heatmap.svg"),
        os.path.join(ROOT, "cards", "activity.svg"),
    )


if __name__ == "__main__":
    main()
