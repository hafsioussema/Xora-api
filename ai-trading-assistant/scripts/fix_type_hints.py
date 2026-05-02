#!/usr/bin/env python3
"""
Fix Python 3.10+ type hints to be compatible with Python 3.9.
Converts `Type | None` to `Optional[Type]` and adds necessary imports.
"""
import re
import os
from pathlib import Path

def fix_file(filepath: Path) -> bool:
    """Fix type hints in a single file. Returns True if changes were made."""
    try:
        content = filepath.read_text(encoding='utf-8')
        original_content = content
        
        # Check if file already has the imports
        has_optional = 'from typing import' in content and 'Optional' in content
        has_union = 'from typing import' in content and 'Union' in content
        
        # Find all type | None patterns
        type_union_pattern = r'([a-zA-Z_][a-zA-Z0-9_\[\],\s]*)\s*\|\s*None'
        
        if re.search(type_union_pattern, content):
            # Add Optional import if not present
            if not has_optional:
                # Find existing typing imports
                typing_import_match = re.search(r'^from typing import (.+)$', content, re.MULTILINE)
                if typing_import_match:
                    # Add Optional to existing import
                    imports = typing_import_match.group(1)
                    if 'Optional' not in imports:
                        new_imports = imports.rstrip() + ', Optional'
                        content = content.replace(
                            f'from typing import {imports}',
                            f'from typing import {new_imports}'
                        )
                else:
                    # Add new typing import after other imports
                    # Find the last import line
                    import_lines = [i for i, line in enumerate(content.split('\n')) if line.startswith('import ') or line.startswith('from ')]
                    if import_lines:
                        lines = content.split('\n')
                        lines.insert(import_lines[-1] + 1, 'from typing import Optional')
                        content = '\n'.join(lines)
                    else:
                        # Add at the beginning after docstring
                        if content.startswith('"""') or content.startswith("'''"):
                            # Find end of docstring
                            if content.startswith('"""'):
                                end_idx = content.find('"""', 3) + 3
                            else:
                                end_idx = content.find("'''", 3) + 3
                            content = content[:end_idx] + '\nfrom typing import Optional\n' + content[end_idx:]
                        else:
                            content = 'from typing import Optional\n' + content
            
            # Replace Type | None with Optional[Type]
            def replace_union(match):
                type_name = match.group(1).strip()
                return f'Optional[{type_name}]'
            
            content = re.sub(type_union_pattern, replace_union, content)
        
        # Check if changes were made
        if content != original_content:
            filepath.write_text(content, encoding='utf-8')
            print(f"✓ Fixed: {filepath}")
            return True
        return False
        
    except Exception as e:
        print(f"✗ Error processing {filepath}: {e}")
        return False

def main():
    """Fix all Python files in the app directory."""
    app_dir = Path('app')
    if not app_dir.exists():
        print("Error: app directory not found")
        return
    
    python_files = list(app_dir.rglob('*.py'))
    print(f"Found {len(python_files)} Python files")
    
    fixed_count = 0
    for filepath in python_files:
        if fix_file(filepath):
            fixed_count += 1
    
    print(f"\nFixed {fixed_count} files")

if __name__ == '__main__':
    main()
