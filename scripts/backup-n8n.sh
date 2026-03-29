#!/bin/bash

################################################################################
# n8n & PromptChain Automated Backup Script
# Purpose: Backup n8n data, MongoDB data, and generate restoration scripts
# Usage: ./backup-n8n.sh [--restore] [--schedule]
################################################################################

set -euo pipefail

# Configuration
BACKUP_DIR="${BACKUP_DIR:-.backups}"
PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
BACKUP_NAME="promptchain_backup_${TIMESTAMP}"
BACKUP_PATH="${BACKUP_DIR}/${BACKUP_NAME}"

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

################################################################################
# Helper Functions
################################################################################

log_info() {
    echo -e "${BLUE}ℹ️  $1${NC}"
}

log_success() {
    echo -e "${GREEN}✅ $1${NC}"
}

log_warning() {
    echo -e "${YELLOW}⚠️  $1${NC}"
}

log_error() {
    echo -e "${RED}❌ $1${NC}"
}

################################################################################
# Backup Functions
################################################################################

backup_n8n_volume() {
    log_info "Backing up n8n data volume..."
    
    local volume_name="promptchain-api_n8n_data"
    local backup_file="${BACKUP_PATH}/n8n_data.tar.gz"
    
    if ! docker volume inspect "$volume_name" &>/dev/null; then
        log_warning "n8n volume not found: $volume_name"
        return 1
    fi
    
    mkdir -p "$BACKUP_PATH"
    
    docker run --rm \
        -v "$volume_name":/data \
        -v "$(cd "$BACKUP_PATH" && pwd)":/backup \
        alpine tar czf /backup/n8n_data.tar.gz -C /data .
    
    log_success "n8n data backed up to: $backup_file"
    echo "$backup_file"
}

backup_mongodb() {
    log_info "Backing up MongoDB..."
    
    local backup_file="${BACKUP_PATH}/mongodb_dump"
    
    # Check if MongoDB is running
    if ! docker ps | grep -q "mongo"; then
        log_warning "MongoDB container not found, skipping MongoDB backup"
        return 1
    fi
    
    mkdir -p "$BACKUP_PATH"
    
    docker exec promptchain-api-mongo mongodump --out=/tmp/mongodump_temp 2>/dev/null || {
        log_warning "MongoDB backup failed or not available"
        return 1
    }
    
    docker cp promptchain-api-mongo:/tmp/mongodump_temp "${backup_file}" 2>/dev/null || {
        log_warning "Could not copy MongoDB dump"
        return 1
    }
    
    docker exec promptchain-api-mongo rm -rf /tmp/mongodump_temp 2>/dev/null || true
    
    log_success "MongoDB backed up to: $backup_file"
    echo "$backup_file"
}

backup_n8n_templates() {
    log_info "Copying n8n templates to backup..."
    
    local templates_src="${PROJECT_ROOT}/src/n8n_templates"
    local backup_file="${BACKUP_PATH}/n8n_templates.tar.gz"
    
    if [ ! -d "$templates_src" ]; then
        log_warning "Templates directory not found: $templates_src"
        return 1
    fi
    
    mkdir -p "$BACKUP_PATH"
    
    tar czf "$backup_file" -C "$(dirname "$templates_src")" "$(basename "$templates_src")"
    
    log_success "n8n templates backed up to: $backup_file"
    echo "$backup_file"
}

backup_config_files() {
    log_info "Backing up configuration files..."
    
    mkdir -p "$BACKUP_PATH"
    
    # Backup docker-compose and nginx configs
    local files=(
        "docker-compose.yml"
        "nginx-n8n.conf"
        ".env"
    )
    
    for file in "${files[@]}"; do
        if [ -f "${PROJECT_ROOT}/$file" ]; then
            cp "${PROJECT_ROOT}/$file" "${BACKUP_PATH}/"
            log_success "Backed up: $file"
        fi
    done
}

################################################################################
# Restore Functions
################################################################################

restore_n8n_volume() {
    log_info "Restoring n8n data volume from backup..."
    
    local volume_name="promptchain-api_n8n_data"
    local backup_file="$1"
    
    if [ ! -f "$backup_file" ]; then
        log_error "Backup file not found: $backup_file"
        return 1
    fi
    
    # Ensure volume exists
    docker volume create "$volume_name" 2>/dev/null || true
    
    # Extract backup to volume
    docker run --rm \
        -v "$volume_name":/data \
        -v "$(dirname "$backup_file")":/backup \
        alpine tar xzf "/backup/$(basename "$backup_file")" -C /data
    
    log_success "n8n data restored from: $backup_file"
}

restore_n8n_templates() {
    log_info "Restoring n8n templates from backup..."
    
    local backup_file="$1"
    
    if [ ! -f "$backup_file" ]; then
        log_error "Backup file not found: $backup_file"
        return 1
    fi
    
    tar xzf "$backup_file" -C "${PROJECT_ROOT}"
    
    log_success "n8n templates restored"
}

restore_mongodb() {
    log_info "Restoring MongoDB from backup..."
    
    local backup_dir="$1"
    
    if [ ! -d "$backup_dir" ]; then
        log_error "Backup directory not found: $backup_dir"
        return 1
    fi
    
    if ! docker ps | grep -q "mongo"; then
        log_error "MongoDB container not running"
        return 1
    fi
    
    docker cp "$backup_dir" promptchain-api-mongo:/tmp/mongodump_restore
    
    docker exec promptchain-api-mongo mongorestore /tmp/mongodump_restore
    docker exec promptchain-api-mongo rm -rf /tmp/mongodump_restore
    
    log_success "MongoDB restored from: $backup_dir"
}

################################################################################
# Utility Functions
################################################################################

list_backups() {
    log_info "Available backups in $BACKUP_DIR:"
    
    if [ ! -d "$BACKUP_DIR" ]; then
        log_warning "No backups found"
        return 1
    fi
    
    ls -ldhS "$BACKUP_DIR"/promptchain_backup_* 2>/dev/null | awk '{print $NF}' | while read backup; do
        local size=$(du -sh "$backup" | cut -f1)
        local timestamp=$(basename "$backup" | sed 's/promptchain_backup_//')
        echo "  📦 $timestamp ($size)"
    done
}

create_restore_script() {
    log_info "Creating restoration script..."
    
    local restore_script="${BACKUP_PATH}/RESTORE.sh"
    
    cat > "$restore_script" << 'RESTORE_EOF'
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
RESTORE_EOF
    
    chmod +x "$restore_script"
    log_success "Restoration script created: $restore_script"
}

################################################################################
# Scheduling Functions
################################################################################

setup_cron_backup() {
    log_info "Setting up automated daily backup..."
    
    local script_path="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/$(basename "${BASH_SOURCE[0]}")"
    local cron_job="0 2 * * * cd ${PROJECT_ROOT} && bash ${script_path} >> /tmp/promptchain_backup.log 2>&1"
    
    # Check if cron job already exists
    if crontab -l 2>/dev/null | grep -q "$script_path"; then
        log_warning "Cron job already exists"
        return 0
    fi
    
    # Add cron job
    (crontab -l 2>/dev/null || echo "") | grep -v "promptchain_backup" | crontab -
    (crontab -l 2>/dev/null || echo ""; echo "$cron_job") | crontab -
    
    log_success "Daily backup scheduled at 2:00 AM"
    log_info "Log file: /tmp/promptchain_backup.log"
}

cleanup_old_backups() {
    log_info "Cleaning up backups older than 30 days..."
    
    if [ ! -d "$BACKUP_DIR" ]; then
        return 0
    fi
    
    find "$BACKUP_DIR" -type d -name "promptchain_backup_*" -mtime +30 -exec rm -rf {} \; 2>/dev/null || true
    
    log_success "Old backups cleaned up"
}

################################################################################
# Main Function
################################################################################

main() {
    echo ""
    echo "╔════════════════════════════════════════════════════════════╗"
    echo "║        n8n & PromptChain Automated Backup Utility          ║"
    echo "╚════════════════════════════════════════════════════════════╝"
    echo ""
    
    local action="${1:---backup}"
    
    case "$action" in
        --backup)
            log_info "Starting full backup..."
            mkdir -p "$BACKUP_PATH"
            
            backup_n8n_volume || true
            backup_mongodb || true
            backup_n8n_templates || true
            backup_config_files
            create_restore_script
            cleanup_old_backups
            
            log_success "Backup complete: $BACKUP_PATH"
            echo ""
            du -sh "$BACKUP_PATH"
            ;;
            
        --restore)
            if [ -z "${2:-}" ]; then
                log_error "Please specify backup directory: --restore /path/to/backup"
                exit 1
            fi
            
            if [ ! -d "$2" ]; then
                log_error "Backup directory not found: $2"
                exit 1
            fi
            
            log_warning "⚠️  This will restore data from: $2"
            read -p "Are you sure? (yes/no): " confirm
            
            if [ "$confirm" = "yes" ]; then
                restore_n8n_volume "$2/n8n_data.tar.gz" || true
                restore_n8n_templates "$2/n8n_templates.tar.gz" || true
                restore_mongodb "$2/mongodb_dump" || true
                log_success "Restoration complete"
            fi
            ;;
            
        --list)
            list_backups
            ;;
            
        --schedule)
            setup_cron_backup
            ;;
            
        --help|*)
            cat << HELP_EOF
Usage: $0 [COMMAND]

Commands:
  --backup              Create full backup (default)
  --restore <path>      Restore from backup directory
  --list               List all available backups
  --schedule           Setup automated daily backups via cron
  --help               Show this help message

Environment Variables:
  BACKUP_DIR            Directory for backups (default: .backups)

Examples:
  # Create backup
  $0 --backup
  
  # List backups
  $0 --list
  
  # Restore from specific backup
  $0 --restore .backups/promptchain_backup_20250328_210000
  
  # Setup daily backups at 2 AM
  $0 --schedule

HELP_EOF
            ;;
    esac
    
    echo ""
}

# Run main function
main "$@"
