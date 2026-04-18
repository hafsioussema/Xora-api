import os
import re

for root, _, files in os.walk('app'):
    for file in files:
        if file.endswith('.py'):
            filepath = os.path.join(root, file)
            with open(filepath, 'r', encoding='utf-8') as f:
                content = f.read()
            
            # Remove all characters with unicode representation higher than standard ASCII or basic multilingual plane if they are emojis.
            # Easiest way in pure python to strip emojis:
            import emoji
            original = content
            content = emoji.replace_emoji(content, replace='')
            
            if content != original:
                with open(filepath, 'w', encoding='utf-8') as f:
                    f.write(content)
                print(f"Brute-force emoji scrub: {filepath}")
