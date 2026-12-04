import { afterEach, describe, expect, it, vi } from 'vitest';

import { GENERATED_PASSWORD_LENGTH, generatePassword } from './generatePassword';

const ALLOWED = /^[a-km-zA-HJ-NP-Z2-9!#%+\-=?@_]+$/;

afterEach(() => {
  vi.restoreAllMocks();
});

describe('generatePassword', () => {
  it('meets the password policy: 12 to 128 characters, not one repeated character', () => {
    const password = generatePassword();
    expect(password).toHaveLength(GENERATED_PASSWORD_LENGTH);
    expect(GENERATED_PASSWORD_LENGTH).toBeGreaterThanOrEqual(12);
    expect(new Set(password).size).toBeGreaterThan(1);
  });

  it('uses only unambiguous characters and every class of them', () => {
    for (let i = 0; i < 200; i += 1) {
      const password = generatePassword();
      expect(password).toMatch(ALLOWED);
      expect(password).toMatch(/[a-z]/);
      expect(password).toMatch(/[A-Z]/);
      expect(password).toMatch(/[2-9]/);
      expect(password).toMatch(/[!#%+\-=?@_]/);
      expect(password).not.toMatch(/[0O1lI]/);
    }
  });

  it('never repeats itself', () => {
    const passwords = new Set(Array.from({ length: 500 }, () => generatePassword()));
    expect(passwords.size).toBe(500);
  });

  it('takes its randomness from the Web Crypto API', () => {
    const spy = vi.spyOn(crypto, 'getRandomValues');
    generatePassword();
    expect(spy).toHaveBeenCalled();
  });

  it('honours the requested length and refuses one too short for every class', () => {
    expect(generatePassword(32)).toHaveLength(32);
    expect(() => generatePassword(3)).toThrow(RangeError);
  });
});
