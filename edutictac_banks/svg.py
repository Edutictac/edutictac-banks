"""Saneado de SVG por lista blanca: solo formas y degradados, sin scripts, estilos, enlaces ni referencias externas."""
import re
import xml.etree.ElementTree as ET

from .errors import BankError

MAX_SVG = 300 * 1024
MAX_DEPTH = 100  # el saneado y la escritura son recursivos
MAX_CSS_CHECKS = 2_000_000  # reglas y declaraciones por nodos con clase, entre todas las hojas de estilo
SVG_NS = "http://www.w3.org/2000/svg"
SVG_TAGS = {"svg", "g", "path", "circle", "ellipse", "rect", "line", "polyline", "polygon", "defs", "clipPath", "mask",
            "linearGradient", "radialGradient", "stop", "title", "desc"}
SVG_ATTRS = {"xmlns", "viewBox", "width", "height", "d", "fill", "stroke", "stroke-width", "stroke-linecap",
             "stroke-linejoin", "stroke-miterlimit", "stroke-dasharray", "stroke-dashoffset", "stroke-opacity", "fill-opacity", "fill-rule", "clip-rule", "opacity",
             "transform", "cx", "cy", "r", "rx", "ry", "x", "y", "x1", "y1", "x2", "y2", "points", "id", "clip-path", "mask",
             "offset", "stop-color", "stop-opacity", "gradientUnits", "gradientTransform", "clipPathUnits", "maskUnits",
             "preserveAspectRatio", "color", "role", "aria-hidden", "focusable", "vector-effect"}

# Los atributos de presentación son CSS: `u\72l(...)` o `image-set("...")` también cargan recursos externos.
FUNCTIONS = {"url", "rgb", "rgba", "hsl", "hsla", "matrix", "translate", "scale", "rotate", "skewx", "skewy"}


def function_names(value: str) -> list[str]:
    """Nombre que precede a cada paréntesis (en tiempo lineal: el valor puede medir 300 KB)."""
    return [re.split(r"[^\w-]", piece.rstrip())[-1] for piece in value.split("(")[:-1]]


CLASS_NAMES = re.compile(r"\s*+(?:\.[\w-]++\s*+,?\s*+)++")  # cuantificadores posesivos: sin retroceso exponencial


def class_rules(css: str) -> list[tuple[str, str]]:
    """Pares (selectores, declaraciones) de una hoja que solo tiene reglas por clase; cualquier otra cosa es un error."""
    *blocks, rest = css.split("}")
    parts = [block.split("{") for block in blocks]
    if rest.strip() or any(len(part) != 2 or not CLASS_NAMES.fullmatch(part[0]) for part in parts):
        raise BankError(502, "bank_invalid_image")  # reglas que no sabemos traducir
    return [(names, body) for names, body in parts]


class NoDoctype(ET.TreeBuilder):
    """El propio analizador avisa del DOCTYPE, esté donde esté y en cualquier codificación: sin él no hay entidades."""

    def doctype(self, name, pubid, system):
        raise BankError(502, "bank_invalid_image")


def parse_svg(data: bytes) -> ET.Element:
    try:
        root = ET.fromstring(data, parser=ET.XMLParser(target=NoDoctype()))
    except (ET.ParseError, ValueError, LookupError) as exc:  # ValueError y LookupError: codificación no admitida
        raise BankError(502, "bank_invalid_image") from exc
    level, depth = [root], 0
    while level:
        level, depth = [child for node in level for child in node], depth + 1
        if depth > MAX_DEPTH:
            raise BankError(502, "bank_invalid_image")
    return root


def flatten_svg(data: bytes) -> bytes:
    """Convierte las reglas CSS por clase (`.st0{fill:#fff}`) en atributos y quita `class` y `overflow`, que el saneado
    no admite. Solo prepara la entrada: el resultado debe pasar siempre por `sanitize_svg`."""
    if len(data) > MAX_SVG or b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise BankError(502, "bank_invalid_image")
    root = parse_svg(data)
    rules: list[tuple[set[str], dict[str, str]]] = []
    for parent in list(root.iter()):
        for child in list(parent):
            if child.tag == f"{{{SVG_NS}}}style":
                for names, body in class_rules(child.text or ""):
                    values = dict(part.split(":", 1) for part in body.split(";") if ":" in part)
                    rules.append((set(re.findall(r"[\w-]+", names)), {k.strip(): v.strip() for k, v in values.items()}))
                parent.remove(child)
    cost = sum(1 + len(values) for _, values in rules)
    if cost * sum("class" in node.attrib for node in root.iter()) > MAX_CSS_CHECKS:
        raise BankError(502, "bank_invalid_image")
    for node in root.iter():
        classes = set((node.attrib.pop("class", "") or "").split())
        node.attrib.pop("overflow", None)
        if not classes:
            continue
        for names, values in rules:
            if names & classes:
                node.attrib.update(values)
    ET.register_namespace("", SVG_NS)
    return ET.tostring(root, encoding="utf-8", xml_declaration=False)


def sanitize_svg(data: bytes) -> bytes:
    """SVG de llista blanca: només formes i degradats, sense scripts, estils, enllaços ni referències externes."""
    if len(data) > MAX_SVG or b"<!" in data.replace(b"<!--", b"")[:4096] or b"<?xml-stylesheet" in data:
        raise BankError(502, "bank_invalid_image")
    root = parse_svg(data)

    def clean(node, top=False):
        tag = node.tag.split("}", 1)[-1] if isinstance(node.tag, str) else ""
        if tag not in SVG_TAGS or (node.tag.startswith("{") and not node.tag.startswith("{" + SVG_NS + "}")):
            raise BankError(502, "bank_invalid_image")
        if top and tag != "svg":
            raise BankError(502, "bank_invalid_image")
        for name, value in list(node.attrib.items()):
            local = name.split("}", 1)[-1]
            lowered = value.lower()
            if (name.startswith("{") and local not in ("space",)) or local not in SVG_ATTRS or local.lower().startswith("on"):
                raise BankError(502, "bank_invalid_image")
            if "javascript:" in lowered or "data:" in lowered or ("url(" in lowered and not re.fullmatch(r"url\(#[\w.-]+\)", value.strip())):
                raise BankError(502, "bank_invalid_image")
            if local != "id" and ("\\" in value or any(name not in FUNCTIONS for name in function_names(lowered))):
                raise BankError(502, "bank_invalid_image")
        if node.text and node.text.strip() and tag not in ("title", "desc"):
            raise BankError(502, "bank_invalid_image")
        for child in list(node):
            clean(child)

    clean(root, top=True)
    ET.register_namespace("", SVG_NS)
    return ET.tostring(root, encoding="utf-8", xml_declaration=False)
