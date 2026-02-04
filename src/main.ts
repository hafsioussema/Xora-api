import { NestFactory } from '@nestjs/core';
import { AppModule } from './app.module';

/**
 * Fonction principale du serveur
 */
async function bootstrap() {
  const app = await NestFactory.create(AppModule);

  // Activer CORS
  app.enableCors({
    origin: process.env.CORS_ORIGIN || ['http://localhost:3000', 'http://localhost:3001'],
    credentials: true,
  });

  // Préfixe global pour les routes
  app.setGlobalPrefix('api');

  const port = process.env.PORT || 3001;
  await app.listen(port);

  console.log(`✓ PromptChain API démarrée sur http://localhost:${port}`);
  console.log(`✓ Documentation API: http://localhost:${port}/api`);
}

bootstrap().catch((error) => {
  console.error('Erreur au démarrage du serveur:', error);
  process.exit(1);
});
