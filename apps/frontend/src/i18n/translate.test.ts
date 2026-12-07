import { beforeAll, describe, expect, it } from 'vitest';

import { loadCatalog } from './catalogs';

import { createI18n } from './context';
import { directionOf, formatMessage, matchLocale, placeholdersOf } from './translate';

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

  // Languages with more forms than Russian, and languages without forms.
  it.each<[string, Record<string, string>, [number, string][]]>([
    [
      'ar',
      { zero: 'z', one: 'o', two: 't', few: 'f', many: 'm', other: 'x' },
      [
        [0, 'z'],
        [1, 'o'],
        [2, 't'],
        [3, 'f'],
        [10, 'f'],
        [11, 'm'],
        [99, 'm'],
        [100, 'x'],
        [103, 'f'],
      ],
    ],
    [
      'pl',
      { one: 'o', few: 'f', many: 'm', other: 'x' },
      [
        [1, 'o'],
        [2, 'f'],
        [5, 'm'],
        [12, 'm'],
        [22, 'f'],
        [1.5, 'x'],
      ],
    ],
    [
      'uk',
      { one: 'o', few: 'f', many: 'm', other: 'x' },
      [
        [1, 'o'],
        [21, 'o'],
        [3, 'f'],
        [11, 'm'],
      ],
    ],
    [
      'ja',
      { other: 'x' },
      [
        [0, 'x'],
        [1, 'x'],
        [2, 'x'],
      ],
    ],
    [
      'zh-Hant',
      { other: 'x' },
      [
        [1, 'x'],
        [5, 'x'],
      ],
    ],
    [
      'fr',
      { one: 'o', many: 'm', other: 'x' },
      [
        [0, 'o'],
        [1, 'o'],
        [2, 'x'],
        [1_000_000, 'm'],
      ],
    ],
  ])('picks the %s plural form', (locale, message, cases) => {
    for (const [count, form] of cases) {
      expect(formatMessage(message as { other: string }, locale, { count }), `${count}`).toBe(form);
    }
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

  const chinese = ['en', 'zh-Hans', 'zh-Hant'];

  it.each<[string, string]>([
    ['zh-Hant', 'zh-Hant'],
    ['zh-hant', 'zh-Hant'],
    ['zh-TW', 'zh-Hant'],
    ['zh-HK', 'zh-Hant'],
    ['zh-Hant-HK', 'zh-Hant'],
    ['zh-CN', 'zh-Hans'],
    ['zh-SG', 'zh-Hans'],
    ['zh', 'zh-Hans'],
    ['not a tag', 'en'],
  ])('Chinese %s → %s by script', (preference, expected) => {
    expect(matchLocale([preference], chinese, 'en')).toBe(expected);
  });

  it('prefers the tag of the same region', () => {
    expect(matchLocale(['pt-PT'], ['pt-BR', 'pt-PT'], 'en')).toBe('pt-PT');
    expect(matchLocale(['pt-PT'], ['pt-BR'], 'en')).toBe('pt-BR');
  });
});

describe('directionOf', () => {
  it.each([
    ['ar', 'rtl'],
    ['ar-EG', 'rtl'],
    ['he', 'rtl'],
    ['fa', 'rtl'],
    ['en', 'ltr'],
    ['ru', 'ltr'],
    ['zh-Hant', 'ltr'],
    ['ja', 'ltr'],
    ['not a tag', 'ltr'],
  ])('%s is %s', (tag, dir) => {
    expect(directionOf(tag)).toBe(dir);
  });
});

describe('createI18n', () => {
  const noop = () => Promise.resolve();

  beforeAll(async () => {
    await loadCatalog('ru');
  });

  it('translates into the active language', () => {
    expect(createI18n('ru', noop).t('common.save')).toBe('Сохранить');
  });

  it('knows the direction of the language', () => {
    expect(createI18n('ar', noop).dir).toBe('rtl');
    expect(createI18n('en', noop).dir).toBe('ltr');
  });

  it('shows English until the catalog of a language is loaded', () => {
    expect(createI18n('ru', noop, {}).t('common.save')).toBe('Save');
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
