import type { Conversation } from '../chat/chatApi';

export interface ConversationGroup {
  label: string;
  items: Conversation[];
}

const DAY = 24 * 60 * 60 * 1000;

function startOfDay(date: Date): number {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
}

/** The sidebar sections by the last message (local time); the list keeps the order of the API (newest first). */
export function groupConversations(items: Conversation[], now: Date = new Date()): ConversationGroup[] {
  const today = startOfDay(now);
  const labels = ['Today', 'Yesterday', 'Previous 7 days', 'Previous 30 days', 'Older'] as const;
  const buckets = new Map<string, Conversation[]>(labels.map((label) => [label, []]));
  for (const conversation of items) {
    const time = new Date(conversation.last_message_at).getTime();
    const label = Number.isNaN(time)
      ? 'Older'
      : time >= today
        ? 'Today'
        : time >= today - DAY
          ? 'Yesterday'
          : time >= today - 7 * DAY
            ? 'Previous 7 days'
            : time >= today - 30 * DAY
              ? 'Previous 30 days'
              : 'Older';
    buckets.get(label)?.push(conversation);
  }
  return labels
    .map((label) => ({ label, items: buckets.get(label) ?? [] }))
    .filter((group) => group.items.length > 0);
}
