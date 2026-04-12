import { Injectable, Logger, UnauthorizedException } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import axios from 'axios';
import { ProjectExporterService, Architecture, DbType, StackTier } from './project-exporter.service';

interface GithubFlowState {
  userId: string;
  code: string;
  architecture: Architecture;
  stackTier: StackTier;
  dbType: DbType;
  projectName: string;
  codegenModelId?: string;
  repositoryVisibility?: 'public' | 'private';
  repositoryDescription?: string;
  exp: number;
}

@Injectable()
export class GithubPublisherService {
  private readonly logger = new Logger(GithubPublisherService.name);
  private readonly stateStore = new Map<string, GithubFlowState>();

  private readonly clientId: string;
  private readonly clientSecret: string;
  private readonly redirectUri: string;
  private readonly frontendUrl: string;

  constructor(
    private readonly configService: ConfigService,
    private readonly projectExporter: ProjectExporterService,
  ) {
    this.clientId = this.configService.get<string>('GITHUB_CLIENT_ID', '');
    this.clientSecret = this.configService.get<string>('GITHUB_CLIENT_SECRET', '');
    this.redirectUri = this.configService.get<string>('GITHUB_REDIRECT_URI', '');
    this.frontendUrl = this.configService.get<string>('FRONTEND_URL', 'http://localhost:3000');

    setInterval(() => this.cleanupExpiredStates(), 10 * 60 * 1000);
  }

  getAuthUrl(userId: string, payload: Omit<GithubFlowState, 'userId' | 'exp'>): string {
    const hasPlaceholderClientId = this.clientId.includes('your-github-oauth-app');
    const hasPlaceholderClientSecret = this.clientSecret.includes('your-github-oauth-app');
    const hasPlaceholderRedirect = this.redirectUri.includes('localhost:3000/api/codegen/web-maker/github/callback');

    if (!this.clientId || !this.clientSecret || !this.redirectUri) {
      throw new Error('Missing GitHub OAuth configuration in backend .env');
    }

    if (hasPlaceholderClientId || hasPlaceholderClientSecret) {
      throw new Error('GitHub OAuth is not configured: replace placeholder GITHUB_CLIENT_ID/GITHUB_CLIENT_SECRET in backend .env');
    }

    if (hasPlaceholderRedirect) {
      throw new Error('Invalid GITHUB_REDIRECT_URI in backend .env (use backend URL, usually http://localhost:3001/api/codegen/web-maker/github/callback)');
    }

    const state = `${userId}:${Date.now()}:${Math.random().toString(36).slice(2, 10)}`;
    this.stateStore.set(state, {
      userId,
      ...payload,
      exp: Date.now() + 10 * 60 * 1000,
    });

    const params = new URLSearchParams({
      client_id: this.clientId,
      redirect_uri: this.redirectUri,
      scope: 'repo',
      state,
      allow_signup: 'true',
    });

    return `https://github.com/login/oauth/authorize?${params.toString()}`;
  }

  async handleOAuthCallback(code: string, state: string): Promise<{
    repositoryUrl: string;
    repositoryName: string;
    repositoryVisibility: 'public' | 'private';
    defaultBranch: string;
  }> {
    const flowState = this.stateStore.get(state);
    if (!flowState) {
      throw new UnauthorizedException('Invalid or expired GitHub OAuth state');
    }
    if (Date.now() > flowState.exp) {
      this.stateStore.delete(state);
      throw new UnauthorizedException('Expired GitHub OAuth state');
    }
    this.stateStore.delete(state);

    const accessToken = await this.exchangeCodeForToken(code);
    const profile = await this.getGithubProfile(accessToken);
    const files = await this.projectExporter.generateFullProject(
      flowState.code,
      flowState.architecture,
      flowState.stackTier,
      flowState.dbType,
      flowState.projectName,
      flowState.codegenModelId,
    );

    const enrichedFiles = this.enrichProjectFiles(flowState.projectName, flowState.stackTier, flowState.dbType, files);
    const repoName = this.buildRepositoryName(flowState.projectName);
    const requestedVisibility = flowState.repositoryVisibility || 'public';
    this.logger.log(`Creating GitHub repository "${repoName}" (${requestedVisibility}) for user ${flowState.userId}`);
    const repository = await this.createRepository(accessToken, {
      desiredName: repoName,
      visibility: requestedVisibility,
      description: flowState.repositoryDescription || 'Generated with PromptChain Web Maker',
    });
    const repoUrl = repository.html_url as string;
    const owner = repository.owner?.login || profile.login;

    await this.commitAndPush(accessToken, owner, repository.name, 'main', enrichedFiles);
    this.logger.log(`Project pushed to GitHub repository ${repoUrl}`);
    return {
      repositoryUrl: repoUrl,
      repositoryName: repository.name,
      repositoryVisibility: repository.private ? 'private' : 'public',
      defaultBranch: repository.default_branch || 'main',
    };
  }

  getCallbackRedirectUrl(ok: boolean, params: Record<string, string>): string {
    const url = new URL('/web-maker', this.frontendUrl);
    Object.entries(params).forEach(([key, value]) => {
      url.searchParams.set(key, value);
    });
    url.searchParams.set('github_connected', ok ? 'true' : 'false');
    return url.toString();
  }

  private async exchangeCodeForToken(code: string): Promise<string> {
    const { data } = await axios.post(
      'https://github.com/login/oauth/access_token',
      {
        client_id: this.clientId,
        client_secret: this.clientSecret,
        code,
        redirect_uri: this.redirectUri,
      },
      {
        headers: {
          Accept: 'application/json',
        },
      },
    );

    if (!data?.access_token) {
      throw new Error(data?.error_description || 'Unable to obtain GitHub token');
    }
    return data.access_token as string;
  }

  private async getGithubProfile(accessToken: string): Promise<{ login: string }> {
    const { data } = await axios.get('https://api.github.com/user', {
      headers: this.githubHeaders(accessToken),
    });
    return data;
  }

  async createRepository(
    accessToken: string,
    options: { desiredName: string; visibility: 'public' | 'private'; description: string },
  ): Promise<any> {
    const { desiredName, visibility, description } = options;
    let candidate = desiredName;
    let attempt = 0;

    while (attempt < 5) {
      try {
        const { data } = await axios.post(
          'https://api.github.com/user/repos',
          {
            name: candidate,
            private: visibility === 'private',
            auto_init: false,
            description,
          },
          { headers: this.githubHeaders(accessToken) },
        );

        if (visibility === 'private' && data?.private !== true) {
          // Safety net: enforce privacy explicitly if API response does not match request.
          const { data: updatedRepo } = await axios.patch(
            `https://api.github.com/repos/${data.owner?.login}/${data.name}`,
            { private: true },
            { headers: this.githubHeaders(accessToken) },
          );
          return updatedRepo;
        }

        return data;
      } catch (error: any) {
        if (error?.response?.status !== 422) throw error;
        attempt += 1;
        candidate = `${desiredName}-${Date.now().toString().slice(-6)}-${attempt}`;
      }
    }

    throw new Error('Unable to create GitHub repository after multiple attempts');
  }

  async commitAndPush(
    accessToken: string,
    owner: string,
    repo: string,
    branch = 'main',
    files: Array<{ path: string; content: string }>,
  ): Promise<void> {
    const filesForCommit = files
      .filter((f) => !!f.path && !f.path.endsWith('/'))
      .map((f) => ({
        path: f.path.replace(/^\/+/, ''),
        content: f.content,
      }));

    let targetBranch = branch;
    try {
      const { data: repoData } = await axios.get(
        `https://api.github.com/repos/${owner}/${repo}`,
        { headers: this.githubHeaders(accessToken) },
      );
      if (repoData?.default_branch) {
        targetBranch = repoData.default_branch;
      }
    } catch {
      // Keep the requested branch as fallback.
    }

    const bootstrapFile = '.promptchain-init.txt';
    let bootstrapCreated = false;

    try {
      await axios.put(
        `https://api.github.com/repos/${owner}/${repo}/contents/${encodeURIComponent(bootstrapFile)}`,
        {
          message: 'chore: initialize repository',
          content: Buffer.from('PromptChain bootstrap', 'utf8').toString('base64'),
          branch: targetBranch,
        },
        { headers: this.githubHeaders(accessToken) },
      );
      bootstrapCreated = true;
    } catch (error: any) {
      const status = error?.response?.status;
      // 404 can happen on empty repos with unresolved branch ref: retry without explicit branch.
      if (status === 404) {
        await axios.put(
          `https://api.github.com/repos/${owner}/${repo}/contents/${encodeURIComponent(bootstrapFile)}`,
          {
            message: 'chore: initialize repository',
            content: Buffer.from('PromptChain bootstrap', 'utf8').toString('base64'),
          },
          { headers: this.githubHeaders(accessToken) },
        );
        bootstrapCreated = true;
      } else if (status !== 409 && status !== 422) {
        throw error;
      }
    }

    for (const file of filesForCommit) {
      const encodedPath = file.path.split('/').map(encodeURIComponent).join('/');
      let existingSha: string | undefined;

      try {
        const { data } = await axios.get(
          `https://api.github.com/repos/${owner}/${repo}/contents/${encodedPath}`,
          {
            headers: this.githubHeaders(accessToken),
            params: { ref: targetBranch },
          },
        );
        existingSha = data?.sha;
      } catch (error: any) {
        if (error?.response?.status !== 404) throw error;
      }

      await axios.put(
        `https://api.github.com/repos/${owner}/${repo}/contents/${encodedPath}`,
        {
          message: `feat: add ${file.path}`,
          content: Buffer.from(file.content || '', 'utf8').toString('base64'),
          branch: targetBranch,
          ...(existingSha ? { sha: existingSha } : {}),
        },
        { headers: this.githubHeaders(accessToken) },
      );
    }

    if (bootstrapCreated) {
      try {
        const encodedPath = encodeURIComponent(bootstrapFile);
        const { data } = await axios.get(
          `https://api.github.com/repos/${owner}/${repo}/contents/${encodedPath}`,
          {
            headers: this.githubHeaders(accessToken),
            params: { ref: targetBranch },
          },
        );

        if (data?.sha) {
          await axios.delete(
            `https://api.github.com/repos/${owner}/${repo}/contents/${encodedPath}`,
            {
              headers: this.githubHeaders(accessToken),
              data: {
                message: 'chore: remove bootstrap file',
                sha: data.sha,
                branch: targetBranch,
              },
            },
          );
        }
      } catch (error: any) {
        this.logger.warn(`Failed to cleanup bootstrap file for ${owner}/${repo}: ${error?.message || 'unknown error'}`);
      }
    }
  }

  private enrichProjectFiles(
    projectName: string,
    stackTier: StackTier,
    dbType: DbType,
    files: Array<{ path: string; content: string }>,
  ): Array<{ path: string; content: string }> {
    const nextFiles = [...files];
    const name = this.buildRepositoryName(projectName);

    this.upsertFile(nextFiles, '.gitignore', this.professionalGitignore(stackTier));
    this.upsertFile(nextFiles, 'README.md', this.professionalReadme(name, stackTier, dbType));

    const packageJson = nextFiles.find((f) => f.path === 'package.json');
    if (!packageJson) {
      this.upsertFile(nextFiles, 'package.json', JSON.stringify({
        name,
        version: '1.0.0',
        private: true,
        scripts: {
          dev: 'npm run dev --prefix frontend',
        },
      }, null, 2));
    }

    return nextFiles;
  }

  private upsertFile(files: Array<{ path: string; content: string }>, path: string, content: string) {
    const index = files.findIndex((f) => f.path === path);
    if (index === -1) {
      files.push({ path, content });
      return;
    }
    files[index] = { ...files[index], content };
  }

  private buildRepositoryName(projectName: string): string {
    const normalized = (projectName || 'promptchain-web-project')
      .toLowerCase()
      .replace(/[^a-z0-9-]+/g, '-')
      .replace(/-{2,}/g, '-')
      .replace(/^-+|-+$/g, '');
    return normalized || `promptchain-web-${Date.now().toString().slice(-6)}`;
  }

  private professionalReadme(name: string, stackTier: StackTier, dbType: DbType): string {
    const dbLabel = dbType === 'mongodb' ? 'MongoDB' : 'PostgreSQL';
    const backendLine = stackTier === 'frontend' ? '' : '- Backend: Node.js + Express\n';
    const dbLine = stackTier === 'fullstack-db' ? `- Database: ${dbLabel}\n` : '';
    const dockerLine = stackTier === 'fullstack-db' ? 'docker compose up -d\n' : '';
    return `# ${name}

Professional scaffold generated by PromptChain Web Maker.

## Tech Stack
- Frontend: Next.js + React + Tailwind CSS
${backendLine}${dbLine}
## Quick Start
\`\`\`bash
cp .env.example .env
${dockerLine}npm install
npm run dev
\`\`\`

## Project Structure
- \`frontend/\`: UI application
${stackTier === 'frontend' ? '' : '- `backend/`: API server\n'}- \`.env.example\`: environment template

## Deployment Notes
- Update environment variables before production deploy.
- Enable branch protection and CI once pushed to GitHub.
`;
  }

  private professionalGitignore(stackTier: StackTier): string {
    const backend = stackTier === 'frontend' ? '' : 'backend/node_modules\nbackend/dist\n';
    return `node_modules
.next
out
dist
coverage
*.log
.DS_Store
.env
.env.local
.env.*.local
${backend}frontend/node_modules
frontend/.next
`;
  }

  private githubHeaders(accessToken: string) {
    return {
      Authorization: `Bearer ${accessToken}`,
      Accept: 'application/vnd.github+json',
      'X-GitHub-Api-Version': '2022-11-28',
      'User-Agent': 'PromptChain-WebMaker',
    };
  }

  private cleanupExpiredStates() {
    const now = Date.now();
    for (const [key, value] of this.stateStore.entries()) {
      if (value.exp <= now) this.stateStore.delete(key);
    }
  }
}
