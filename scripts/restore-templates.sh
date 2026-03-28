#!/bin/bash

################################################################################
# n8n Templates Restoration Script
# Purpose: Import n8n workflow templates from backup into n8n instance
# This ensures templates are always available even if n8n volume is reset
################################################################################

set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEMPLATES_DIR="${PROJECT_ROOT}/src/n8n_templates"
N8N_HOST="${N8N_HOST:-http://localhost:5678}"
N8N_API_KEY="${N8N_API_KEY:-}"

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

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
# Check Prerequisites
################################################################################

check_n8n_running() {
    log_info "Checking if n8n is running at $N8N_HOST..."
    
    if ! curl -s "${N8N_HOST}/api/v1/health" >/dev/null 2>&1; then
        log_error "n8n is not running at $N8N_HOST"
        log_info "Please start n8n first: docker-compose up -d n8n"
        return 1
    fi
    
    log_success "n8n is running"
}

check_templates_exist() {
    log_info "Checking if templates exist at $TEMPLATES_DIR..."
    
    if [ ! -d "$TEMPLATES_DIR" ]; then
        log_error "Templates directory not found: $TEMPLATES_DIR"
        return 1
    fi
    
    local template_count=$(find "$TEMPLATES_DIR" -name "*.json" -type f | wc -l)
    
    if [ "$template_count" -eq 0 ]; then
        log_error "No templates found in $TEMPLATES_DIR"
        return 1
    fi
    
    log_success "Found $template_count workflow templates"
}

################################################################################
# Template Import/Copy Functions
################################################################################

copy_templates_to_n8n_volume() {
    log_info "Copying templates to n8n volume..."
    
    local volume_name="promptchain-api_n8n_data"
    local n8n_templates_dir="/home/node/.n8n/workflows"
    
    # Ensure volume exists
    if ! docker volume inspect "$volume_name" &>/dev/null; then
        log_warning "Volume $volume_name doesn't exist, creating..."
        docker volume create "$volume_name"
    fi
    
    # Copy templates into n8n volume
    docker run --rm \
        -v "$volume_name":/n8n_data \
        -v "$TEMPLATES_DIR":/templates \
        alpine sh -c "
            mkdir -p /n8n_data/workflows
            cp -r /templates/* /n8n_data/workflows/ 2>/dev/null || true
            echo 'Templates copied'
        "
    
    log_success "Templates copied to n8n volume"
}

list_templates() {
    log_info "Available templates:"
    echo ""
    
    for channel_dir in "$TEMPLATES_DIR"/*; do
        if [ -d "$channel_dir" ] && [ "$(basename "$channel_dir")" != "metadata" ]; then
            local channel=$(basename "$channel_dir")
            echo "  📱 $channel"
            
            for template_file in "$channel_dir"/*.json; do
                if [ -f "$template_file" ]; then
                    local template_name=$(basename "$template_file" .json)
                    echo "    ├─ $template_name"
                fi
            done
            echo ""
        fi
    done
}

################################################################################
# Main Function
################################################################################

main() {
    echo ""
    echo "╔════════════════════════════════════════════════════════════╗"
    echo "║           n8n Templates Restoration Utility               ║"
    echo "╚════════════════════════════════════════════════════════════╝"
    echo ""
    
    local action="${1:---restore}"
    
    case "$action" in
        --restore)
            if ! check_n8n_running; then
                exit 1
            fi
            
            if ! check_templates_exist; then
                exit 1
            fi
            
            copy_templates_to_n8n_volume
            
            log_success "✅ All templates restored!"
            echo ""
            echo "Templates are now available in n8n:"
            echo "  1. Restart n8n to see templates: docker-compose restart n8n"
            echo "  2. Visit http://localhost:5678"
            echo "  3. Go to 'Workflows' → 'Templates'"
            echo "  4. Import any template you need"
            ;;
            
        --list)
            if ! check_templates_exist; then
                exit 1
            fi
            
            list_templates
            ;;
            
        --help|*)
            cat << HELP_EOF
Usage: $0 [COMMAND]

Commands:
  --restore      Copy templates to n8n volume (default)
  --list         List all available templates
  --help         Show this help message

Environment Variables:
  N8N_HOST       n8n API endpoint (default: http://localhost:5678)
  TEMPLATES_DIR  Templates source directory

Examples:
  # Restore all templates
  $0 --restore
  
  # List available templates
  $0 --list
  
  # Restore with custom n8n host
  N8N_HOST=http://n8n.example.com $0 --restore

HELP_EOF
            ;;
    esac
    
    echo ""
}

main "$@"
