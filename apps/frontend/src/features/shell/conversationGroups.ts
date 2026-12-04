import type { MessageKey } from '../../i18n/catalogs';
import type { Conversation } from '../chat/chatApi';

export interface ConversationGroup {
  /** Catalog key of the section title. */
  label: MessageKey;
  items: Conversation[];
}

const DAY = 24 * 60 * 60 * 1000;

function startOfDay(date: Date): number {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
}

/** The sidebar sections by the last message (local time); the list keeps the order of the API (newest first). */
export function groupConversations(items: Conversation[], now: Date = new Date()): ConversationGroup[] {
  const today = startOfDay(now);
  const labels = [
    'shell.group.today',
    'shell.group.yesterday',
    'shell.group.week',
    'shell.group.month',
    'shell.group.older',
  ] as const;
  const buckets = new Map<MessageKey, Conversation[]>(labels.map((label) => [label, []]));
  for (const conversation of items) {
    const time = new Date(conversation.last_message_at).getTime();
    const label = Number.isNaN(time)
      ? 'shell.group.older'
      : time >= today
        ? 'shell.group.today'
        : time >= today - DAY
          ? 'shell.group.yesterday'
          : time >= today - 7 * DAY
            ? 'shell.group.week'
            : time >= today - 30 * DAY
              ? 'shell.group.month'
              : 'shell.group.older';
    buckets.get(label)?.push(conversation);
  }
  return labels
    .map((label) => ({ label, items: buckets.get(label) ?? [] }))
    .filter((group) => group.items.length > 0);
}
