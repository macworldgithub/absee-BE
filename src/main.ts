import { NestFactory } from '@nestjs/core';
import { AppModule } from './app.module';

async function bootstrap() {
  const app = await NestFactory.create(AppModule);

  // Enable CORS for Next.js frontend
  const rawCors = (process.env.CORS_ORIGINS || '').trim();
  app.enableCors({
    origin: !rawCors || rawCors === '*' ? true : rawCors.split(',').map((s) => s.trim()).filter(Boolean),
    methods: 'GET,HEAD,PUT,PATCH,POST,DELETE,OPTIONS',
    credentials: true,
  });

  // Global prefix for all API routes
  app.setGlobalPrefix('api');

  const port = process.env.PORT || 3001;
  await app.listen(port);
  console.log(`🚀 NestJS Backend running at http://localhost:${port}/api`);
}
bootstrap();
