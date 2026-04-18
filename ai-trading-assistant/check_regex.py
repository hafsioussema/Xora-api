import os
import re

redundant_pattern = re.compile(r'except[ ]*\([ ]*Exception[ ]*,[ ]*ValueError[ ]*,[ ]*TypeError[ ]*,[ ]*KeyError[ ]*\)[ ]*as[ ]*([a-zA-Z0-9_]+)[ ]*:')
bare_except_pattern = re.compile(r'^[ \t]*except Exception:(?![^\n]*logger\.)', flags=re.MULTILINE)

hits = 0
for root, _, files in os.walk('app'):
    for file in files:
        if file.endswith('.py'):
            with open(os.path.join(root, file), 'r', encoding='utf-8') as f:
                content = f.read()
            if redundant_pattern.search(content) or bare_except_pattern.search(content):
                hits += 1

print(f"Total files needing P0 fixing: {hits}")
