/**
 * A random password for a new account, generated in the browser with the Web Crypto API: it never leaves the
 * page except in the form the user submits. 20 characters from 64 unambiguous ones (no 0/O, 1/l/I) give
 * 120 bits; every character class is present so that stricter policies of external password managers accept it.
 */

const LOWER = 'abcdefghijkmnopqrstuvwxyz';
const UPPER = 'ABCDEFGHJKLMNPQRSTUVWXYZ';
const DIGITS = '23456789';
const SYMBOLS = '!#%+-=?@_';
const CLASSES = [LOWER, UPPER, DIGITS, SYMBOLS] as const;
const ALPHABET = CLASSES.join('');

export const GENERATED_PASSWORD_LENGTH = 20;

/** A uniformly random index below `bound` (rejection sampling: no modulo bias). */
function randomIndex(bound: number): number {
  const limit = Math.floor(0x1_0000_0000 / bound) * bound;
  const buffer = new Uint32Array(1);
  for (;;) {
    crypto.getRandomValues(buffer);
    const value = buffer[0] ?? limit;
    if (value < limit) return value % bound;
  }
}

export function generatePassword(length: number = GENERATED_PASSWORD_LENGTH): string {
  if (length < CLASSES.length) throw new RangeError(`length must be at least ${CLASSES.length}`);
  for (;;) {
    let password = '';
    for (let i = 0; i < length; i += 1) password += ALPHABET.charAt(randomIndex(ALPHABET.length));
    if (CLASSES.every((characters) => Array.from(characters).some((c) => password.includes(c)))) {
      return password;
    }
  }
}
