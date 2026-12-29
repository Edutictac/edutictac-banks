import html
import re
import unicodedata

UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
LANGUAGES = {"es": "es", "ca": "ca", "va": "ca", "en": "en"}
NON_FREE = re.compile(r"(?<![A-Za-z])(?:nc|nd)(?![A-Za-z])|non[- ]?commercial|no derivatives", re.I)


def plain(value) -> str:
    """Texto sin etiquetas HTML ni entidades, con espacios normalizados. Las etiquetas escapadas (`&lt;img …&gt;`) vuelven
    a serlo al quitar las entidades, así que se quitan después; de una sin cerrar solo se quita el `<`."""
    text = html.unescape(re.sub(r"<[a-z/!?][^<>]*>", " ", str(value or ""), flags=re.I))
    text = re.sub(r"<(?=[a-z/!?])", "", re.sub(r"</?[a-z!?][^<>]*>", " ", text, flags=re.I), flags=re.I)
    return re.sub(r"\s+", " ", text).strip()


def numeric_id(identifier: str, maximum: int = 10 ** 12) -> int:
    """Identificador numérico del cliente. `isdigit` no basta: acepta «²», que `int` rechaza con una excepción."""
    from .errors import BankError
    if not re.fullmatch(r"[0-9]{1,15}", identifier) or not 0 < int(identifier) <= maximum:
        raise BankError(422, "bank_invalid_id")
    return int(identifier)


def web_url(value, default: str) -> str:
    """El enlace si es http(s) y cabe en un atributo HTML; si no (`javascript:`…), `default`."""
    text = str(value or "").strip()
    return text if re.fullmatch(r"https?://[^\s\"<>]+", text, re.I) else default


def fold(text: str) -> str:
    """Minúsculas sin tildes ni espacios repetidos (para comparar palabras en castellano y valenciano)."""
    base = unicodedata.normalize("NFKD", (text or "").strip().lower())
    return re.sub(r"\s+", " ", "".join(c for c in base if not unicodedata.combining(c)))


def language(value: str) -> str:
    return LANGUAGES.get((value or "").strip().lower(), "es")


def clean_query(query: str) -> str:
    """Consulta de 1 a 80 caracteres; si no, error `bank_query` (422)."""
    from .errors import BankError
    text = (query or "").strip()
    if not text or len(text) > 80:
        raise BankError(422, "bank_query")
    return text
