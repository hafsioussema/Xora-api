import { NestFactory } from '@nestjs/core';
import { AppModule } from '../../app.module';
import { ScrapeWorkflowsCommand } from '../commands/scrape-workflows.command';

async function bootstrap() {
    const app = await NestFactory.createApplicationContext(AppModule);

    const command = app.get(ScrapeWorkflowsCommand);

    // Parse CLI arguments
    const args = process.argv.slice(2);

    let n8nPages = 50;
    let xyzPages = 50;
    let skipEmbedding = false;

    const n8nPagesArg = args.find(a => a.startsWith('--n8n-pages='));
    if (n8nPagesArg) n8nPages = parseInt(n8nPagesArg.split('=')[1], 10);

    const xyzPagesArg = args.find(a => a.startsWith('--xyz-pages='));
    if (xyzPagesArg) xyzPages = parseInt(xyzPagesArg.split('=')[1], 10);

    if (args.includes('--skip-embedding')) skipEmbedding = true;

    const options = {
        n8nPages: isNaN(n8nPages) ? 50 : n8nPages,
        xyzPages: isNaN(xyzPages) ? 50 : xyzPages,
        skipEmbedding
    };

    await command.execute(options);

    await app.close();
    process.exit(0);
}

bootstrap();
