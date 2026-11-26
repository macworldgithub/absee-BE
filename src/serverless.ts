import { NestFactory } from '@nestjs/core';
import { ExpressAdapter } from '@nestjs/platform-express';
import express from 'express';
import { AppModule } from './app.module';

const expressApp = express();
let cachedAppPromise: Promise<any> | null = null;

function getCorsOrigin(): boolean | string[] {
  const raw = (process.env.CORS_ORIGINS || '').trim();
  if (!raw || raw === '*') return true;
  return raw.split(',').map((s) => s.trim()).filter(Boolean);
}

async function ensureAppInitialized() {
  if (!cachedAppPromise) {
    cachedAppPromise = (async () => {
      const app = await NestFactory.create(AppModule, new ExpressAdapter(expressApp), {
        logger: ['error', 'warn'],
      });
      app.enableCors({
        origin: getCorsOrigin(),
        methods: 'GET,HEAD,PUT,PATCH,POST,DELETE,OPTIONS',
        credentials: true,
      });
      app.setGlobalPrefix('api');
      await app.init();
      return expressApp;
    })().catch((err) => {
      cachedAppPromise = null;
      throw err;
    });
  }
  return cachedAppPromise;
}

export default async function handler(req: any, res: any) {
  const server = await ensureAppInitialized();
  return server(req, res);
}

