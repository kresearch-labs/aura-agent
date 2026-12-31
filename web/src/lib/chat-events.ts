// The event envelope carries chat identity in uiapi/events.py. Keep this guard
// for chat-owned activity only; notices and global refreshes remain shared.
export function isCurrentChatEvent(
  frame: Record<string, unknown>,
  activeChatId: string,
): frame is Record<string, unknown> & { chat: string } {
  return activeChatId.length > 0 && typeof frame.chat === "string" && frame.chat === activeChatId;
}
