import { CommandFactory } from 'nest-commander';
import { AppModule } from '../../app.module';
import { Logger } from '@nestjs/common';

async function bootstrap() {
    await CommandFactory.run(AppModule, ['log', 'error', 'warn', 'debug']);
}

bootstrap().catch((err) => {
    console.error('Fatal error during documentation scraping:', err);
    process.exit(1);
});
