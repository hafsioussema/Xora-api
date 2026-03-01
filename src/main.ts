import { NestFactory } from '@nestjs/core';
import { ValidationPipe } from '@nestjs/common';
import { SwaggerModule, DocumentBuilder } from '@nestjs/swagger';
import { AppModule } from './app.module';
import { json, urlencoded } from 'express';

/**
 * Fonction principale du serveur
 */
async function bootstrap() {
  const app = await NestFactory.create(AppModule);

  // Enable validation on all DTOs
  app.useGlobalPipes(new ValidationPipe({ whitelist: true, transform: true }));

  // Increase payload limit for base64 images (Image-to-Image feature)
  app.use(json({ limit: '50mb' }));
  app.use(urlencoded({ extended: true, limit: '50mb' }));

  // Activer CORS
  app.enableCors({
    origin: true, // Allow all origins in development
    credentials: true,
  });

  // Préfixe global pour les routes
  app.setGlobalPrefix('api');

  // Configuration Swagger
  const config = new DocumentBuilder()
    .setTitle('PromptChain API')
    .setDescription('API d\'authentification et gestion de profil pour la plateforme PromptChain avec intégration blockchain')
    .setVersion('1.0.0')
    .addBearerAuth(
      {
        type: 'http',
        scheme: 'bearer',
        bearerFormat: 'JWT',
        description: 'JWT token obtenu après login/register',
      },
      'JWT',
    )
    .addTag('Authentication', 'Endpoints d\'authentification (register, login, refresh)')
    .addTag('Users', 'Endpoints de gestion du profil utilisateur (protégés)')
    .build();

  const document = SwaggerModule.createDocument(app, config);
  SwaggerModule.setup('api/docs', app, document, {
    swaggerOptions: {
      persistAuthorization: true,
      tagsSorter: 'alpha',
      operationsSorter: 'alpha',
    },
    customCss: '.swagger-ui { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Oxygen, Ubuntu, Cantarell, sans-serif; }',
    customSiteTitle: 'PromptChain API Documentation',
  });

  const port = process.env.PORT || 3001;
  await app.listen(port, '0.0.0.0');

  console.log(`✓ PromptChain API démarrée sur http://localhost:${port}`);
  console.log(`✓ Documentation Swagger: http://localhost:${port}/api/docs`);
  console.log(`✓ OpenAPI JSON: http://localhost:${port}/api/docs-json`);
}

bootstrap().catch((error) => {
  console.error('Erreur au démarrage du serveur:', error);
  process.exit(1);
});
