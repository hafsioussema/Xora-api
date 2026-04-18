import os
import re

exceptions_found = 0
files_with_exceptions = set()

for root, _, files in os.walk('app'):
    for file in files:
        if file.endswith('.py'):
            filepath = os.path.join(root, file)
            with open(filepath, 'r', encoding='utf-8') as f:
                content = f.read()
            
            # Find except Exception: without 'as'
            matches = re.finditer(r'^[ \t]*except Exception:(?!\s*pass|.*logger\.)', content, flags=re.MULTILINE)
            # Find redundant tuples
            redundant_matches = re.finditer(r'^[ \t]*except \(Exception, ValueError, TypeError, KeyError\) as [a-zA-Z0-9_]+:', content, flags=re.MULTILINE)
            
            count = sum(1 for _ in matches) + sum(1 for _ in redundant_matches)
            if count > 0:
                exceptions_found += count
                files_with_exceptions.add(filepath)

print(f"Found {exceptions_found} exceptions to fix in {len(files_with_exceptions)} files.")
