# Configuration Ollama/LLaMA pour PromptChain

## 🚀 Installation d'Ollama

### macOS
```bash
# Télécharger depuis https://ollama.ai
# Ou via Homebrew:
brew install ollama
```

### Linux
```bash
curl https://ollama.ai/install.sh | sh
```

### Windows
Télécharger depuis https://ollama.ai/download

---

## 📦 Modèles Disponibles

Les modèles recommandés pour l'analyse de smart contracts :

| Modèle | Taille | Vitesse | Qualité | Commande |
|--------|--------|---------|---------|----------|
| **llama2** | 3.8GB | ⚡⚡⚡ | Bonne | `ollama pull llama2` |
| **mistral** | 4.1GB | ⚡⚡⚡ | Excellente | `ollama pull mistral` |
| **neural-chat** | 4.7GB | ⚡⚡ | Très bonne | `ollama pull neural-chat` |
| **dolphin-mixtral** | 26GB | ⚡ | Excellente | `ollama pull dolphin-mixtral` |

**Recommandation**: Commencez avec `llama2` ou `mistral` pour un bon équilibre.

---

## 🔧 Configuration

### 1. Démarrer Ollama

```bash
# Le serveur démarre sur http://localhost:11434
ollama serve
```

### 2. Télécharger un modèle

```bash
# Exemple avec llama2
ollama pull llama2

# Ou mistral (plus performant)
ollama pull mistral
```

### 3. Vérifier que ça marche

```bash
curl http://localhost:11434/api/tags
```

Vous devriez voir votre modèle dans la réponse JSON.

---

## ⚙️ Configuration PromptChain

### Fichier `.env`

```env
# Utiliser Ollama au lieu de Gemini
AI_PROVIDER=ollama

# URL Ollama (par défaut localhost:11434)
OLLAMA_API_URL=http://localhost:11434

# Modèle à utiliser (llama2, mistral, neural-chat, etc.)
OLLAMA_MODEL=mistral

# Optionnel - clé Gemini si vous voulez basculer utiliser Gemini
# GEMINI_API_KEY=...
```

### Test de l'API

```bash
# Démarrer l'API
npm run start:dev

# Dans un autre terminal, tester directement Ollama
curl -X POST http://localhost:11434/api/generate \
  -H "Content-Type: application/json" \
  -d '{
    "model": "llama2",
    "prompt": "Explain ERC20 tokens",
    "stream": false
  }'
```

---

## 📊 Performance & Optimisations

### Modèles Rapides (⚡⚡⚡)
- `llama2` - Bon équilibre, bien optimisé
- `mistral` - Très rapide et performant  
- `neural-chat` - Spécialisé conversations

### Modèles Puissants (mais lents)
- `dolphin-mixtral` - Très puissant mais 26GB RAM
- `openchat` - Alternative lightweight

### Conseils d'optimisation

1. **Augmenter la mémoire GPU** (si disponible):
   ```bash
   # Vérifier GPU (macOS Metal)
   ollama list
   ```

2. **Réduire la génération de tokens**:
   ```json
   "num_predict": 500  // Par défaut dans PromptChain
   ```

3. **Gérer le contexte**:
   ```json
   "num_ctx": 2048  // Contexte réduit = plus rapide
   ```

---

## 🔄 Basculer entre providers

Pour utiliser Gemini sans modifier le code:

```bash
# Utiliser Ollama
AI_PROVIDER=ollama

# Utiliser Gemini
AI_PROVIDER=gemini
GEMINI_API_KEY=votre_clé

# Utiliser Mock (pas d'appel API)
AI_PROVIDER=mock
```

---

## ❓ Dépannage

### Erreur: "Connection refused [::1]:11434"
```bash
# Ollama n'est pas en cours d'exécution
# Commande pour démarrer:
ollama serve
```

### Réponses de mauvaise qualité
```bash
# Essayer un meilleur modèle
ollama pull mistral
# Mettre à jour .env: OLLAMA_MODEL=mistral
```

### Lenteur excessive
```bash
# Utiliser un modèle plus léger
ollama pull neural-chat
# Ou réduire: "num_predict": 300
```

### Problème de JSON malformé
- C'est normal avec LLaMA, le code extrait le JSON automatiquement
- Si ça persiste, essayer `mistral` qui produit du meilleur JSON

---

## 📝 Notes d'implémentation

- **Fallback automatique**: Si Ollama ne répond pas → Mock Response
- **Extraction JSON**: Le code extrait automatiquement JSON des réponses text
- **Pas de quota**: Pas de limite, serveur local unlimited
- **Offline**: Fonctionne complètement hors-ligne une fois téléchargé

---

## 🎯 Prochaines étapes

1. ✅ Installer Ollama
2. ✅ Télécharger un modèle (`ollama pull mistral`)
3. ✅ Lancer le service (`ollama serve`)  
4. ✅ Configurer `.env` (AI_PROVIDER=ollama)
5. ✅ Tester l'API
