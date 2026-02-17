import { Test, TestingModule } from '@nestjs/testing';
import { INestApplication } from '@nestjs/common';
import * as request from 'supertest';
import { AppModule } from './../src/app.module';

// Add Jest global types
declare const describe: any;
declare const beforeEach: any;
declare const it: any;
declare const afterAll: any;
declare const expect: any;

describe('NFT Generation (e2e)', () => {
  let app: INestApplication;

  beforeEach(async () => {
    const moduleFixture: TestingModule = await Test.createTestingModule({
      imports: [AppModule],
    }).compile();

    app = moduleFixture.createNestApplication();
    await app.init();
  });

  it('/nft/generate (POST) - should require authentication', () => {
    return request(app.getHttpServer())
      .post('/nft/generate')
      .send({
        prompt: 'A beautiful sunset',
        modelId: 'VeloGen',
        supply: 1,
        styles: [],
        singleImage: true
      })
      .expect(401);
  });

  afterAll(async () => {
    await app.close();
  });
});
