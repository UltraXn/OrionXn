#!/usr/bin/env bash
# ====================================================================
# 🛡️ SCRIPT DE RESPALDO INTEGRAL DEL SEGUNDO CEREBRO (ORIONXN V2.0)
# Respalda Vault Obsidian, Base Vectorial, Memorias SQLite y Estado DMS
# ====================================================================

set -e

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKUP_DIR="${BACKUP_DIR:-$DIR/backups_brain}"
mkdir -p "$BACKUP_DIR"

TIMESTAMP=$(date +"%Y%m%d_%H%M%S")
ARCHIVE_FILE="$BACKUP_DIR/brain_backup_${TIMESTAMP}.tar.gz"

echo "📦 Iniciando respaldo de OrionXn Brain..."

# Directorios a respaldar
TARGETS=()
[ -d "$DIR/Vault" ] && TARGETS+=("$DIR/Vault")
[ -d "$DIR/data" ] && TARGETS+=("$DIR/data")
[ -f "$DIR/hermes_memory.db" ] && TARGETS+=("$DIR/hermes_memory.db")
[ -d "/root/Vault" ] && TARGETS+=("/root/Vault")
[ -d "/root/data" ] && TARGETS+=("/root/data")

if [ ${#TARGETS[@]} -eq 0 ]; then
    echo "⚠️ No se encontraron directorios de datos para respaldar."
    exit 1
fi

tar -czf "$ARCHIVE_FILE" "${TARGETS[@]}" 2>/dev/null || tar -czf "$ARCHIVE_FILE" -C "$DIR" Vault data

if [ $? -eq 0 ]; then
    SIZE=$(du -h "$ARCHIVE_FILE" | cut -f1)
    CHECKSUM=$(sha256sum "$ARCHIVE_FILE" | cut -d' ' -f1)
    echo "✅ Respaldo generado con éxito: $ARCHIVE_FILE ($SIZE)"
    echo "🔑 SHA256: $CHECKSUM"
    
    # Mantener solo los últimos 7 respaldos para ahorrar espacio
    ls -tp "$BACKUP_DIR"/brain_backup_*.tar.gz | grep -v '/$' | tail -n +8 | xargs -I {} rm -- {} 2>/dev/null || true
    echo "🧹 Rotación completada (Últimos 7 respaldos conservados)."
else
    echo "❌ Error creando respaldo."
    exit 1
fi
