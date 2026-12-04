import { describe, expect, it } from 'vitest';

import { createI18n } from './context';
import { formatMessage, matchLocale, placeholdersOf } from './translate';

const FILES = { one: '{count} file', other: '{count} files' };
const FILES_RU = {
  one: '{count} файл',
  few: '{count} файла',
  many: '{count} файлов',
  other: '{count} файла',
};

describe('formatMessage', () => {
  it('fills in parameters', () => {
    expect(formatMessage('Hello, {name}!', 'en', { name: 'Ann' })).toBe('Hello, Ann!');
  });

  it('keeps a placeholder without a parameter visible', () => {
    expect(formatMessage('Hello, {name}!', 'en')).toBe('Hello, {name}!');
  });

  it('does not treat parameter values as templates', () => {
    expect(formatMessage('{a} and {b}', 'en', { a: '{b}', b: 'x' })).toBe('{b} and x');
  });

  it.each([
    [1, '1 file'],
    [0, '0 files'],
    [2, '2 files'],
  ])('picks the English plural form for %i', (count, text) => {
    expect(formatMessage(FILES, 'en', { count })).toBe(text);
  });

  it.each([
    [1, '1 файл'],
    [21, '21 файл'],
    [3, '3 файла'],
    [5, '5 файлов'],
    [11, '11 файлов'],
    [1.5, '1,5 файла'],
  ])('picks the Russian plural form for %s', (count, text) => {
    expect(formatMessage(FILES_RU, 'ru', { count })).toBe(text);
  });

  it('formats count with the digit grouping of the language, other numbers as they are', () => {
    expect(formatMessage(FILES, 'en', { count: 12345 })).toBe('12,345 files');
    expect(formatMessage(FILES_RU, 'ru', { count: 12345 }).replace(/\s/u, ' ')).toBe('12 345 файлов');
    expect(formatMessage('Port {port}', 'en', { port: 11434 })).toBe('Port 11434');
  });

  it('lists the placeholders of every form', () => {
    expect(placeholdersOf({ one: '{count} in {kb}', other: '{count} in {place}' })).toEqual([
      'count',
      'kb',
      'place',
    ]);
  });
});

describe('matchLocale', () => {
  const available = ['en', 'pt-BR', 'ru'];

  it.each<[(string | null | undefined)[], string]>([
    [['ru'], 'ru'],
    [['RU'], 'ru'],
    [['ru-RU', 'en-US'], 'ru'],
    [['pt-BR'], 'pt-BR'],
    [['pt'], 'pt-BR'],
    [[null, undefined, '', 'de-DE', 'ru'], 'ru'],
    [['de', 'fr'], 'en'],
    [[], 'en'],
  ])('%j → %s', (preferences, expected) => {
    expect(matchLocale(preferences, available, 'en')).toBe(expected);
  });
});

describe('createI18n', () => {
  const noop = () => Promise.resolve();

  it('translates into the active language', () => {
    expect(createI18n('ru', noop).t('common.save')).toBe('Сохранить');
  });

  it('falls back to English for an unknown language', () => {
    expect(createI18n('xx', noop).t('common.save')).toBe('Save');
  });

  it('returns undefined only for keys no catalog has', () => {
    const i18n = createI18n('ru', noop);
    expect(i18n.lookup('error.not_found')).toBeDefined();
    expect(i18n.lookup('error.some_future_code')).toBeUndefined();
  });

  it('formats dates and numbers for the language', () => {
    const date = '2026-03-05T12:00:00Z';
    expect(createI18n('ru', noop).formatDate(date)).toMatch(/2026/);
    expect(createI18n('ru', noop).formatDate(date)).toMatch(/мар/);
    expect(createI18n('en', noop).formatDate(date)).toMatch(/Mar/);
    expect(createI18n('en', noop).formatNumber(1234.5)).toBe('1,234.5');
    expect(createI18n('ru', noop).formatNumber(1234.5).replace(/\s/u, ' ')).toBe('1 234,5');
  });
});
