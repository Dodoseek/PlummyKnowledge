/**
 * A quote from the chat travels inside the question as a Markdown block quote (API_CONTRACTS.md §3.1): its lines
 * start with `>`, an empty line follows, then the question. The model and the search read it as context; the page
 * shows it as a block above the question.
 */

/** Elements whose text is not part of a quote: citation markers belong to the generation that made them. */
export const QUOTE_SKIP_ATTRIBUTE = 'data-quote-skip';

const BLOCKS = new Set(['P', 'LI', 'H1', 'H2', 'H3', 'H4', 'H5', 'H6', 'PRE', 'TR', 'BLOCKQUOTE', 'DIV']);

/** Tidy text: no trailing spaces, at most one empty line in a row, nothing around it. */
function tidy(text: string): string {
  return text
    .replace(/\r\n?/g, '\n')
    .split('\n')
    .map((line) => line.replace(/\s+$/, ''))
    .join('\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}

/** The text of a selected range without citation markers, with a line break after every block. */
export function textOfRange(range: Range): string {
  const fragment = range.cloneContents();
  fragment.querySelectorAll(`[${QUOTE_SKIP_ATTRIBUTE}]`).forEach((element) => {
    // The space before a marker goes with it, as when an answer is copied whole.
    const before = element.previousSibling;
    if (before instanceof Text) before.data = before.data.replace(/[ \t]$/, '');
    element.remove();
  });
  fragment.querySelectorAll('br').forEach((element) => {
    element.replaceWith('\n');
  });
  fragment.querySelectorAll('*').forEach((element) => {
    if (BLOCKS.has(element.tagName)) element.append('\n');
    else if (element.tagName === 'TD' || element.tagName === 'TH') element.append('\t');
  });
  return tidy(fragment.textContent);
}

/** The message sent for a question with a quote above it. */
export function withQuote(quote: string | null, question: string): string {
  const text = quote === null ? '' : tidy(quote);
  if (text === '') return question;
  const lines = text.split('\n').map((line) => (line === '' ? '>' : `> ${line}`));
  return `${lines.join('\n')}\n\n${question}`;
}

/** A saved question split back into its quote and its own text; `quote` is null when it has none. */
export function splitQuote(content: string): { quote: string | null; text: string } {
  const lines = content.split('\n');
  let end = 0;
  while (end < lines.length && lines[end]?.startsWith('>')) end += 1;
  const rest = lines.slice(end).join('\n');
  // A quote is only the leading `>` lines followed by an empty line and some text of the question.
  if (end === 0 || end === lines.length || lines[end] !== '' || rest.trim() === '') {
    return { quote: null, text: content };
  }
  const quote = lines
    .slice(0, end)
    .map((line) => line.replace(/^> ?/, ''))
    .join('\n');
  return { quote, text: rest.trim() };
}
