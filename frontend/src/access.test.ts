import { describe, expect, it } from 'vitest';
import { expiryLine, exposureNotice, scopeLabel, tokenFromHash, tokenNameProblem } from './access';

describe('tokenFromHash', () => {
  it('reads the token from a sign-in link', () => {
    expect(tokenFromHash('#token=rr_abc')).toBe('rr_abc');
    expect(tokenFromHash('token=rr_abc')).toBe('rr_abc');
  });
  it('is null when there is none', () => {
    expect(tokenFromHash('')).toBeNull();
    expect(tokenFromHash('#token=')).toBeNull();
    expect(tokenFromHash('#section')).toBeNull();
  });
});

describe('tokenNameProblem', () => {
  it('says nothing about an empty or a new name', () => {
    expect(tokenNameProblem('', [])).toBeNull();
    expect(tokenNameProblem('Office TV', ['Deploy script'])).toBeNull();
  });
  it('refuses a name already used, whatever its case', () => {
    expect(tokenNameProblem('office tv', ['Office TV'])).toContain('already');
  });
  it('keeps "Owner" for the owner', () => {
    expect(tokenNameProblem(' owner ', [])).toContain('your own sign-in');
  });
  it('limits the length', () => {
    expect(tokenNameProblem('x'.repeat(65), [])).toContain('64');
  });
});

describe('expiryLine', () => {
  const now = Date.parse('2026-12-01T12:00:00Z');
  it('counts the days left', () => {
    expect(expiryLine({ expires_at: '2026-12-13T13:00:00Z', expired: false }, now)).toBe('expires in 12 days');
    expect(expiryLine({ expires_at: '2026-12-02T13:00:00Z', expired: false }, now)).toBe('expires in 1 day');
    expect(expiryLine({ expires_at: '2026-12-01T18:00:00Z', expired: false }, now)).toBe('expires today');
  });
  it('says when it is over, or never will be', () => {
    expect(expiryLine({ expires_at: '2026-11-30T12:00:00Z', expired: true }, now)).toBe('expired');
    expect(expiryLine({ expires_at: null, expired: false }, now)).toBe('does not expire');
  });
});

describe('exposureNotice', () => {
  it('is quiet on this machine and over HTTPS', () => {
    expect(exposureNotice({ sign_in_required: true, on_network: false, https: false })).toBeNull();
    expect(exposureNotice({ sign_in_required: true, on_network: true, https: true })).toBeNull();
  });
  it('warns about plain HTTP on a network', () => {
    expect(exposureNotice({ sign_in_required: true, on_network: true, https: false })).toContain('plain HTTP');
  });
  it('says when sign-in is off', () => {
    expect(exposureNotice({ sign_in_required: false, on_network: false, https: false })).toContain('turned off');
  });
});

describe('scopeLabel', () => {
  it('names a scope in a sentence', () => {
    expect(scopeLabel('run')).toBe('run');
    expect(scopeLabel(null)).toBe('no');
  });
});
