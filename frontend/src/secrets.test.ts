import { describe, expect, it } from 'vitest';
import {
  envCandidates, hasSecretReference, looksLikeCredential, receivedNames, referencedSecret,
  replaceEnvValue, secretNameFor, secretReference, webhookIsCredential,
} from './secrets';

describe('secret references', () => {
  it('writes and recognises a reference', () => {
    expect(secretReference('SLACK_URL')).toBe('{{ secrets.SLACK_URL }}');
    expect(hasSecretReference('https://example.invalid/{{secrets.PATH_PART}}')).toBe(true);
    expect(hasSecretReference('{{ parameters.region }}')).toBe(false);
    expect(referencedSecret(' {{ secrets.SLACK_URL }} ')).toBe('SLACK_URL');
    expect(referencedSecret('https://example.invalid/{{ secrets.X }}')).toBeNull();
  });
});

describe('what looks like a credential', () => {
  it('goes by the name of an environment value', () => {
    expect(looksLikeCredential('API_TOKEN', 'not-a-real-token')).toBe(true);
    expect(looksLikeCredential('db_password', 'example-only')).toBe(true);
    expect(looksLikeCredential('AWS_SECRET_ACCESS_KEY', 'example-only')).toBe(true);
    expect(looksLikeCredential('SSH_KEY', 'example-only')).toBe(true);
    expect(looksLikeCredential('KEYBOARD_LAYOUT', 'qwerty')).toBe(false);
    expect(looksLikeCredential('DATA_DIR', '/srv/data')).toBe(false);
  });

  it('spots a URL that carries a password, whatever it is called', () => {
    expect(looksLikeCredential('DATABASE_URL', 'postgres://app:example-only@db.internal/app')).toBe(true);
    expect(looksLikeCredential('DATABASE_URL', 'postgres://db.internal/app')).toBe(false);
  });

  it('leaves alone what is already a reference, or too short to be a secret', () => {
    expect(looksLikeCredential('API_TOKEN', '{{ secrets.API_TOKEN }}')).toBe(false);
    expect(looksLikeCredential('API_TOKEN', 'abc')).toBe(false);
  });

  it('treats any webhook address as one', () => {
    expect(webhookIsCredential('https://hooks.example.invalid/services/abc')).toBe(true);
    expect(webhookIsCredential('{{ secrets.ALERTS }}')).toBe(false);
    expect(webhookIsCredential('discord://1234/not-a-real-token')).toBe(true);
    expect(webhookIsCredential('not a url')).toBe(false);
    expect(webhookIsCredential('')).toBe(false);
    expect(webhookIsCredential('not a url')).toBe(false);
  });
});

describe('naming the secret', () => {
  it('makes a valid name from what the value was called', () => {
    expect(secretNameFor('nightly etl webhook', [])).toBe('NIGHTLY_ETL_WEBHOOK');
    expect(secretNameFor('api-token', [])).toBe('API_TOKEN');
    expect(secretNameFor('2fa code', [])).toBe('S_2FA_CODE');
    expect(secretNameFor('', [])).toBe('SECRET');
  });

  it('steps round names that are taken or kept for RunRail', () => {
    expect(secretNameFor('API_TOKEN', ['api_token'])).toBe('API_TOKEN_2');
    expect(secretNameFor('API_TOKEN', ['API_TOKEN', 'API_TOKEN_2'])).toBe('API_TOKEN_3');
    expect(secretNameFor('RUNRAIL_TOKEN', [])).toBe('TOKEN');
    expect(secretNameFor('path', [])).toBe('PATH_SECRET');
  });
});

describe('environment variable fields', () => {
  const lines = '# model server\nMODE=production\nAPI_TOKEN=not-a-real-token\nDB_PASSWORD={{ secrets.DB_PASSWORD }}';

  it('finds the credentials in KEY=value lines', () => {
    expect(envCandidates(lines, 'lines')).toEqual([{ key: 'API_TOKEN', value: 'not-a-real-token' }]);
  });

  it('finds them in JSON, and says nothing while the JSON does not parse', () => {
    expect(envCandidates('{"API_KEY": "example-only", "RETRIES": 3}', 'json')).toEqual([{ key: 'API_KEY', value: 'example-only' }]);
    expect(envCandidates('{"API_KEY": ', 'json')).toEqual([]);
    expect(envCandidates('[1, 2]', 'json')).toEqual([]);
  });

  it('replaces one value and keeps the rest as typed', () => {
    expect(replaceEnvValue(lines, 'lines', 'API_TOKEN', '{{ secrets.API_TOKEN }}'))
      .toBe('# model server\nMODE=production\nAPI_TOKEN={{ secrets.API_TOKEN }}\nDB_PASSWORD={{ secrets.DB_PASSWORD }}');
    expect(JSON.parse(replaceEnvValue('{"API_KEY": "example-only", "RETRIES": 3}', 'json', 'API_KEY', '{{ secrets.API_KEY }}')))
      .toEqual({ API_KEY: '{{ secrets.API_KEY }}', RETRIES: 3 });
  });
});

describe('what a run received', () => {
  it('is nothing for an older run or an empty record', () => {
    expect(receivedNames(null)).toBeNull();
    expect(receivedNames(undefined)).toBeNull();
    expect(receivedNames({ variables: [], secrets: [] })).toBeNull();
  });

  it('keeps variables and secrets apart', () => {
    expect(receivedNames({ variables: ['DATA_DIR'], secrets: ['DB_PASSWORD'] }))
      .toEqual({ variables: ['DATA_DIR'], secrets: ['DB_PASSWORD'] });
    expect(receivedNames({ secrets: ['DB_PASSWORD'] })).toEqual({ variables: [], secrets: ['DB_PASSWORD'] });
  });
});
