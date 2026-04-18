import os

EMOJIS = ["🔧", "🧠", "🌿", "🏋️", "🌳", "💾", "🗳️"]

for root, _, files in os.walk('app'):
    for file in files:
        if file.endswith('.py'):
            filepath = os.path.join(root, file)
            with open(filepath, 'r', encoding='utf-8') as f:
                content = f.read()

            original = content

            # 1. Replace emojis in strings
            for emoji in EMOJIS:
                content = content.replace(emoji, "")

            if content != original:
                with open(filepath, 'w', encoding='utf-8') as f:
                    f.write(content)
                print(f"Refactored emojis: {filepath}")
