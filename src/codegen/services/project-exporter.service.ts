import { Injectable, Logger } from '@nestjs/common';
import archiver = require('archiver');
import { PassThrough } from 'stream';
import { GeminiService } from './gemini.service';

export type Architecture = 'flat' | 'feature' | 'mvc' | 'mvvm' | 'clean';
export type StackTier = 'frontend' | 'fullstack-api' | 'fullstack-db';
export type DbType = 'mongodb' | 'postgresql';

interface ProjectFile {
  path: string;
  content: string;
}

@Injectable()
export class ProjectExporterService {
  private readonly logger = new Logger(ProjectExporterService.name);

  constructor(private readonly geminiService: GeminiService) {}

  async generateFullProject(
    code: string,
    architecture: Architecture,
    stackTier: StackTier,
    dbType: DbType,
    projectName: string,
    codegenModelId?: string | null,
  ): Promise<ProjectFile[]> {
    const baseName = projectName.toLowerCase().replace(/[^a-z0-9-]/g, '-') || 'my-app';

    if (stackTier === 'frontend') {
      return this.generateFrontendOnly(code, architecture, baseName);
    }

    // For API and full-stack tiers, generate backend code with Gemini (même modèle que le Web Studio si fourni)
    const backendData = await this.geminiService.generateBackendCode(code, dbType, {
      codegenModelId,
    });

    const frontendFiles = this.getFrontendFiles(code, architecture, baseName);
    const backendFiles = this.getBackendFiles(backendData, stackTier, dbType, baseName);
    const rootFiles = this.getMonorepoRootFiles(baseName, stackTier, dbType);

    return [...rootFiles, ...frontendFiles, ...backendFiles];
  }

  async generateZipBuffer(
    code: string,
    architecture: Architecture,
    projectName: string,
    stackTier: StackTier = 'frontend',
    dbType: DbType = 'mongodb',
    codegenModelId?: string | null,
  ): Promise<Buffer> {
    const files = await this.generateFullProject(
      code,
      architecture,
      stackTier,
      dbType,
      projectName,
      codegenModelId,
    );

    return new Promise((resolve, reject) => {
      const archive = archiver('zip', { zlib: { level: 9 } });
      const buffers: Buffer[] = [];
      const passthrough = new PassThrough();

      passthrough.on('data', (chunk) => buffers.push(chunk));
      passthrough.on('end', () => resolve(Buffer.concat(buffers)));
      passthrough.on('error', reject);

      archive.pipe(passthrough);
      for (const file of files) {
        archive.append(file.content, { name: file.path });
      }
      archive.finalize();
    });
  }

  getArchitectureTree(code: string, architecture: Architecture, stackTier: StackTier = 'frontend', dbType: DbType = 'mongodb'): ProjectFile[] {
    if (stackTier === 'frontend') {
      return this.generateFrontendOnly(code, architecture, 'project');
    }
    // For tree preview we use fallback backend (no Gemini call) to keep it synchronous
    const fallbackBackend = {
      routes: { 'items.js': '/* routes */' },
      models: { 'Item.js': '/* model */' },
      seedData: '/* seed */',
    };
    const frontendFiles = this.getFrontendFiles(code, architecture, 'project');
    const backendFiles = this.getBackendFiles(fallbackBackend, stackTier, dbType, 'project');
    const rootFiles = this.getMonorepoRootFiles('project', stackTier, dbType);
    return [...rootFiles, ...frontendFiles, ...backendFiles];
  }

  // ──────────── Frontend Only (original behavior) ────────────

  private generateFrontendOnly(code: string, architecture: Architecture, baseName: string): ProjectFile[] {
    const commonFiles = this.getCommonFrontendFiles(baseName);
    const archFiles = this.getArchitectureFiles(code, architecture);
    return [...commonFiles, ...archFiles];
  }

  // ──────────── Monorepo root files ────────────

  private getMonorepoRootFiles(name: string, stackTier: StackTier, dbType: DbType): ProjectFile[] {
    const files: ProjectFile[] = [
      {
        path: 'package.json',
        content: JSON.stringify({
          name,
          version: '1.0.0',
          private: true,
          scripts: {
            dev: 'concurrently "npm run dev:frontend" "npm run dev:backend"',
            'dev:frontend': 'cd frontend && npm run dev',
            'dev:backend': 'cd backend && npm run dev',
            install: 'cd frontend && npm install && cd ../backend && npm install',
          },
          devDependencies: { concurrently: '^9.0.0' },
        }, null, 2),
      },
      {
        path: '.gitignore',
        content: 'node_modules\n.next\nout\n.env\n.env.local\ndist\n',
      },
      {
        path: '.env.example',
        content: this.getEnvExample(stackTier, dbType),
      },
    ];

    const readmeContent = this.getReadme(name, stackTier, dbType);
    files.push({ path: 'README.md', content: readmeContent });

    if (stackTier === 'fullstack-db') {
      files.push({ path: 'docker-compose.yml', content: this.getDockerCompose(dbType, name) });
    }

    return files;
  }

  // ──────────── Frontend files (inside frontend/) ────────────

  private getFrontendFiles(code: string, architecture: Architecture, baseName: string): ProjectFile[] {
    const common = this.getCommonFrontendFiles(baseName);
    const arch = this.getArchitectureFiles(code, architecture);
    return [
      ...common.map(f => ({ ...f, path: `frontend/${f.path}` })),
      ...arch.map(f => ({ ...f, path: `frontend/${f.path}` })),
    ];
  }

  // ──────────── Backend files ────────────

  private getBackendFiles(
    backendData: { routes: Record<string, string>; models: Record<string, string>; seedData: string },
    stackTier: StackTier,
    dbType: DbType,
    name: string,
  ): ProjectFile[] {
    const files: ProjectFile[] = [];

    // package.json
    const deps: Record<string, string> = {
      express: '^4.21.0',
      cors: '^2.8.5',
      dotenv: '^16.4.0',
      helmet: '^8.0.0',
      morgan: '^1.10.0',
    };
    if (stackTier === 'fullstack-db') {
      if (dbType === 'mongodb') {
        deps.mongoose = '^8.9.0';
      } else {
        deps['@prisma/client'] = '^6.0.0';
      }
    }

    files.push({
      path: 'backend/package.json',
      content: JSON.stringify({
        name: `${name}-backend`,
        version: '1.0.0',
        private: true,
        scripts: {
          dev: 'nodemon server.js',
          start: 'node server.js',
          ...(stackTier === 'fullstack-db' && dbType === 'mongodb' ? { seed: 'node seed.js' } : {}),
          ...(stackTier === 'fullstack-db' && dbType === 'postgresql' ? { 'db:push': 'npx prisma db push', 'db:seed': 'node seed.js', 'db:studio': 'npx prisma studio' } : {}),
        },
        dependencies: deps,
        devDependencies: {
          nodemon: '^3.1.0',
          ...(dbType === 'postgresql' && stackTier === 'fullstack-db' ? { prisma: '^6.0.0' } : {}),
        },
      }, null, 2),
    });

    // server.js
    files.push({ path: 'backend/server.js', content: this.getServerJs(backendData, stackTier, dbType) });

    // Routes
    for (const [filename, content] of Object.entries(backendData.routes)) {
      files.push({ path: `backend/routes/${filename}`, content });
    }

    // Middleware
    files.push({
      path: 'backend/middleware/errorHandler.js',
      content: `module.exports = (err, req, res, next) => {\n  console.error(err.stack);\n  res.status(err.status || 500).json({\n    error: err.message || 'Internal Server Error',\n    ...(process.env.NODE_ENV === 'development' ? { stack: err.stack } : {}),\n  });\n};\n`,
    });

    // DB-specific files
    if (stackTier === 'fullstack-db') {
      if (dbType === 'mongodb') {
        files.push({
          path: 'backend/config/database.js',
          content: `const mongoose = require('mongoose');\n\nconst connectDB = async () => {\n  try {\n    await mongoose.connect(process.env.MONGODB_URI || 'mongodb://localhost:27017/${name}');\n    console.log('MongoDB connected');\n  } catch (err) {\n    console.error('MongoDB connection error:', err.message);\n    process.exit(1);\n  }\n};\n\nmodule.exports = connectDB;\n`,
        });
        for (const [filename, content] of Object.entries(backendData.models)) {
          files.push({ path: `backend/models/${filename}`, content });
        }
      } else {
        files.push({ path: 'backend/prisma/schema.prisma', content: this.generatePrismaSchema(backendData.models, name) });
        files.push({
          path: 'backend/config/database.js',
          content: `const { PrismaClient } = require('@prisma/client');\n\nconst prisma = new PrismaClient();\n\nmodule.exports = prisma;\n`,
        });
      }

      // Seed
      if (backendData.seedData) {
        files.push({ path: 'backend/seed.js', content: this.getSeedScript(backendData.seedData, dbType, name) });
      }
    }

    return files;
  }

  // ──────────── Helpers ────────────

  private getServerJs(
    backendData: { routes: Record<string, string> },
    stackTier: StackTier,
    dbType: DbType,
  ): string {
    const routeNames = Object.keys(backendData.routes).map(f => f.replace('.js', ''));
    const routeImports = routeNames.map(r => `const ${r}Routes = require('./routes/${r}');`).join('\n');
    const routeMounts = routeNames.map(r => `app.use('/api/${r}', ${r}Routes);`).join('\n');

    const dbConnect = stackTier === 'fullstack-db' && dbType === 'mongodb'
      ? `const connectDB = require('./config/database');\nconnectDB();\n`
      : '';

    return `require('dotenv').config();
const express = require('express');
const cors = require('cors');
const helmet = require('helmet');
const morgan = require('morgan');
const errorHandler = require('./middleware/errorHandler');

${dbConnect}
const app = express();
const PORT = process.env.PORT || 3001;

app.use(helmet());
app.use(cors({ origin: process.env.FRONTEND_URL || 'http://localhost:3000' }));
app.use(morgan('dev'));
app.use(express.json());

// Routes
${routeImports}
${routeMounts}

app.get('/api/health', (req, res) => res.json({ status: 'ok', timestamp: new Date() }));

app.use(errorHandler);

app.listen(PORT, () => {
  console.log(\`Backend running on http://localhost:\${PORT}\`);
});
`;
  }

  private generatePrismaSchema(models: Record<string, string>, name: string): string {
    let schema = `generator client {\n  provider = "prisma-client-js"\n}\n\ndatasource db {\n  provider = "postgresql"\n  url      = env("DATABASE_URL")\n}\n\n`;

    for (const [filename, content] of Object.entries(models)) {
      const modelName = filename.replace('.js', '');
      schema += `model ${modelName} {\n  id        Int      @id @default(autoincrement())\n  name      String\n  createdAt DateTime @default(now())\n  updatedAt DateTime @updatedAt\n}\n\n`;
    }

    return schema;
  }

  private getSeedScript(seedData: string, dbType: DbType, name: string): string {
    if (dbType === 'mongodb') {
      return `require('dotenv').config();\nconst mongoose = require('mongoose');\nconst connectDB = require('./config/database');\n\nconst seedData = ${seedData.includes('module.exports') ? '(() => { ' + seedData.replace('module.exports = ', 'return ').replace(/;\s*$/, '') + '; })()' : seedData};\n\nasync function seed() {\n  await connectDB();\n  console.log('Seeding database...');\n  // Add seeding logic here based on your models\n  console.log('Seeding complete!');\n  process.exit(0);\n}\n\nseed().catch(err => { console.error(err); process.exit(1); });\n`;
    }
    return `const prisma = require('./config/database');\n\nasync function seed() {\n  console.log('Seeding database...');\n  // Add seeding logic here\n  console.log('Seeding complete!');\n}\n\nseed().then(() => prisma.$disconnect()).catch(err => { console.error(err); prisma.$disconnect(); process.exit(1); });\n`;
  }

  private getEnvExample(stackTier: StackTier, dbType: DbType): string {
    let env = '# Frontend\nNEXT_PUBLIC_API_URL=http://localhost:3001\n\n# Backend\nPORT=3001\nFRONTEND_URL=http://localhost:3000\nNODE_ENV=development\n';
    if (stackTier === 'fullstack-db') {
      if (dbType === 'mongodb') {
        env += '\n# MongoDB\nMONGODB_URI=mongodb://localhost:27017/myapp\n';
      } else {
        env += '\n# PostgreSQL\nDATABASE_URL=postgresql://user:password@localhost:5432/myapp\n';
      }
    }
    return env;
  }

  private getDockerCompose(dbType: DbType, name: string): string {
    if (dbType === 'mongodb') {
      return `services:\n  mongodb:\n    image: mongo:7\n    container_name: ${name}-mongo\n    ports:\n      - "27017:27017"\n    volumes:\n      - mongo_data:/data/db\n    environment:\n      MONGO_INITDB_DATABASE: ${name}\n\nvolumes:\n  mongo_data:\n`;
    }
    return `services:\n  postgres:\n    image: postgres:16-alpine\n    container_name: ${name}-postgres\n    ports:\n      - "5432:5432"\n    environment:\n      POSTGRES_USER: user\n      POSTGRES_PASSWORD: password\n      POSTGRES_DB: ${name}\n    volumes:\n      - pg_data:/var/lib/postgresql/data\n\nvolumes:\n  pg_data:\n`;
  }

  private getReadme(name: string, stackTier: StackTier, dbType: DbType): string {
    let md = `# ${name}\n\nGenerated by **PromptChain Web Studio**.\n\n## Stack\n- **Frontend:** Next.js 15 + React 19 + Tailwind CSS 4\n`;
    if (stackTier !== 'frontend') {
      md += `- **Backend:** Node.js + Express\n`;
    }
    if (stackTier === 'fullstack-db') {
      md += `- **Database:** ${dbType === 'mongodb' ? 'MongoDB' : 'PostgreSQL'}\n`;
    }
    md += `\n## Getting Started\n\n\`\`\`bash\ncp .env.example .env\n`;
    if (stackTier === 'fullstack-db') {
      md += `docker compose up -d\n`;
    }
    if (stackTier === 'frontend') {
      md += `npm install\nnpm run dev\n\`\`\`\n`;
    } else {
      md += `# Install all dependencies\nnpm install\n\n# Run both frontend and backend\nnpm run dev\n\`\`\`\n`;
      md += `\n- Frontend: [http://localhost:3000](http://localhost:3000)\n- Backend: [http://localhost:3001](http://localhost:3001)\n`;
    }
    return md;
  }

  // ──────────── Original frontend file helpers ────────────

  private getCommonFrontendFiles(name: string): ProjectFile[] {
    return [
      {
        path: 'package.json',
        content: JSON.stringify({
          name: `${name}-frontend`,
          version: '1.0.0',
          private: true,
          scripts: { dev: 'next dev', build: 'next build', start: 'next start', lint: 'next lint' },
          dependencies: { next: '^15.0.0', react: '^19.0.0', 'react-dom': '^19.0.0', 'lucide-react': '^0.460.0', 'framer-motion': '^11.15.0' },
          devDependencies: { '@tailwindcss/postcss': '^4.0.0', tailwindcss: '^4.0.0', postcss: '^8.4.0' },
        }, null, 2),
      },
      { path: 'postcss.config.mjs', content: `/** @type {import('postcss-load-config').Config} */\nconst config = { plugins: { "@tailwindcss/postcss": {} } };\nexport default config;\n` },
      { path: 'next.config.mjs', content: `/** @type {import('next').NextConfig} */\nconst nextConfig = {};\nexport default nextConfig;\n` },
      {
        path: 'tsconfig.json',
        content: JSON.stringify({
          compilerOptions: { target: 'ES2017', lib: ['dom', 'dom.iterable', 'esnext'], allowJs: true, skipLibCheck: true, strict: false, noEmit: true, esModuleInterop: true, module: 'esnext', moduleResolution: 'bundler', resolveJsonModule: true, isolatedModules: true, jsx: 'preserve', incremental: true, paths: { '@/*': ['./*'] } },
          include: ['next-env.d.ts', '**/*.ts', '**/*.tsx'],
          exclude: ['node_modules'],
        }, null, 2),
      },
      { path: 'app/globals.css', content: '@import "tailwindcss";\n' },
      { path: 'app/layout.tsx', content: `import './globals.css';\n\nexport const metadata = { title: '${name}', description: 'Generated by PromptChain Web Studio' };\n\nexport default function RootLayout({ children }: { children: React.ReactNode }) {\n  return <html lang="fr"><body>{children}</body></html>;\n}\n` },
      { path: 'public/favicon.ico', content: '' },
    ];
  }

  private getArchitectureFiles(code: string, arch: Architecture): ProjectFile[] {
    const wrapped = this.wrapAsClientComponent(code);
    switch (arch) {
      case 'flat': return [
        { path: 'app/page.tsx', content: `'use client';\nimport App from '@/components/App';\nexport default function Page() { return <App />; }\n` },
        { path: 'components/App.tsx', content: wrapped },
      ];
      case 'feature': return [
        { path: 'app/page.tsx', content: `'use client';\nimport App from '@/features/home/components/App';\nexport default function Page() { return <App />; }\n` },
        { path: 'features/home/components/App.tsx', content: wrapped },
        { path: 'features/home/hooks/.gitkeep', content: '' },
        { path: 'shared/components/.gitkeep', content: '' },
        { path: 'shared/hooks/.gitkeep', content: '' },
      ];
      case 'mvc': return [
        { path: 'app/page.tsx', content: `'use client';\nimport App from '@/views/App';\nexport default function Page() { return <App />; }\n` },
        { path: 'views/App.tsx', content: wrapped },
        { path: 'controllers/.gitkeep', content: '' },
        { path: 'models/.gitkeep', content: '' },
        { path: 'services/.gitkeep', content: '' },
      ];
      case 'mvvm': return [
        { path: 'app/page.tsx', content: `'use client';\nimport App from '@/views/App';\nexport default function Page() { return <App />; }\n` },
        { path: 'views/App.tsx', content: wrapped },
        { path: 'viewmodels/.gitkeep', content: '' },
        { path: 'models/.gitkeep', content: '' },
        { path: 'services/.gitkeep', content: '' },
      ];
      case 'clean': return [
        { path: 'app/page.tsx', content: `'use client';\nimport App from '@/presentation/pages/App';\nexport default function Page() { return <App />; }\n` },
        { path: 'presentation/pages/App.tsx', content: wrapped },
        { path: 'presentation/components/.gitkeep', content: '' },
        { path: 'domain/entities/.gitkeep', content: '' },
        { path: 'domain/usecases/.gitkeep', content: '' },
        { path: 'data/repositories/.gitkeep', content: '' },
        { path: 'data/datasources/.gitkeep', content: '' },
      ];
      default: return this.getArchitectureFiles(code, 'flat');
    }
  }

  private wrapAsClientComponent(code: string): string {
    if (!code.startsWith("'use client'") && !code.startsWith('"use client"')) {
      return `'use client';\n\n${code}`;
    }
    return code;
  }
}
