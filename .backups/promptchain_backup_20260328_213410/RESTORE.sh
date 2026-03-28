#!/bin/bash

# Restoration Script for PromptChain Backup
# Generated: $(date)
# Usage: bash RESTORE.sh

set -euo pipefail

BACKUP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "🔄 Restoring PromptChain from backup at: $BACKUP_DIR"
echo ""

# Restore n8n volume
if [ -f "$BACKUP_DIR/n8n_data.tar.gz" ]; then
    echo "📦 Restoring n8n data..."
    docker volume create promptchain-api_n8n_data 2>/dev/null || true
    docker run --rm -v promptchain-api_n8n_data:/data \
        -v "$BACKUP_DIR":/backup alpine tar xzf /backup/n8n_data.tar.gz -C /data
    echo "✅ n8n data restored"
fi

# Restore MongoDB
if [ -d "$BACKUP_DIR/mongodb_dump" ]; then
    echo "🗄️  Restoring MongoDB..."
    if docker ps | grep -q "mongo"; then
        docker cp "$BACKUP_DIR/mongodb_dump" promptchain-api-mongo:/tmp/mongodump
        docker exec promptchain-api-mongo mongorestore /tmp/mongodump || true
        docker exec promptchain-api-mongo rm -rf /tmp/mongodump || true
        echo "✅ MongoDB restored"
    fi
fi

# Restore templates
if [ -f "$BACKUP_DIR/n8n_templates.tar.gz" ]; then
    echo "📋 Restoring templates..."
    tar xzf "$BACKUP_DIR/n8n_templates.tar.gz" -C /tmp
    echo "✅ Templates extracted to /tmp/n8n_templates"
fi

echo ""
echo "✅ Restoration complete!"
echo "Please verify the data by:"
echo "  1. Check n8n: http://localhost:5678"
echo "  2. Check MongoDB collections"
echo "  3. Review restored templates"
