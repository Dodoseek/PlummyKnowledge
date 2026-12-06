/** Whether a file name ends with one of the `accept` extensions (".pdf,.md"); an empty `accept` takes all. */
export function acceptsName(accept: string, name: string): boolean {
  const extensions = accept
    .split(',')
    .map((item) => item.trim().toLowerCase())
    .filter((item) => item.startsWith('.'));
  if (extensions.length === 0) return true;
  const lower = name.toLowerCase();
  return extensions.some((extension) => lower.endsWith(extension));
}
