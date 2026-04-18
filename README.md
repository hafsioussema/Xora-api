# PromptChain API

Backend pour la plateforme PromptChain (IA + Blockchain)

## Installation

### Prérequis
- Node.js v18+
- MongoDB (local ou cloud)
- npm ou yarn

### Étapes

1. **Cloner le repository**
```bash
git clone https://github.com/hafsioussema/PromptChain-api.git
cd PromptChain-api
```

2. **Installer les dépendances**
```bash
npm install
```

3. **Configurer les variables d'environnement**
```bash
cp .env.example .env
```

Éditer le fichier `.env` et ajouter:
```env
# PORT
PORT=3001

# MONGODB
MONGODB_URI=mongodb://localhost:27017/promptchain
# Ou MongoDB Atlas:
# MONGODB_URI=mongodb+srv://username:password@cluster.mongodb.net/promptchain

# JWT
JWT_SECRET=your-super-secret-key-min-32-chars
JWT_EXPIRATION=15m
JWT_REFRESH_SECRET=your-refresh-secret-key
JWT_REFRESH_EXPIRATION=7d

# CORS
CORS_ORIGIN=http://localhost:3000,http://localhost:3001

# NODE_ENV
NODE_ENV=development
```

4. **Démarrer le serveur**

```bash
# Mode développement (watch mode)
npm run start:dev

# Mode production
npm run build
npm run start:prod
```

Le serveur sera disponible sur `http://localhost:3001`

## Structure du Projet

```
src/
├── auth/              # Module d'authentification
│   ├── auth.controller.ts
│   ├── auth.service.ts
│   ├── auth.module.ts
│   ├── strategies/    # Stratégies Passport
│   │   ├── jwt.strategy.ts
│   │   └── local.strategy.ts
│   └── guards/        # Guards de protection
│       ├── jwt-auth.guard.ts
│       ├── local-auth.guard.ts
│       └── role.guard.ts
├── users/             # Module utilisateurs
│   ├── schemas/
│   │   └── user.schema.ts
│   ├── dto/
│   │   └── user.dto.ts
│   ├── users.service.ts
│   ├── users.controller.ts
│   └── users.module.ts
├── app.module.ts
├── app.controller.ts
├── app.service.ts
└── main.ts
```

## API Endpoints

### Authentification

#### Register
```bash
POST /api/auth/register
Content-Type: application/json

{
  "email": "user@example.com",
  "password": "SecurePassword123!",
  "firstName": "John",
  "lastName": "Doe",
  "bio": "Developer",
  "walletAddress": "0x..."
}
```

#### Login
```bash
POST /api/auth/login
Content-Type: application/json

{
  "email": "user@example.com",
  "password": "SecurePassword123!"
}
```

Réponse:
```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIs...",
  "refresh_token": "eyJhbGciOiJIUzI1NiIs...",
  "user": {
    "id": "507f1f77bcf86cd799439011",
    "email": "user@example.com",
    "firstName": "John",
    "lastName": "Doe",
    "role": "user",
    "bio": "Developer",
    "walletAddress": "0x..."
  }
}
```

#### Refresh Token
```bash
POST /api/auth/refresh
Content-Type: application/json

{
  "refresh_token": "eyJhbGciOiJIUzI1NiIs..."
}
```

#### Logout
```bash
POST /api/auth/logout
Authorization: Bearer {access_token}
```

### Users

#### Get Current User Profile
```bash
GET /api/users/me
Authorization: Bearer {access_token}
```

#### Update Profile
```bash
PUT /api/users/profile
Authorization: Bearer {access_token}
Content-Type: application/json

{
  "firstName": "Jane",
  "lastName": "Smith",
  "bio": "Updated bio",
  "walletAddress": "0x..."
}
```

#### Get All Users
```bash
GET /api/users
```

## Authentification

L'API utilise **JWT (JSON Web Tokens)** pour l'authentification.

### Headers requis
```
Authorization: Bearer {access_token}
```

### Types de Rôles
- `user` - Utilisateur standard
- `admin` - Administrateur
- `developer` - Développeur

## Sécurité

- ✓ Mots de passe hashés avec bcrypt (10 rounds)
- ✓ JWT avec expiration configurable
- ✓ Refresh tokens pour renouvellement sécurisé
- ✓ Protection des routes avec Guards
- ✓ Validation des données entrantes
- ✓ CORS configuré

## Tests

```bash
npm test
npm run test:watch
npm run test:cov
```

## Hedera Testnet Coin (HTS)

Creer un token fongible de test sur Hedera Testnet:

1. Ajouter dans `.env`:
```env
HEDERA_NETWORK=testnet
HEDERA_OPERATOR_ID=0.0.123456
HEDERA_OPERATOR_KEY=your-private-key
HEDERA_TEST_TOKEN_NAME=PromptChain Test Coin
HEDERA_TEST_TOKEN_SYMBOL=PCTT
HEDERA_TEST_TOKEN_ID=0.0.8628580
HEDERA_TEST_TOKEN_DECIMALS=2
HEDERA_TEST_TOKEN_INITIAL_SUPPLY=1000000
```

2. Lancer la creation:
```bash
npm run hedera:create-token
```

La commande affiche le `tokenId` cree et le lien HashScan.

## Variables d'Environnement (.env)

| Variable | Description | Défaut |
|----------|-------------|--------|
| `PORT` | Port du serveur | `3001` |
| `MONGODB_URI` | URI de connexion MongoDB | `mongodb://localhost:27017/promptchain` |
| `JWT_SECRET` | Clé secrète pour JWT | `your-secret-key` |
| `JWT_EXPIRATION` | Durée de vie du access token | `15m` |
| `JWT_REFRESH_SECRET` | Clé secrète pour refresh token | `JWT_SECRET` |
| `JWT_REFRESH_EXPIRATION` | Durée de vie du refresh token | `7d` |
| `CORS_ORIGIN` | Origines CORS autorisées | `http://localhost:3000` |
| `NODE_ENV` | Environnement (development/production) | `development` |

## Contribution

1. Fork le repository
2. Créer une branche (`git checkout -b feature/AmazingFeature`)
3. Commit vos changements (`git commit -m 'Add some AmazingFeature'`)
4. Push vers la branche (`git push origin feature/AmazingFeature`)
5. Ouvrir une Pull Request

## License

MIT

## Auteur

PromptChain Team
