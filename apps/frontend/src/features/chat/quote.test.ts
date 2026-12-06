import { describe, expect, it } from 'vitest';

import { splitQuote, textOfRange, withQuote } from './quote';

describe('quote format', () => {
  it('puts a quote above the question as a Markdown block quote', () => {
    expect(withQuote('One\nTwo', 'Why?')).toBe('> One\n> Two\n\nWhy?');
    expect(withQuote('  One  \n\n\n\nTwo\n', 'Why?')).toBe('> One\n>\n> Two\n\nWhy?');
    expect(withQuote(null, 'Why?')).toBe('Why?');
    expect(withQuote('   ', 'Why?')).toBe('Why?');
  });

  it('splits a saved question back into its quote and text', () => {
    expect(splitQuote('> One\n>\n> Two\n\nWhy?\nReally?')).toEqual({
      quote: 'One\n\nTwo',
      text: 'Why?\nReally?',
    });
    expect(splitQuote(withQuote('> nested', 'Q'))).toEqual({ quote: '> nested', text: 'Q' });
  });

  it('leaves text that only looks like a quote as it is', () => {
    for (const content of [
      'Plain',
      '> only a quote',
      '> no empty line\nafter it',
      '> a\n\n   ',
      'text\n> later',
    ]) {
      expect(splitQuote(content)).toEqual({ quote: null, text: content });
    }
  });

  it('reads a selection without citation markers, one line per block', () => {
    const root = document.createElement('div');
    root.innerHTML =
      '<p>First <a data-quote-skip="">1</a>.</p><ul><li>a</li><li>b<br>c</li></ul><table><tr><td>x</td><td>y</td></tr></table>';
    document.body.append(root);
    const range = document.createRange();
    range.selectNodeContents(root);
    expect(textOfRange(range)).toBe('First.\na\nb\nc\nx\ty');
    root.remove();
  });
});
