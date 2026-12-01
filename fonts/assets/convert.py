"""Build quadratic outlines from typst-assets at revision 94dcb99.

Run with fonttools 4.69.1 and the upstream files/fonts directory as argument.
The original cmap, metrics, glyph order, and OpenType layout tables are kept.
"""

import sys
from pathlib import Path

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.cu2quPen import Cu2QuPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont


def convert(source, destination):
    font = TTFont(source, recalcTimestamp=False)
    glyph_set = font.getGlyphSet()
    glyphs = {}
    for name in font.getGlyphOrder():
        pen = TTGlyphPen(glyph_set)
        glyph_set[name].draw(Cu2QuPen(pen, max_err=0.5, reverse_direction=True))
        glyphs[name] = pen.glyph()
    del font["CFF "]
    if "prep" in font:
        del font["prep"]
    font.sfntVersion = "\x00\x01\x00\x00"
    builder = FontBuilder(font=font)
    builder.isTTF = True
    builder.setupMaxp()
    builder.setupGlyf(glyphs)
    if source.name == "NewCMMath-Regular.otf":
        for record in font["name"].names:
            if record.nameID in (1, 3, 4, 6, 16):
                name = "Typst CM Math"
                if record.nameID == 6:
                    name = "TypstCMMath-Regular"
                elif record.nameID in (3, 4):
                    name += " Regular"
                record.string = name.encode(record.getEncoding())
    font.save(destination)


if __name__ == "__main__":
    for style in ["Regular", "Bold", "Italic", "BoldItalic"]:
        name = f"LibertinusSerif-{style}"
        convert(Path(sys.argv[1], name + ".otf"), Path(__file__).with_name(name + ".ttf"))
    convert(Path(sys.argv[1], "NewCMMath-Regular.otf"), Path(__file__).with_name("TypstCMMath-Regular.ttf"))
