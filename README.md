# 🐳 Guide de Développement Docker — PromptChain API

Ce guide vous accompagne pour coder efficacement avec Docker en profitant du **Hot-Reloading** (rechargement à chaud).

---

## 🚀 Lancement Rapide

### 1. Démarrer l'infrastructure
Placez-vous dans le dossier `PromptChain-api/` et lancez :
```bash
docker compose up -d
```

> [!IMPORTANT]
> **Le flag `--build` :** Si vous modifiez `package.json` (ajout d'une dépendance) ou `docker-compose.yml`, vous DEVEZ forcer la reconstruction :
> ```bash
> docker compose up -d --build
> ```

### 2. Suivre les logs en direct
Pour voir NestJS compiler votre code et afficher les erreurs :
```bash
docker logs -f promptchain-api
```

---

## 🛠️ Configuration & Magie du Dev

### ✨ Rechargement à Chaud (Hot-Reload)
Votre dossier local `src/` est synchronisé en temps réel avec le conteneur. 
1. Modifiez un fichier `.ts` sur votre Mac.
2. NestJS détecte le changement et redémarre instantanément **à l'intérieur** de Docker.

### 🧠 Gestion de la Mémoire (RAM)
Le projet étant conséquent, nous avons alloué **4 Go de RAM** au processus Node.js via la variable `NODE_OPTIONS=--max-old-space-size=4096` dans le `docker-compose.yml`. Cela évite les crashs intempestifs lors de la compilation "watch".

### 🌐 Réseau & Connectivité
Pour que l'API dockerisée puisse communiquer avec vos services :
- **MongoDB :** Puisqu'il tourne sur votre Mac (localhost), Docker y accède via `host.docker.internal:27017`.
- **Redis & Ollama :** Ces services tournent dans Docker ; on les contacte directement par leur nom de service (`redis` et `ollama`).

---

## 🆘 Résolution des Problèmes

### ❌ Erreur `sh: nest: not found`
Cela arrive si le volume des dépendances est désynchronisé.
**Solution :**
```bash
docker compose down -v
docker compose up -d --build
```

### ❌ Erreur `ECONNREFUSED` (Database)
Vérifiez que votre MongoDB local autorise les connexions externes (pas seulement `127.0.0.1`). Si vous utilisez MongoDB Atlas, assurez-vous que votre adresse IP est autorisée dans le dashboard Atlas.

---

## 🏗️ Architecture CI/CD (GitHub)

- **Branche `main` :** Validation automatique (Compilation & Tests) via GitHub Actions.
- **Branche `production` :** Build de l'image finale optimisée + Déploiement automatique sur la VM.

---
> [!TIP]
> Gardez toujours un terminal ouvert sur `docker logs -f promptchain-api` pour debugger en temps réel comme si vous étiez en local !
