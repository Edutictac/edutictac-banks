#!/usr/bin/env bash
# Copia edutictac_banks/ al destino indicado. Uso: sync-banks.sh <directorio-destino> [ruta-al-paquete]
# El destino queda como <directorio-destino>/edutictac_banks/ (con VERSION.txt del commit de origen).
set -euo pipefail
DEST="${1:?directorio destino}"
SRC="${2:-$(cd "$(dirname "$0")/.." && pwd)}"
PACKAGE="$SRC/edutictac_banks"
TARGET="$DEST/edutictac_banks"
ORIGIN=$(realpath -m -- "$PACKAGE")
OUTPUT=$(realpath -m -- "$TARGET")
if [[ ! -f "$PACKAGE/__init__.py" || -L "$PACKAGE" || "$ORIGIN/" == "$OUTPUT/"* || "$OUTPUT/" == "$ORIGIN/"* ]]; then
    echo "El paquete de origen no es válido o se solapa con el destino." >&2
    exit 1
fi

# Preparar la copia completa antes de sustituir la anterior.
mkdir -p -- "$DEST"
STAGE=$(mktemp -d -- "$DEST/.sync-banks.XXXXXXXX")
trap 'if [[ ! -e "$STAGE/previous" && ! -L "$STAGE/previous" ]]; then rm -rf -- "$STAGE"; fi' EXIT
cp -R -- "$PACKAGE" "$STAGE/new"
find "$STAGE/new" -name __pycache__ -type d -prune -exec rm -rf -- {} +
REV=$(git -C "$SRC" rev-parse --short HEAD 2>/dev/null || echo "sin referencia Git")
rm -f -- "$STAGE/new/VERSION.txt"
echo "copiado de edutictac-banks $REV; no editar aquí (el paquete es la fuente)" > "$STAGE/new/VERSION.txt"

if [[ -e "$TARGET" || -L "$TARGET" ]]; then
    mv -- "$TARGET" "$STAGE/previous"
fi
if ! mv -T -- "$STAGE/new" "$TARGET"; then
    if [[ -e "$STAGE/previous" || -L "$STAGE/previous" ]]; then
        mv -T -- "$STAGE/previous" "$TARGET"
    fi
    exit 1
fi
rm -rf -- "$STAGE/previous"
